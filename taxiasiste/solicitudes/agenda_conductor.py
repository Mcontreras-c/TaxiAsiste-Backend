"""
Choques entre la agenda de un movil (reservas) y las carreras del dia (solicitudes), y el reparto
parejo de las reservas. Las reglas puras estan en reservas_logic.py.
"""
import logging

from django.conf import settings
from django.utils import timezone

from . import reservas_logic
from .models import Reserva

logger = logging.getLogger(__name__)

# Reservas que cuentan para el tope del dia: las que el conductor tiene o ya hizo.
ESTADOS_QUE_CUENTAN = ('ASIGNADA', 'EN_CAMINO', 'COMPLETADA', 'PASAJERO_AUSENTE')


def duracion_carrera_s(solicitud):
    """Segundos entre la recogida y el hospital: lo ya registrado; si no, se calcula; si no, un valor supuesto."""
    from taxiasiste.reportes import cotizaciones
    from taxiasiste.reportes.models import Cotizacion

    fila = Cotizacion.objects.filter(folio=solicitud.folio, duracion_s__isnull=False).first()
    if fila:
        return fila.duracion_s
    try:
        estimacion = cotizaciones.estimar_ruta_solicitud(solicitud)
    except Exception:  # noqa: BLE001 -- sin Google se usa el valor supuesto
        logger.exception('No se pudo estimar la duracion de %s', solicitud.folio)
        estimacion = None
    if estimacion:
        solicitud.estimacion = estimacion  # se reutiliza al registrar la carrera (sin pedirla de nuevo)
        return estimacion[1]
    return settings.CARRERA_DURACION_SUPUESTA_S


def reservas_activas(movil):
    return list(Reserva.objects.filter(movil=movil, estado__in=Reserva.ESTADOS_ACTIVOS)
                .order_by('fecha_hora_recogida'))


def reserva_que_choca(activas, duracion_s, ahora=None):
    """Primera reserva de `activas` que impide hacer ahora una carrera del dia de esa duracion, o None."""
    ahora = ahora or timezone.now()
    carrera = reservas_logic.franja_carrera(ahora, duracion_s, ahora)
    return next((r for r in activas if reservas_logic.reserva_choca_con_carrera(
        r.fecha_hora_recogida, r.duracion_estimada_s, carrera)), None)


def mensaje_choque(reserva, duracion_s, movil, es_el_conductor):
    salida = reservas_logic.en_chile(reservas_logic.hora_maxima_salida(
        reserva.fecha_hora_recogida, reserva.duracion_estimada_s)).strftime('%H:%M')
    recogida = reservas_logic.en_chile(reserva.fecha_hora_recogida).strftime('%H:%M')
    minutos = round((2 * duracion_s) / 60) + settings.RESERVA_MARGEN_MIN
    if es_el_conductor:
        return (f'No te alcanza el tiempo: tienes la reserva de las {recogida} ({reserva.folio}) y debes salir '
                f'a las {salida}. Esta carrera te ocupa unos {minutos} minutos.')
    return (f'El móvil {movil.patente} no alcanza: tiene la reserva de las {recogida} ({reserva.folio}) y debe '
            f'salir a las {salida}. Esta carrera lo ocupa unos {minutos} minutos. Elige otro móvil.')


def carreras_abiertas(movil, ahora=None):
    """[(solicitud, (inicio, fin))] de las carreras del dia que el movil esta haciendo."""
    ahora = ahora or timezone.now()
    abiertas = movil.solicitudes.filter(estado__in=['ASIGNADO', 'EN_CURSO'])
    return [(s, reservas_logic.franja_carrera(s.fecha_asignacion or ahora, duracion_carrera_s(s), ahora))
            for s in abiertas]


def carrera_que_choca(reserva, abiertas):
    return next((s for s, carrera in abiertas if reservas_logic.reserva_choca_con_carrera(
        reserva.fecha_hora_recogida, reserva.duracion_estimada_s, carrera)), None)


def recogidas_que_cuentan(movil, ahora=None):
    """Horas de recogida de las reservas del movil que cuentan para el tope diario (de ayer en adelante)."""
    from datetime import timedelta
    desde = (ahora or timezone.now()) - timedelta(days=1)
    return list(Reserva.objects.filter(movil=movil, estado__in=ESTADOS_QUE_CUENTAN, fecha_hora_recogida__gte=desde)
                .values_list('fecha_hora_recogida', flat=True))


def mensaje_tope():
    return (f'Ya tienes {settings.RESERVA_MAX_POR_DIA} reservas para ese día. Si faltando '
            f'{settings.RESERVA_LIBERA_TOPE_H} horas sigue sin conductor, podrás tomarla.')
