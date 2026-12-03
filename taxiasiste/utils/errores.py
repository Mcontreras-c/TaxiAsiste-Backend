"""Va aparte de seguridad.py: rest_framework.views carga los parsers de ese modulo (import circular)."""
from rest_framework.exceptions import Throttled
from rest_framework.views import exception_handler

MENSAJE_LIMITE = 'Demasiadas solicitudes seguidas. Espera un momento.'


def manejar_errores(excepcion, contexto):
    """El aviso del limite de peticiones va en español: la web y la app lo muestran tal cual."""
    respuesta = exception_handler(excepcion, contexto)
    if isinstance(excepcion, Throttled) and respuesta is not None:
        respuesta.data = {'detail': MENSAJE_LIMITE}
    return respuesta
