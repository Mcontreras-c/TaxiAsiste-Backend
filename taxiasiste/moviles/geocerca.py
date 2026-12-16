"""
Entrar a la fila base solo estando en la base.

Viene apagado (FILA_GEOCERCA_ACTIVA=False): se prende desde el servidor despues de probar en terreno
que el GPS responde bien ahi. Solo se le exige al conductor y solo para la fila base; la salida del
hospital no mide ubicacion.
"""
from datetime import timedelta
from math import asin, cos, radians, sin, sqrt

from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from .fila_logic import _con_zona

# Una ubicacion guardada sirve para decidir solo si es de hace muy poco (la app reporta cada ~12 s).
SEGUNDOS_UBICACION_VIGENTE = 90


def metros_entre(lat1, lng1, lat2, lng2):
    """Distancia en metros (haversine)."""
    f1, f2 = radians(lat1), radians(lat2)
    a = sin((f2 - f1) / 2) ** 2 + cos(f1) * cos(f2) * sin(radians(lng2 - lng1) / 2) ** 2
    return 2 * 6_371_000 * asin(sqrt(a))


def texto_distancia(metros):
    if metros < 1000:
        return f'{int(round(metros / 10) * 10)} m'
    return f'{metros / 1000:.1f}'.replace('.', ',') + ' km'


def configuracion():
    return {
        'activa': settings.FILA_GEOCERCA_ACTIVA,
        'lat': settings.FILA_BASE_LAT,
        'lng': settings.FILA_BASE_LNG,
        'radio_m': settings.FILA_BASE_RADIO_M,
    }


def _posicion(movil, datos):
    """(lat, lng) que manda la app al pedir entrar; si no viene, la ultima que reporto el movil."""
    if datos.get('lat') not in (None, '') and datos.get('lng') not in (None, ''):
        try:
            lat, lng = float(datos['lat']), float(datos['lng'])
        except (TypeError, ValueError):
            return None
        return (lat, lng) if -90 <= lat <= 90 and -180 <= lng <= 180 else None
    try:
        ubicacion = movil.ubicacion_actual
    except ObjectDoesNotExist:
        return None
    limite = timezone.now() - timedelta(seconds=SEGUNDOS_UBICACION_VIGENTE)
    if _con_zona(ubicacion.actualizado_en) < limite:
        return None
    return float(ubicacion.lat), float(ubicacion.lng)


def exigir_estar_en_la_base(movil, datos):
    if not settings.FILA_GEOCERCA_ACTIVA:
        return
    if str(datos.get('simulada', '')).lower() in ('true', '1'):
        raise ValidationError({'detail': 'Tu teléfono está usando una ubicación simulada. Desactívala para entrar a la fila.'})
    posicion = _posicion(movil, datos)
    if posicion is None:
        raise ValidationError({'detail': 'No pudimos ubicarte. Revisa que el GPS esté encendido e intenta de nuevo.'})
    metros = metros_entre(*posicion, settings.FILA_BASE_LAT, settings.FILA_BASE_LNG)
    if metros > settings.FILA_BASE_RADIO_M:
        raise ValidationError({'detail': f'Estás a {texto_distancia(metros)} de la base. Acércate para entrar a la fila.'})
