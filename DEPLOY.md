# Despliegue y operación de TaxiAsiste (producción)

Guía para quien administra el servidor: conectarse, subir una versión nueva, leer registros, respaldar y
restaurar. **No contiene ninguna clave.** Las claves viven en `/etc/taxiasiste/backend.env` (solo root y el
servicio las leen) y en el gestor de contraseñas de quien administra; nunca en el repositorio, en el chat ni
en un correo.

## 1. Cómo está armado

```
Internet -> ufw (22, 80, 443) -> nginx -> /           panel web (archivos estáticos)
                                       -> /api/       Gunicorn (127.0.0.1:8000) -> Django -> PostgreSQL
```

| Qué | Dónde |
|---|---|
| Servidor | Ubuntu 24.04 en Inan (Santiago), IP `104.234.7.219`, nombre `servidor.taxiscerrobulnes.cl` |
| Dirección del sistema | `https://app.taxiscerrobulnes.cl` (DNS en Cloudflare, registros `A` sin proxy) |
| Certificado HTTPS | Let's Encrypt (certbot), se renueva solo; la IP ya no atiende, solo los dos dominios |
| Código del backend | `/opt/taxiasiste/backend` (clon de `master`, dueño `taxiasiste`) |
| Panel web compilado | `/opt/taxiasiste/web` |
| App Android (APK) | `/opt/taxiasiste/descargas/taxiasiste.apk`, publicada en `https://app.taxiscerrobulnes.cl/descargas/taxiasiste.apk` (fuera de `/opt/taxiasiste/web`) |
| Documentos subidos y caché | `/var/lib/taxiasiste/media`, `/var/lib/taxiasiste/cache` |
| Configuración con claves | `/etc/taxiasiste/backend.env` (root:taxiasiste, permisos 640) |
| Base de datos | PostgreSQL 16 local: base `taxiasiste_prod`, usuario `taxiasiste_app` |
| Servicio de la API | `taxiasiste-backend.service` (se reinicia solo) |
| Respaldos locales | `/var/backups/taxiasiste` (solo root), 14 días |
| Respaldos fuera del servidor | Google Drive, cifrados con rclone (remota `respaldos`) |

Usuarios del sistema: `deploy` y `deploy2` (administradores con sudo, ingreso solo con llave SSH) y
`taxiasiste` (usuario sin ingreso que ejecuta la aplicación y es dueño del código).

**Regla de oro:** todo lo que toca el código o el entorno Python se ejecuta como `taxiasiste`
(`sudo -H -u taxiasiste ...`). Si se ejecuta como otro usuario, git responde `dubious ownership`.

## 2. Conectarse

Cada persona entra con su propia llave y su propio usuario. En tu `~/.ssh/config`:

```
Host taxiasiste-prod
  HostName 104.234.7.219
  User <tu usuario: deploy o deploy2>
  IdentityFile ~/.ssh/<tu llave privada>
  IdentitiesOnly yes
  ServerAliveInterval 30
```

```
ssh taxiasiste-prod
```

El servidor no acepta contraseña para entrar ni acepta a `root`. Para agregar a otra persona se crea su usuario y
se instala **solo su llave pública** en `~/.ssh/authorized_keys`, y se agrega su usuario a `AllowUsers` en
`/etc/ssh/sshd_config.d/10-taxiasiste.conf`. Nunca se comparte una llave privada.

## 3. Subir una versión nueva

**Antes de cualquier cambio, hacer un respaldo:** `sudo /usr/local/sbin/respaldo-taxiasiste.sh`

### Backend

```bash
sudo -H -u taxiasiste git -C /opt/taxiasiste/backend pull --ff-only
sudo -H -u taxiasiste /opt/taxiasiste/backend/venv/bin/pip install -q -r /opt/taxiasiste/backend/requirements-prod.txt
sudo -H -u taxiasiste bash -c 'set -a; . /etc/taxiasiste/backend.env; set +a; cd /opt/taxiasiste/backend && venv/bin/python manage.py migrate --noinput && venv/bin/python manage.py check'
sudo systemctl restart taxiasiste-backend
curl -s -H "Host: 104.234.7.219" http://127.0.0.1:8000/api/ping/
```

Si la versión trae un script nuevo `scripts/migrar_*.sql` (las tablas del negocio no las maneja Django),
se aplica con el usuario de la aplicación. Los scripts son repetibles:

```bash
sudo -H -u taxiasiste bash -c 'set -a; . /etc/taxiasiste/backend.env; set +a; export PGPASSWORD="$POSTGRES_PASSWORD"; psql -h localhost -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -q -f /opt/taxiasiste/backend/scripts/<script>.sql'
```

El esquema base `create_business_schema_postgres.sql` se corre **una sola vez** (no es repetible).

### Temporizador (fila virtual y cobranza)

`taxiasiste-tareas.timer` corre cada minuto: saca de la fila a los móviles inactivos y aplica el
bloqueo automático de la cuota semanal. Se instala **una sola vez**, después de aplicar
`migrar_cobranza_config_postgres.sql`:

```bash
sudo install -m 644 /opt/taxiasiste/backend/deploy/taxiasiste-tareas.service /opt/taxiasiste/backend/deploy/taxiasiste-tareas.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now taxiasiste-tareas.timer
systemctl list-timers taxiasiste-tareas.timer
journalctl -u taxiasiste-tareas.service --since "10 min ago"
```

El bloqueo automático parte **apagado**: solo actúa cuando el Tesorero lo activa desde la app.
Para detener todo bloqueo automático: apagarlo desde la app, o `sudo systemctl stop taxiasiste-tareas.timer`.

### Panel web

Se compila en el computador de quien despliega, con la API en el mismo origen (`/api`):

```bash
cd TaxiAsiste_Frontend
VITE_API_URL=/api npm run build
```

En Windows con Git Bash, anteponer `MSYS_NO_PATHCONV=1` al comando; si no, `/api` se convierte en una
ruta de disco y el panel queda roto. Se verifica que el resultado no tenga rutas de disco ni `localhost`.
Luego se sube y se publica:

```powershell
scp -r dist taxiasiste-prod:~/web_nuevo
```

```bash
sudo rsync -a --delete --chmod=D755,F644 ~/web_nuevo/ /opt/taxiasiste/web/ && sudo chown -R taxiasiste:taxiasiste /opt/taxiasiste/web && rm -r ~/web_nuevo
```

(Si falta `rsync`: `sudo apt install -y rsync`.)

`--chmod` es necesario: lo que se copia desde Windows llega con permisos que dejarían la carpeta del panel
escribible por cualquier cuenta del servidor. Se comprueba con `find /opt/taxiasiste/web -perm -o+w` (no debe listar nada).

### App Android (APK)

La app se compila en EAS (cuenta `miguelotis-team`) y el `.apk` se aloja **en este servidor**, porque los enlaces
de descarga de EAS caducan (el del build 1.3.0 vence a los 14 días). Vive en `/opt/taxiasiste/descargas/`, **fuera** de `/opt/taxiasiste/web`
(el `rsync --delete` del panel lo borraría) y se publica en `https://app.taxiscerrobulnes.cl/descargas/taxiasiste.apk`.
Ese enlace no cambia nunca: en cada versión nueva solo se reemplaza el archivo.

**Versión nueva.** Los comandos con `PS>` van en el PowerShell de tu computador; los demás, en la sesión del servidor.

1. En `TaxiAsiste-Mobile`, subir `version` y `android.versionCode` de `app.json` (si no, Android no lo instala como
   actualización) y compilar. El build tarda de unos minutos a varias horas (cola gratuita):

   ```powershell
   $env:EAS_CUENTA='equipo'; npx eas-cli build --profile preview-equipo --platform android
   ```

2. Con el enlace `.apk` del build terminado, bajarlo y anotar su tamaño y huella (PS>):

   ```powershell
   Invoke-WebRequest -Uri "<enlace del build>" -OutFile "$env:USERPROFILE\Downloads\TaxiAsiste.apk"
   (Get-Item "$env:USERPROFILE\Downloads\TaxiAsiste.apk").Length; (Get-FileHash "$env:USERPROFILE\Downloads\TaxiAsiste.apk" -Algorithm SHA256).Hash
   ```

3. Subirlo al servidor (PS>). La frase de la llave se escribe de inmediato: si la conexión espera, el servidor la
   cierra y `fail2ban` puede bloquear la IP una hora.

   ```powershell
   scp "$env:USERPROFILE\Downloads\TaxiAsiste.apk" taxiasiste-prod:taxiasiste.apk
   ```

4. En el servidor, comprobar que la huella coincide con la anotada y reemplazar el archivo. El `mv` es atómico: nadie
   baja un archivo a medias.

   ```bash
   sha256sum ~/taxiasiste.apk
   sudo install -o taxiasiste -g taxiasiste -m 644 ~/taxiasiste.apk /opt/taxiasiste/descargas/taxiasiste.apk.nuevo && sudo mv -f /opt/taxiasiste/descargas/taxiasiste.apk.nuevo /opt/taxiasiste/descargas/taxiasiste.apk && rm ~/taxiasiste.apk
   ```

5. Comprobar desde fuera: `curl -sI https://app.taxiscerrobulnes.cl/descargas/taxiasiste.apk` debe responder `200` con
   el `Content-Length` del archivo nuevo.

**Servidor nuevo (una sola vez):**

```bash
sudo install -d -o taxiasiste -g taxiasiste -m 755 /opt/taxiasiste/descargas
sudo cp deploy/nginx-taxiasiste-descargas.conf /etc/nginx/snippets/taxiasiste-descargas.conf
```

El bloque del dominio del archivo base de nginx ya incluye ese snippet. Si el archivo de `/etc/nginx/sites-available/`
fue reescrito por certbot, agregar a mano `include snippets/taxiasiste-descargas.conf;` debajo de su `server_name`,
y luego `sudo nginx -t && sudo systemctl reload nginx`. Por último, poner en `/etc/taxiasiste/backend.env`
`APK_DOWNLOAD_URL=https://app.taxiscerrobulnes.cl/descargas/taxiasiste.apk` y reiniciar el backend (ver «Cambiar la
configuración con claves»). Con esa variable el panel muestra el botón «Descargar app» y los correos de bienvenida a
conductores traen el enlace; vacía, no aparece ninguno de los dos.

### nginx

Los archivos están en `deploy/` del repositorio. Después de copiarlos a `/etc/nginx/` (los dos `nginx-taxiasiste-*.conf` de snippets van a `/etc/nginx/snippets/` sin el prefijo `nginx-`):

```bash
sudo nginx -t && sudo systemctl reload nginx
```

### Cambiar la configuración con claves

```bash
sudoedit /etc/taxiasiste/backend.env
sudo systemctl restart taxiasiste-backend
```

Los valores con espacios van entre comillas dobles. Las claves se escriben solo en esta sesión del servidor.

## 4. Ver qué está pasando

```bash
systemctl is-active postgresql nginx taxiasiste-backend fail2ban     # los cuatro deben decir active
sudo journalctl -u taxiasiste-backend -f                              # API en vivo (errores 500 incluidos)
sudo journalctl -u taxiasiste-backend --since "1 hour ago" --no-pager
sudo tail -f /var/log/nginx/access.log /var/log/nginx/error.log
sudo journalctl -u taxiasiste-respaldo --since "2 days ago" --no-pager   # resultado de los respaldos
sudo fail2ban-client status sshd                                      # IPs bloqueadas
sudo ufw status numbered
```

Un error 500 deja el detalle en `journalctl -u taxiasiste-backend`; el usuario solo ve un mensaje genérico.

## 5. Respaldos

Cada noche (03:30) `taxiasiste-respaldo.timer` ejecuta `/usr/local/sbin/respaldo-taxiasiste.sh`:
base de datos (formato comprimido), documentos subidos, verificación de que el respaldo se puede leer, subida a
Drive cifrada y limpieza (14 días locales, 60 en Drive).

```bash
sudo /usr/local/sbin/respaldo-taxiasiste.sh        # correr uno ahora
sudo ls -lh /var/backups/taxiasiste                # respaldos locales
sudo rclone ls respaldos:taxiasiste                # respaldos en Drive (descifrados al listar)
systemctl list-timers taxiasiste-respaldo.timer    # próxima ejecución
```

### Comprobar un respaldo (sin tocar nada real)

```bash
sudo -u postgres createdb taxiasiste_restore_test
sudo bash -c 'U=$(ls -t /var/backups/taxiasiste/db-*.dump | head -1); runuser -u postgres -- pg_restore --no-owner -d taxiasiste_restore_test < "$U" && echo RESTAURADO'
sudo -u postgres psql -d taxiasiste_restore_test -tAc 'select count(*) from "USUARIOS"'
sudo -u postgres dropdb taxiasiste_restore_test
```

### Restaurar de verdad (se pierde lo que hay en la base actual)

1. Avisar a los usuarios y detener la API: `sudo systemctl stop taxiasiste-backend`.
2. Hacer un respaldo del estado actual (por si acaso): `sudo /usr/local/sbin/respaldo-taxiasiste.sh`.
3. Dejar una base vacía y restaurar con la aplicación como dueña:
   ```bash
   sudo -u postgres dropdb taxiasiste_prod
   sudo -u postgres createdb -O taxiasiste_app -E UTF8 taxiasiste_prod
   sudo -u postgres psql -c "ALTER DATABASE taxiasiste_prod SET timezone TO 'UTC'"
   sudo bash -c 'runuser -u postgres -- pg_restore --no-owner --role=taxiasiste_app -d taxiasiste_prod < /var/backups/taxiasiste/db-<FECHA>.dump'
   ```
4. Si hace falta, devolver los documentos: `sudo tar -xzf /var/backups/taxiasiste/media-<FECHA>.tar.gz -C /var/lib/taxiasiste && sudo chown -R taxiasiste:taxiasiste /var/lib/taxiasiste/media`.
5. Levantar la API: `sudo systemctl start taxiasiste-backend` y comprobar `/api/ping/`.

### Recuperar desde Drive si el servidor se perdió

Hace falta una instalación de `rclone` con las remotas `gdrive` y `respaldos` (la configuración de rclone y las
**dos claves de cifrado** están en el gestor de contraseñas de quien administra; sin esas claves los respaldos de
Drive no se pueden descifrar). Con eso: `rclone copy respaldos:taxiasiste ./recuperado`.

## 6. Crear un usuario administrador

Las claves se escriben en el servidor, ocultas; no quedan en el historial ni en ningún archivo:

```bash
read -rp "Usuario: " ADMUSER; read -rp "Correo: " ADMMAIL
printf '%s\n' "import getpass, os" "from django.contrib.auth.hashers import make_password" "from django.utils import timezone" "from taxiasiste.usuarios.models import Usuario, Rol" "p1 = getpass.getpass('Clave: '); p2 = getpass.getpass('Repetir clave: ')" "assert p1 == p2 and len(p1) >= 12 and any(c.isdigit() for c in p1) and any(c.isalpha() for c in p1), 'Las claves no coinciden o no cumplen'" "Usuario.objects.create(rol=Rol.objects.get(nombre_rol='Administrador'), username=os.environ['ADM_USER'], email=os.environ['ADM_MAIL'], password_hash=make_password(p1), estado='ACTIVO', fecha_creacion=timezone.localdate())" "print('ADMIN_CREADO')" | sudo -H -u taxiasiste env ADM_USER="$ADMUSER" ADM_MAIL="$ADMMAIL" bash -c 'set -a; . /etc/taxiasiste/backend.env; set +a; cd /opt/taxiasiste/backend && venv/bin/python manage.py shell'
```

Los usuarios de datos de prueba (`<usuario>123`) **no se cargan nunca** en producción.

## 7. HTTPS

**Estado actual: instalado.** Estos pasos quedan para armar un servidor nuevo o rehacer el certificado.

1. En el DNS (Cloudflare, registros **sin proxy**, nube gris), registros `A` de `servidor` y `app` hacia
   `104.234.7.219`; comprobar con `nslookup app.taxiscerrobulnes.cl`.
2. Instalar y emitir el certificado (renueva solo). Certbot pregunta un correo y pide aceptar los términos de
   Let's Encrypt (`Y`); compartir el correo con la EFF es opcional:
   ```bash
   sudo apt install -y certbot python3-certbot-nginx
   sudo certbot --nginx -d app.taxiscerrobulnes.cl -d servidor.taxiscerrobulnes.cl --redirect
   sudo certbot renew --dry-run
   ```
   Certbot reescribe `/etc/nginx/sites-available/taxiasiste`: el puerto 80 queda solo como redirección a HTTPS
   (por eso la IP sin dominio responde 404) y se agregan las líneas `# managed by Certbot`. No pisar ese archivo
   con el del repositorio (ver el encabezado de `deploy/nginx-taxiasiste.conf`).
3. En `/etc/taxiasiste/backend.env`: `USAR_HTTPS=True` y `PANEL_WEB_URL=https://app.taxiscerrobulnes.cl`;
   luego `sudo systemctl restart taxiasiste-backend`. `CSRF_TRUSTED_ORIGINS` se deja vacío: solo serviría para
   el `/admin/` de Django, que no existe con `DEBUG=False`. La carpeta `/etc/taxiasiste` solo la lee root y el
   grupo `taxiasiste`: para ver el archivo hay que usar `sudo`.
4. Apuntar la aplicación móvil a `https://app.taxiscerrobulnes.cl/api` y generar una APK nueva.
5. En Google Cloud, permitir `https://app.taxiscerrobulnes.cl/*` en las llaves de Maps del navegador.

Comprobar desde otro equipo (debe dar `200`, y `http://` debe responder `301` hacia `https://`):

```
curl -i https://app.taxiscerrobulnes.cl/api/ping/
curl -I http://app.taxiscerrobulnes.cl/
```

Si el certificado deja de renovarse (certbot avisa al correo registrado), ver `sudo certbot renew --dry-run` y
`sudo journalctl -u certbot --since "7 days ago"`.

## 8. Seguridad: qué está puesto y qué no tocar

- SSH: solo llave, sin `root`, usuarios permitidos listados en `AllowUsers`. Configuración en
  `/etc/ssh/sshd_config.d/10-taxiasiste.conf`. **Antes de cambiarla**: mantener una sesión abierta, validar con
  `sudo sshd -t` y probar desde otra pestaña antes de cerrar la primera.
- Firewall `ufw`: solo 22, 80 y 443. `fail2ban` bloquea por una hora a quien falle 5 veces en 10 minutos
  (`sudo fail2ban-client set sshd unbanip <IP>` para liberar una).
- Actualizaciones de seguridad automáticas (sin reinicio automático). Si aparece `*** System restart required`,
  reiniciar en un horario tranquilo: `sudo reboot` (todo arranca solo).
- `DEBUG=False`: los errores no se muestran al usuario. `/media/` no se sirve; los documentos se descargan por
  la API con sesión.
- Las claves se rotan editando `/etc/taxiasiste/backend.env`; la de la base también se cambia en PostgreSQL
  (`ALTER ROLE taxiasiste_app PASSWORD ...`, escrita en la terminal, no en un comando visible en `ps`).
- No editar código directamente en el servidor: los cambios entran por git.
