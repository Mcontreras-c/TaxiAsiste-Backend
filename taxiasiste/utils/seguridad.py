"""
Protecciones comunes a toda la API.

Los limites de peticiones frenan fuerza bruta y abuso de un cliente. NO reemplazan una proteccion
contra DDoS: esa va delante del servidor (proxy/nginx con limit_req, firewall o un servicio como
Cloudflare). Los contadores viven en la cache de cada proceso.
"""
from urllib.parse import unquote

from django.conf import settings
from django.core.cache import cache
from django.http import JsonResponse
from rest_framework.exceptions import ParseError
from rest_framework.parsers import JSONParser
from rest_framework.throttling import AnonRateThrottle, SimpleRateThrottle, UserRateThrottle

class SoloObjetoJSONParser(JSONParser):
    """El cuerpo JSON siempre es un objeto: una lista o un numero suelto se rechaza con 400."""

    def parse(self, stream, media_type=None, parser_context=None):
        datos = super().parse(stream, media_type, parser_context)
        if not isinstance(datos, dict):
            raise ParseError('Se esperaba un objeto JSON.')
        return datos


class RechazarNulosMiddleware:
    """Un byte nulo en la URL llega a la base como error 500: se corta antes."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if '\x00' in unquote(request.META.get('QUERY_STRING', '')) or '\x00' in request.path:
            return JsonResponse({'detail': 'Petición inválida.'}, status=400)
        return self.get_response(request)


class _PorIP(SimpleRateThrottle):
    def get_cache_key(self, request, view):
        return self.cache_format % {'scope': self.scope, 'ident': self.get_ident(request)}


class LimiteIngreso(_PorIP):
    scope = 'ingreso'


class LimiteRecuperacion(_PorIP):
    scope = 'recuperacion'


class LimiteCodigoRecuperacion(_PorIP):
    scope = 'recuperacion_codigo'


class LimiteMapas(UserRateThrottle):
    """Cada consulta de mapas cuesta dinero en Google."""
    scope = 'mapas'


LIMITES_GENERALES = [AnonRateThrottle, UserRateThrottle]


# ── Fuerza bruta en el ingreso: N claves erroneas desde una IP para un usuario ───────────────
def _clave_intentos(request, usuario):
    return f'ingreso-fallos:{_PorIP.get_ident(LimiteIngreso(), request)}:{usuario.lower()[:60]}'


def ingreso_bloqueado(request, usuario):
    return cache.get(_clave_intentos(request, usuario), 0) >= settings.LOGIN_MAX_INTENTOS


def registrar_fallo_ingreso(request, usuario):
    """Suma un fallo y devuelve cuantos van seguidos."""
    clave = _clave_intentos(request, usuario)
    fallos = cache.get(clave, 0) + 1
    cache.set(clave, fallos, settings.LOGIN_BLOQUEO_SEGUNDOS)
    return fallos


def limpiar_fallos_ingreso(request, usuario):
    cache.delete(_clave_intentos(request, usuario))
