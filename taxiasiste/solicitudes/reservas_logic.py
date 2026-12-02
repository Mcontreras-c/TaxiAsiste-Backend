"""
Reglas de negocio de las reservas, sin acceso a base de datos (funciones
puras: se prueban sin fixtures).

Los horarios (atencion y recogidas) se escriben en hora de Chile.

La franja que "ocupa" una reserva en la agenda de un conductor:

    inicio = recogida - duracion - margen   (hora maxima para salir del hospital)
    fin    = recogida + duracion + margen   (vuelve a quedar libre en el hospital)

Como TODOS los viajes terminan en el hospital (DESTINO_UNICO), el mismo
`duracion` sirve para la ida (hospital -> punto de recogida) y para el viaje
(recogida -> hospital). Dos reservas del mismo conductor no pueden solaparse.
"""

from datetime import time, timedelta, timezone as tz_utc
from zoneinfo import ZoneInfo

from django.conf import settings
from django.utils import timezone

ZONA_CHILE = ZoneInfo('America/Santiago')


def aware(dt):
    """
    Las columnas TIMESTAMP de esta base guardan UTC sin zona, y al leerlas
    Django las devuelve "ingenuas" (sin tzinfo): comparar una con timezone.now()
    da TypeError y serializarla a mano las deja sin 'Z' (el navegador la
    interpretaria como hora local). Se normaliza aca, en un solo lugar.
    """
    if dt is not None and timezone.is_naive(dt):
        return dt.replace(tzinfo=tz_utc.utc)
    return dt


def margen():
    return timedelta(minutes=settings.RESERVA_MARGEN_MIN)


def en_chile(dt):
    return aware(dt).astimezone(ZONA_CHILE)


def _fuera_de(dt, desde, hasta):
    """True si la hora de Chile de `dt` queda fuera de [desde, hasta] ('HH:MM'). Sin limites: nunca."""
    if not desde or not hasta:
        return False
    hora = en_chile(dt).time().replace(second=0, microsecond=0)
    return not time.fromisoformat(desde) <= hora <= time.fromisoformat(hasta)


def error_atencion(ahora):
    """Mensaje si a esta hora no se atiende el registro de carreras, o None."""
    if _fuera_de(ahora, settings.ATENCION_DESDE, settings.ATENCION_HASTA):
        return (f'Fuera del horario de atención: las carreras se registran de '
                f'{settings.ATENCION_DESDE} a {settings.ATENCION_HASTA}.')
    return None


def error_recogida(recogida, ahora):
    """Mensaje si no se puede agendar para ese momento (solo hoy o manana, en el horario de recogidas)."""
    hoy = en_chile(ahora).date()
    if en_chile(recogida).date() not in (hoy, hoy + timedelta(days=1)):
        return 'Solo se puede agendar para hoy o para mañana.'
    if _fuera_de(recogida, settings.RESERVA_RECOGIDA_DESDE, settings.RESERVA_RECOGIDA_HASTA):
        return (f'Las recogidas agendadas van de {settings.RESERVA_RECOGIDA_DESDE} a '
                f'{settings.RESERVA_RECOGIDA_HASTA}.')
    return None


def tope_del_dia_alcanzado(recogida, otras_recogidas, ahora):
    """
    True si el conductor ya tiene RESERVA_MAX_POR_DIA reservas ese dia y todavia no se libera el
    tope (faltan mas de RESERVA_LIBERA_TOPE_H horas para la recogida que quiere tomar).
    """
    if aware(recogida) - aware(ahora) <= timedelta(hours=settings.RESERVA_LIBERA_TOPE_H):
        return False
    dia = en_chile(recogida).date()
    return sum(1 for r in otras_recogidas if en_chile(r).date() == dia) >= settings.RESERVA_MAX_POR_DIA


def franja_carrera(inicio, duracion_s, ahora):
    """
    (inicio, fin) que ocupa una carrera del dia: ir a buscar al pasajero y volver al hospital, mas
    el margen. Si ya se paso de lo estimado y sigue abierta, se considera ocupado hasta ahora.
    """
    inicio, ahora = aware(inicio), aware(ahora)
    return inicio, max(inicio + 2 * timedelta(seconds=duracion_s), ahora) + margen()


def reserva_choca_con_carrera(recogida, duracion_s, carrera):
    """True si la franja de la reserva se cruza con la franja `carrera` = (inicio, fin)."""
    inicio, fin = franja(recogida, duracion_s)
    return carrera[0] < fin and inicio < carrera[1]


def franja(recogida, duracion_s):
    """(inicio, fin) de la franja que ocupa una reserva."""
    recogida = aware(recogida)
    duracion = timedelta(seconds=duracion_s)
    return recogida - duracion - margen(), recogida + duracion + margen()


def hora_maxima_salida(recogida, duracion_s):
    """Hora limite para salir del hospital (y por tanto de la fila virtual) rumbo a esta reserva."""
    return franja(recogida, duracion_s)[0]


def alerta(estado, recogida, duracion_s, ahora):
    """
    Alerta que Central debe atender, calculada al leer (no hace falta una tarea
    programada):

    - 'SIN_CONDUCTOR': nadie tomo la reserva y ya falta poco (a
      RESERVA_ALERTA_SIN_CONDUCTOR_MIN de la hora maxima de salida) -> Central
      debe asignarla por telefono.
    - 'NO_CONFIRMADA': un conductor la tomo pero paso su hora maxima de salida
      (mas la tolerancia) y no pulso "Voy en camino" -> Central lo llama.
    """
    salida = hora_maxima_salida(recogida, duracion_s)
    if estado == 'PROGRAMADA' and ahora >= salida - timedelta(minutes=settings.RESERVA_ALERTA_SIN_CONDUCTOR_MIN):
        return 'SIN_CONDUCTOR'
    if estado == 'ASIGNADA' and ahora >= salida + timedelta(minutes=settings.RESERVA_TOLERANCIA_CONFIRMACION_MIN):
        return 'NO_CONFIRMADA'
    return None


def se_cruzan(a, b):
    """
    a y b son (recogida, duracion_s). Solo se permite una reserva cuando la
    franja de una termina antes (o justo cuando) empieza la otra.
    """
    inicio_a, fin_a = franja(*a)
    inicio_b, fin_b = franja(*b)
    return inicio_a < fin_b and inicio_b < fin_a
