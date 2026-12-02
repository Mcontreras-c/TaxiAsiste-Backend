"""
Valor estimado de las carreras que los moviles toman por la aplicacion.

Cada vez que una solicitud del dia o una reserva (agendada) queda en manos de un movil se
guarda una fila en COTIZACIONES con su tarifa estimada; luego pasa a COMPLETADA o ANULADA
segun como termine. Se engancha al guardar los modelos (ver apps.py), asi cubre todos los
caminos: el conductor la toma, Central la asigna, se suelta, se cancela o se da de baja.

Las consultas sueltas del cotizador no se guardan. Todo es una ESTIMACION del taximetro: no
es el cobro real. El analisis lo corre quien administra la base (manage.py reporte_cotizaciones).
"""
import csv
import io
import logging
from collections import defaultdict
from datetime import datetime, time, timedelta, timezone as tz_utc
from zoneinfo import ZoneInfo

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from taxiasiste.moviles.models import Movil
from taxiasiste.solicitudes.models import DESTINO_UNICO

from .models import Cotizacion

logger = logging.getLogger(__name__)
# El servidor guarda y trabaja en UTC; el analisis agrupa por dia y muestra la hora de Chile,
# para que una carrera de las 22:00 no cuente como del dia siguiente.
ZONA_CHILE = ZoneInfo('America/Santiago')

# estado de la carrera -> estado de su fila (None = la fila vigente se anula)
ESTADOS_DEL_DIA = {'ASIGNADO': 'ASIGNADA', 'EN_CURSO': 'ASIGNADA', 'COMPLETADO': 'COMPLETADA'}
ESTADOS_AGENDADA = {'ASIGNADA': 'ASIGNADA', 'EN_CAMINO': 'ASIGNADA', 'COMPLETADA': 'COMPLETADA'}


# ------------------------------------------------------------------ registro

def estimar_ruta_solicitud(solicitud):
    """
    (distancia_m, duracion_s, tarifa) desde el punto de recogida hasta el hospital, o None si no
    se pudo calcular (sin direccion ubicable o sin respuesta de Google).
    """
    from taxiasiste.views import calcular_ruta_a_destino_texto, calcular_tarifa_estimada, geocodificar_direccion

    if getattr(solicitud, 'estimacion', None):  # ya calculada al revisar si el movil alcanzaba
        return solicitud.estimacion
    lat, lng = solicitud.origen_lat, solicitud.origen_lng
    if lat is None or lng is None:
        lat, lng, _formateada, _error = geocodificar_direccion(solicitud.origen)
        if lat is None:
            return None
    data, error = calcular_ruta_a_destino_texto(float(lat), float(lng), DESTINO_UNICO)
    if error:
        return None
    tramo = data['routes'][0]['legs'][0]
    distancia, duracion = tramo['distance']['value'], tramo['duration']['value']
    return distancia, duracion, calcular_tarifa_estimada(distancia, duracion)


def _valorizar(fila, tipo, carrera):
    if tipo == 'AGENDADA':
        # la reserva ya trae su tarifa estimada desde que Central la agendo
        fila.distancia_m, fila.duracion_s, fila.tarifa_estimada = (
            carrera.distancia_estimada_m, carrera.duracion_estimada_s, carrera.tarifa_estimada)
        return
    try:
        estimacion = estimar_ruta_solicitud(carrera)
    except Exception:  # noqa: BLE001 -- sin valor se puede recalcular despues
        logger.exception('No se pudo estimar la tarifa de %s', carrera.folio)
        return
    if estimacion:
        fila.distancia_m, fila.duracion_s, fila.tarifa_estimada = estimacion


def sincronizar(tipo, carrera):
    """Deja la fila de la carrera acorde a quien la tiene y en que estado esta. Nunca lanza errores."""
    try:
        with transaction.atomic():  # savepoint: un fallo aqui no daña la operacion de la carrera
            estados = ESTADOS_DEL_DIA if tipo == 'DEL_DIA' else ESTADOS_AGENDADA
            estado = estados.get(carrera.estado) if carrera.movil_id else None
            vigentes = list(Cotizacion.objects.filter(folio=carrera.folio).exclude(estado='ANULADA'))
            fila = next((f for f in vigentes if estado and int(f.movil_id) == int(carrera.movil_id)), None)
            ahora = timezone.now()
            for otra in vigentes:  # se solto, se cancelo o paso a otro movil
                if otra is not fila:
                    otra.estado, otra.fecha_termino = 'ANULADA', ahora
                    otra.save(update_fields=['estado', 'fecha_termino'])
            if estado is None:
                return
            if fila is None:
                fila = Cotizacion(
                    tipo=tipo, folio=carrera.folio, movil_id=carrera.movil_id,
                    solicitud=carrera if tipo == 'DEL_DIA' else None,
                    reserva=carrera if tipo == 'AGENDADA' else None,
                    origen=carrera.origen, destino=carrera.destino or DESTINO_UNICO,
                )
            es_nueva = fila.id_cotizacion is None
            cambios = ['estado']
            if fila.tarifa_estimada is None:
                _valorizar(fila, tipo, carrera)
                cambios += ['distancia_m', 'duracion_s', 'tarifa_estimada']
            fila.estado = estado
            if estado == 'COMPLETADA' and fila.fecha_termino is None:
                fila.fecha_termino = carrera.fecha_termino or ahora
                cambios.append('fecha_termino')
            # al actualizar se guardan solo los campos que cambian (las fechas leidas no se reescriben)
            fila.save(update_fields=None if es_nueva else cambios)
    except Exception:  # noqa: BLE001 -- registrar nunca debe impedir tomar o terminar una carrera
        logger.exception('No se pudo registrar la carrera %s', getattr(carrera, 'folio', '?'))


def anular_por_borrado(carrera):
    Cotizacion.objects.filter(folio=carrera.folio).exclude(estado='ANULADA').update(
        estado='ANULADA', fecha_termino=timezone.now())


def recalcular_faltantes():
    """Reintenta valorizar las carreras del dia que quedaron sin tarifa (por ejemplo, si fallo Google)."""
    completadas = 0
    for fila in Cotizacion.objects.select_related('solicitud').filter(
            tarifa_estimada__isnull=True, solicitud__isnull=False).exclude(estado='ANULADA'):
        _valorizar(fila, 'DEL_DIA', fila.solicitud)
        if fila.tarifa_estimada is not None:
            fila.save(update_fields=['distancia_m', 'duracion_s', 'tarifa_estimada'])
            completadas += 1
    return completadas


# ------------------------------------------------------------------- reporte

def _local(fecha_hora):
    """Las columnas TIMESTAMP se leen sin zona horaria (guardan UTC): se marcan como UTC y se pasan a hora de Chile."""
    if timezone.is_naive(fecha_hora):
        fecha_hora = fecha_hora.replace(tzinfo=tz_utc.utc)
    return fecha_hora.astimezone(ZONA_CHILE)


def _rango(desde, hasta):
    """(inicio, fin) con zona horaria, ambos dias incluidos (dias de Chile); por defecto los ultimos 30 dias."""
    hasta = hasta or datetime.now(ZONA_CHILE).date()
    desde = desde or (hasta - timedelta(days=29))
    inicio = datetime.combine(desde, time.min, tzinfo=ZONA_CHILE)
    fin = datetime.combine(hasta + timedelta(days=1), time.min, tzinfo=ZONA_CHILE)
    return desde, hasta, inicio, fin


def _del_periodo(inicio, fin):
    """Las completadas cuentan el dia en que terminaron; las demas, el dia en que se tomaron."""
    return (Cotizacion.objects.select_related('movil__socio')
            .filter(Q(estado='COMPLETADA', fecha_termino__gte=inicio, fecha_termino__lt=fin)
                    | (~Q(estado='COMPLETADA') & Q(fecha_asignacion__gte=inicio, fecha_asignacion__lt=fin)))
            .order_by('fecha_asignacion'))


def _fecha_de(fila):
    return _local(fila.fecha_termino if fila.estado == 'COMPLETADA' and fila.fecha_termino else fila.fecha_asignacion)


def _cifras(filas):
    valores = [f.tarifa_estimada for f in filas if f.tarifa_estimada is not None]
    return {
        'carreras': len(filas),
        'agendadas': sum(1 for f in filas if f.tipo == 'AGENDADA'),
        'del_dia': sum(1 for f in filas if f.tipo == 'DEL_DIA'),
        'valor': sum(valores),
        'promedio': int(round(sum(valores) / len(valores))) if valores else 0,
        'sin_valor': len(filas) - len(valores),
    }


def resumen(desde=None, hasta=None):
    """Resumen del periodo. Las cifras de dinero consideran solo las carreras COMPLETADAS."""
    desde, hasta, inicio, fin = _rango(desde, hasta)
    filas = list(_del_periodo(inicio, fin))
    completadas = [f for f in filas if f.estado == 'COMPLETADA']

    por_dia, por_tipo, por_movil = defaultdict(list), defaultdict(list), defaultdict(list)
    for f in completadas:
        por_dia[_fecha_de(f).date().isoformat()].append(f)
        por_tipo[f.tipo].append(f)
        por_movil[int(f.movil_id)].append(f)

    por_conductor = []
    for movil in Movil.objects.select_related('socio').filter(id_movil__in=por_movil):
        por_conductor.append({'patente': movil.patente,
                              'conductor': f'{movil.socio.nombre} {movil.socio.apellido}'.strip(),
                              **_cifras(por_movil[int(movil.pk)])})
    por_conductor.sort(key=lambda c: (-c['valor'], c['patente']))

    return {
        'periodo': {'desde': desde.isoformat(), 'hasta': hasta.isoformat()},
        'completadas': _cifras(completadas),
        'en_curso': sum(1 for f in filas if f.estado == 'ASIGNADA'),
        'anuladas': sum(1 for f in filas if f.estado == 'ANULADA'),
        'por_dia': [{'fecha': k, **_cifras(v)} for k, v in sorted(por_dia.items())],
        'por_tipo': [{'tipo': k, **_cifras(v)} for k, v in sorted(por_tipo.items())],
        'por_conductor': por_conductor,
        'nota': ('Son estimaciones del taxímetro de las carreras tomadas en la aplicación, no cobros reales. '
                 'Las cifras de dinero cuentan solo las carreras completadas.'),
    }


COLUMNAS_CSV = ['fecha', 'hora', 'folio', 'tipo', 'estado', 'patente', 'conductor', 'origen', 'destino',
                'distancia_km', 'duracion_min', 'tarifa_estimada']


def detalle_csv(desde=None, hasta=None):
    """Una fila por carrera del periodo, lista para abrir en Excel (separador ';' y UTF-8 con BOM)."""
    _, _, inicio, fin = _rango(desde, hasta)
    salida = io.StringIO()
    salida.write('\ufeff')
    escritor = csv.writer(salida, delimiter=';')
    escritor.writerow(COLUMNAS_CSV)
    for f in _del_periodo(inicio, fin):
        cuando = _fecha_de(f)
        escritor.writerow([
            cuando.strftime('%Y-%m-%d'), cuando.strftime('%H:%M'), f.folio, f.tipo, f.estado, f.movil.patente,
            f'{f.movil.socio.nombre} {f.movil.socio.apellido}'.strip(), f.origen, f.destino,
            f'{f.distancia_m / 1000:.1f}'.replace('.', ',') if f.distancia_m is not None else '',
            f'{f.duracion_s / 60:.0f}' if f.duracion_s is not None else '',
            f.tarifa_estimada if f.tarifa_estimada is not None else '',
        ])
    return salida.getvalue()
