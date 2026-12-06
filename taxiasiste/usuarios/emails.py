import logging

from django.conf import settings
from django.core.mail import send_mail

logger = logging.getLogger(__name__)

# Roles que usan la app del celular; el resto es personal del panel web.
ROLES_APP_MOVIL = ('Conductor', 'Paletero')


def _enviar(asunto, cuerpo, destinatario):
    """Envia el correo. Devuelve True si salio bien, False si fallo (se registra, no se propaga)."""
    try:
        send_mail(
            subject=asunto,
            message=cuerpo,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[destinatario],
            fail_silently=False,
        )
        return True
    except Exception:
        logger.exception('No se pudo enviar correo a %s', destinatario)
        return False


def _cuerpo_credenciales(usuario, password, intro):
    rol = usuario.rol.nombre_rol
    cuerpo = (
        f'Hola,\n\n'
        f'{intro} con el rol "{rol}".\n\n'
        f'Usuario: {usuario.username}\n'
        f'Contraseña: {password}\n\n'
    )

    if rol in ROLES_APP_MOVIL:
        cuerpo += 'Como ingresar con tu cuenta:\n'
        if settings.APK_DOWNLOAD_URL:
            cuerpo += (
                f'1. Descarga la app desde el celular: {settings.APK_DOWNLOAD_URL}\n'
                '2. Si ya tenias una version anterior de la app y no se actualiza, '
                'desinstalala antes de instalar esta.\n'
                '3. Abre la app e ingresa con tu usuario y contraseña.\n'
            )
        else:
            cuerpo += '1. Abre la app de TaxiAsiste e ingresa con tu usuario y contraseña.\n'
        cuerpo += '\nCambia la contraseña provisoria apenas ingreses, desde el menu de la app.\n\n'
    else:
        if settings.PANEL_WEB_URL:
            cuerpo += f'Ingresa al panel web: {settings.PANEL_WEB_URL}\n\n'
        cuerpo += 'Cambia la contraseña provisoria apenas ingreses, con el icono de la llave del menu lateral.\n\n'

    cuerpo += 'Saludos,\nTaxiAsiste'
    return cuerpo


def enviar_credenciales_iniciales(usuario, password):
    """
    Correo de bienvenida al crear una cuenta nueva. La contrasena la genera
    el servidor y NUNCA se muestra en la interfaz -- este correo es el unico
    lugar donde existe en texto plano. Devuelve True si se envio.
    """
    if not usuario.email:
        logger.warning('Usuario %s creado sin email -- no se pudo enviar la clave.', usuario.username)
        return False
    return _enviar(
        'Bienvenido a TaxiAsiste',
        _cuerpo_credenciales(usuario, password, 'Se creo tu cuenta en TaxiAsiste'),
        usuario.email,
    )


def enviar_credenciales_reenviadas(usuario, password):
    """Mismo contenido, pero para una cuenta que ya existia (el admin genero una clave nueva)."""
    if not usuario.email:
        return False
    return _enviar(
        'Tus credenciales de TaxiAsiste',
        _cuerpo_credenciales(usuario, password, 'Te enviamos tus credenciales de acceso a TaxiAsiste'),
        usuario.email,
    )


def enviar_codigo_recuperacion(usuario, codigo, minutos):
    """
    Correo de "olvide mi clave": lleva el codigo para confirmar el cambio, NO una clave. Pedirlo no
    modifica nada; la clave solo cambia cuando la persona escribe el codigo y elige la nueva.
    """
    cuerpo = (
        f'Hola {usuario.username},\n\n'
        'Recibimos una solicitud para recuperar la contraseña de tu cuenta de TaxiAsiste.\n\n'
        f'Tu código: {codigo}\n\n'
        'Escríbelo en "¿Olvidaste tu contraseña?", en la app o en el panel web, junto con tu correo '
        f'y la contraseña nueva que quieras usar. Es válido por {minutos} minutos.\n\n'
    )
    if settings.PANEL_WEB_URL:
        cuerpo += f'Panel web: {settings.PANEL_WEB_URL.rstrip("/")}/olvide-password\n\n'
    cuerpo += (
        'Si no fuiste tú, ignora este correo: tu contraseña actual no cambió y nadie puede cambiarla '
        'sin este código. No lo compartas con nadie.\n\n'
        'Saludos,\nTaxiAsiste'
    )
    return _enviar('Código para recuperar tu contraseña — TaxiAsiste', cuerpo, usuario.email)


def enviar_aviso_clave_restablecida(usuario):
    """Aviso de que la clave se cambio con el codigo: si no fue la persona, se entera de inmediato."""
    cuerpo = (
        f'Hola {usuario.username},\n\n'
        'La contraseña de tu cuenta de TaxiAsiste se cambió usando el código que te enviamos. '
        'Se cerraron las sesiones que tenías abiertas.\n\n'
        'Si no fuiste tú, avisa de inmediato a un administrador.\n\n'
        'Saludos,\nTaxiAsiste'
    )
    return _enviar('Tu contraseña de TaxiAsiste fue cambiada', cuerpo, usuario.email)


def enviar_aviso_bloqueo(usuario, nombre):
    """
    Le avisa a la persona que su cuenta quedo bloqueada (en el ingreso solo ve "Credenciales
    incorrectas", asi que este es el aviso). No incluye el motivo. Devuelve True si se envio.
    """
    if not usuario.email:
        logger.warning('Usuario %s bloqueado sin email -- no se pudo avisar.', usuario.username)
        return False
    cuerpo = (
        f'Hola {nombre},\n\n'
        'Tu cuenta de TaxiAsiste fue bloqueada.\n\n'
        'Para conocer el motivo y reactivarla, comunicate con la administracion del sindicato.\n\n'
        'Saludos,\nTaxiAsiste'
    )
    return _enviar('Tu cuenta de TaxiAsiste fue bloqueada', cuerpo, usuario.email)


def enviar_aviso_cambio_correo(usuario, correo_anterior, correo_nuevo):
    """
    Aviso al correo ANTERIOR cuando alguien cambia el correo de su cuenta: el
    correo se usa para recuperar la clave, asi que si un tercero lo cambia, el
    dueño original se entera y puede avisar a un administrador.
    """
    cuerpo = (
        f'Hola {usuario.username},\n\n'
        f'El correo de tu cuenta de TaxiAsiste se cambio a: {correo_nuevo}\n\n'
        'Si fuiste tu, no tienes que hacer nada. Si no reconoces este cambio, '
        'avisa de inmediato a un administrador.\n\n'
        'Saludos,\nTaxiAsiste'
    )
    return _enviar('Cambio de correo en tu cuenta — TaxiAsiste', cuerpo, correo_anterior)
