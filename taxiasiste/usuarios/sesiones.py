"""Cierre de sesiones desde el servidor."""
import uuid


def cerrar_sesiones(usuario):
    """
    Deja sin efecto todos los tokens ya emitidos para la cuenta: se cambia el 'sid' vigente por uno
    que nadie tiene. Vaciar sesion_actual no sirve: un valor vacio omite la comparacion en
    UsuarioJWTAuthentication y los tokens seguirian valiendo hasta vencer.
    """
    usuario.sesion_actual = uuid.uuid4().hex
    usuario.save(update_fields=['sesion_actual'])
