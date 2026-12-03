"""Tareas lentas (correo) fuera de la peticion. Con TAREAS_EN_LINEA=True (pruebas) corren al instante."""
import logging
from concurrent.futures import ThreadPoolExecutor

from django.conf import settings
from django.db import connections

logger = logging.getLogger(__name__)

# Un solo hilo: los correos salen de a uno.
_cola = ThreadPoolExecutor(max_workers=1, thread_name_prefix='tareas')


def _correr(funcion, args):
    try:
        funcion(*args)
    except Exception:  # noqa: BLE001 -- no hay peticion a la que propagar el error
        logger.exception('Fallo una tarea en segundo plano')
    finally:
        connections.close_all()  # las conexiones de este hilo


def encolar(funcion, *args):
    if getattr(settings, 'TAREAS_EN_LINEA', False):
        funcion(*args)
    else:
        _cola.submit(_correr, funcion, args)
