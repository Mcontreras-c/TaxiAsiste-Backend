# Entorno local de TaxiAsiste (escritorio y notebook)

Todo el sistema corre en un solo computador, sin depender del servidor: **PostgreSQL local + backend Django (8000) + panel web (5173) + app móvil** (emulador o teléfono por USB). Sirve para desarrollar y para presentar en el instituto sin necesitar internet para la parte propia del sistema (solo los mapas y la geocodificación usan Google).

Estructura de carpetas (igual en ambos equipos):

```
C:\TaxiAsisteAPP\
  TaxiAsiste-Backend\     (este repositorio; aquí están los scripts)
  TaxiAsiste_Frontend\    (panel web)
  TaxiAsiste_Mobile\      (app móvil)
```

## Primera vez en un equipo (por ejemplo, el notebook)
Requisitos: Git, Python 3.12+, Node 20+, PostgreSQL 14+ (y Android Studio solo si se usará la app móvil).

```powershell
mkdir C:\TaxiAsisteAPP ; cd C:\TaxiAsisteAPP
git clone https://github.com/Mcontreras-c/TaxiAsiste-Backend.git
cd TaxiAsiste-Backend
.\scripts\entorno_local\preparar_equipo.ps1
```
El script clona los otros dos proyectos, instala dependencias, crea los `.env` (pide la contraseña de PostgreSQL y la clave de Google Maps; **las escribes tú**) y prepara las bases.

## Uso diario
```powershell
cd C:\TaxiAsisteAPP\TaxiAsiste-Backend
.\scripts\entorno_local\levantar_local.ps1                  # base + backend + panel web
.\scripts\entorno_local\levantar_local.ps1 -ReiniciarBD     # deja la base de demostración como nueva
.\scripts\entorno_local\levantar_local.ps1 -Movil emulador  # + emulador Pixel_7 y la app
.\scripts\entorno_local\levantar_local.ps1 -Movil usb       # + la app en un teléfono conectado por USB
.\scripts\entorno_local\probar_todo.ps1                     # todas las pruebas automatizadas + informe del equipo
.\scripts\entorno_local\detener_local.ps1                   # detiene backend, panel web y Metro
```

- Panel web: <http://localhost:5173> · API: <http://localhost:8000/api/> · Documentación (`/api/docs/`) y `/admin/`: solo con `DEBUG=True` en el `.env` del backend; viene apagado
- Usuarios de demostración (datos de semilla; clave = `<usuario>123`): `admin`, `central`, `tesorero`, `conductor`, `paletero`.

## Horario de atención (para pruebas o demostraciones fuera de hora)
Las solicitudes y reservas solo se registran de **06:30 a 17:00**. Para mostrar el sistema fuera de ese horario, levántalo desde la carpeta del backend con la restricción abierta (vale solo para esa vez; si el backend ya estaba encendido, deténlo antes):
```powershell
$env:ATENCION_DESDE='00:00'; $env:ATENCION_HASTA='23:59'; .\scripts\entorno_local\levantar_local.ps1
```
Las reservas siguen siendo para hoy o mañana, con recogidas de 06:00 a 18:00.

## Cobranza semanal del Tesorero
El usuario `tesorero` entra en la app y ve quién falta por pagar. Desde el cuadro amarillo cambia el monto, el día y la hora límite (hora de Chile) y activa el **bloqueo automático**, que parte apagado.
- El bloqueo lo aplica `manage.py cerrar_cobranza`, que el temporizador de `levantar_local.ps1` ejecuta cada minuto junto con el de la fila. Si ese temporizador ya estaba abierto de antes, ciérralo (`detener_local.ps1`) y vuelve a levantar.
- Cambiar el plazo nunca bloquea por una hora que ya pasó; cada semana se cierra una sola vez.
- Un bloqueado (por cuota, a mano o con el vehículo bloqueado) **no puede trabajar**: no se conecta, no entra a la fila (y sale si estaba), no ve ni recibe viajes y no toma reservas; las que tenía y aún no partían quedan libres. Solo termina lo que ya venía haciendo (viaje asignado, reserva en camino o llamado confirmado con "Voy").
- Para volver a empezar la prueba: `levantar_local.ps1 -ReiniciarBD` (borra la base de demostración).

## Respaldo de la base de datos
```powershell
.\venv\Scripts\python.exe scripts\entorno_local\respaldo_local.py            # respalda la base y los documentos en C:\TaxiAsisteAPP\respaldos
.\venv\Scripts\python.exe scripts\entorno_local\respaldo_local.py --probar   # además restaura en una base temporal y compara los registros de las 16 tablas
.\venv\Scripts\python.exe scripts\entorno_local\respaldo_local.py --destino D:\respaldos   # a un pendrive u otro disco
```
Conserva 7 días y verifica cada respaldo con `pg_restore -l`. Copiar la carpeta a un pendrive o a la nube da una copia fuera del computador.

## Valor estimado de las carreras (para el estudio interno)
Cada vez que un móvil **toma una carrera en la aplicación** (agendada o del día) queda una fila en la tabla `COTIZACIONES` con su tarifa estimada; luego pasa a completada o anulada. Las consultas sueltas del cotizador (por ejemplo, las del paletero a la salida del hospital) **no** se guardan. No hay pantalla ni acceso web: lo consulta quien administra la base de datos.
```powershell
.\venv\Scripts\python.exe manage.py reporte_cotizaciones                                   # resumen de los últimos 30 días
.\venv\Scripts\python.exe manage.py reporte_cotizaciones --desde 2026-12-01 --hasta 2026-12-31
.\venv\Scripts\python.exe manage.py reporte_cotizaciones --csv carreras.csv                 # una fila por carrera, para abrir con Excel
.\venv\Scripts\python.exe manage.py reporte_cotizaciones --recalcular                       # reintenta las que quedaron sin valor (sin internet)
```
Muestra las carreras completadas con su valor por día, tipo y conductor (más cuántas siguen en curso o se anularon); días y horas de Chile. Son **estimaciones del taxímetro**, no cobros reales. En un equipo nuevo, `preparar_bd.py` crea la tabla; en una base que ya existía: `psql -U postgres -d taxiasiste_dev -f scripts/migrar_cotizaciones_postgres.sql`.

## La app móvil sin depender de la red Wi‑Fi
El script usa `adb reverse tcp:8000 tcp:8000` y compila la app con `EXPO_PUBLIC_API_BASE_URL=http://localhost:8000`. Así la app (en el emulador o en un teléfono conectado por cable) llega al backend del computador aunque cambie la red (por ejemplo, la del instituto). La primera compilación de la app tarda varios minutos.

Si se prefiere un teléfono por Wi‑Fi (sin cable), hay que generar un APK con la IP del computador (perfil `preview-local` de `eas.json`, ajustando la IP) y permitir el puerto 8000 en el firewall de Windows.

## Qué cambia respecto del servidor
- Sin HTTPS ni dominio; el panel y la API quedan en `localhost`.
- Sin correo saliente (no hay credenciales SMTP): crear una persona funciona, pero el correo de bienvenida no se envía (la clave provisoria se puede restablecer desde el panel).
- Mapas y geocodificación requieren internet y la clave de Google Maps en los `.env`.
- Las bases son `taxiasiste_dev` (demostración) y `taxiasiste_test` (pruebas automatizadas); no se mezclan.

## Problemas frecuentes
| Síntoma | Causa y solución |
|---|---|
| «El servicio postgresql… está detenido» | Iniciar PostgreSQL desde `services.msc`. |
| «El puerto 8000 ya está en uso» | Ya hay un backend levantado: usar `detener_local.ps1` y volver a ejecutar. |
| El mapa se ve en gris/negro | Falta `VITE_GOOGLE_MAPS_API_KEY` (panel) o la clave del backend en su `.env`. |
| La app no conecta | Revisar que haya un solo dispositivo/emulador en `adb devices` y repetir `adb reverse tcp:8000 tcp:8000`. |
| El celular por Wi-Fi no conecta y el navegador del equipo si | Con `DEBUG=False` la IP del equipo debe estar en `ALLOWED_HOSTS` del `.env` del backend (separadas por coma). |
| Una prueba falla en un equipo y no en el otro | Comparar los informes de `scripts\entorno_local\resultados\` (incluyen versiones y commits). |
