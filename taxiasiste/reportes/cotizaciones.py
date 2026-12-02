"""
Registro y analisis de las cotizaciones de tarifa.

Cada calculo del cotizador deja una fila en COTIZACIONES (la ruta recomendada con su rango de
tarifa). El analisis es interno: cuanto se cotiza por dia, por rol y por conductor, para
poder mostrar numeros. Todo es una ESTIMACION del taximetro: lo que se cotiza no es lo que se
cobro, ni cada cotizacion termina en un viaje.
"""
import csv
import io
import logging
from collections import defaultdict
from datetime import datetime, time, timedelta, timezone as tz_utc
from zoneinfo import ZoneInfo

from django.db import transaction
from django.utils import timezone

from taxiasiste.moviles.models import Movil
from taxiasiste.solicitudes.models import Reserva

from .models import Cotizacion

logger = logging.getLogger(__name__)
MAX_TEXTO = 200
# El servidor guarda y trabaja en UTC; el analisis agrupa por dia y muestra la hora de Chile,
# para que un viaje de las 22:00 no cuente como del dia siguiente.
ZONA_CHILE = ZoneInfo('America/Santiago')


def _local(fecha_hora):
    """Las columnas TIMESTAMP se leen sin zona horaria (guardan UTC): se marcan como UTC y se pasan a hora de Chile."""
    if timezone.is_naive(fecha_hora):
        fecha_hora = fecha_hora.replace(tzinfo=tz_utc.utc)
    return fecha_hora.astimezone(ZONA_CHILE)


def _movil_del_usuario(usuario):
    """Movil del conductor (socio ligado a su usuario); None si no es conductor o no tiene movil."""
    if usuario is None:
        return None
    return Movil.objects.filter(socio__usuario=usuario).exclude(estado_operativo='INACTIVO').order_by('id_movil').first()


def registrar_cotizacion(request, origen_tipo, origen, destino, rutas):
    """
    Guarda la cotizacion que acaba de calcular el cotizador. `origen` y `destino` son los dicts
    del cotizador ({lat, lng, direccion}) y `rutas` la lista de rutas (la primera es la
    recomendada). Nunca debe tumbar la cotizacion: si falla, se deja en el log y se sigue.
    """
    try:
        if not rutas:
            return
        usuario = request.user if getattr(request.user, 'is_authenticated', False) else None
        recomendada = rutas[0]
        with transaction.atomic():  # savepoint: un fallo aqui no daña la transaccion de la peticion
            Cotizacion.objects.create(
                usuario=usuario,
                movil=_movil_del_usuario(usuario),
                origen_tipo=origen_tipo,
                origen=(origen.get('direccion') or '')[:MAX_TEXTO] or None,
                origen_lat=round(origen['lat'], 6) if origen.get('lat') is not None else None,
                origen_lng=round(origen['lng'], 6) if origen.get('lng') is not None else None,
                destino=(destino.get('direccion') or '')[:MAX_TEXTO] or '(sin dirección)',
                destino_lat=round(destino['lat'], 6) if destino.get('lat') is not None else None,
                destino_lng=round(destino['lng'], 6) if destino.get('lng') is not None else None,
                cantidad_rutas=len(rutas),
                distancia_m=int(recomendada['distancia_m']),
                duracion_s=int(recomendada['duracion_s']),
                tarifa_minima=int(recomendada['tarifa_minima']),
                tarifa_maxima=int(recomendada['tarifa_maxima']),
            )
    except Exception:  # noqa: BLE001 -- registrar nunca debe impedir cotizar
        logger.exception('No se pudo registrar la cotizacion')


def _rango(desde, hasta):
    """(inicio, fin) como datetimes con zona horaria, ambos dias incluidos (dias de Chile); por defecto los ultimos 30 dias."""
    hasta = hasta or datetime.now(ZONA_CHILE).date()
    desde = desde or (hasta - timedelta(days=29))
    inicio = datetime.combine(desde, time.min, tzinfo=ZONA_CHILE)
    fin = datetime.combine(hasta + timedelta(days=1), time.min, tzinfo=ZONA_CHILE)
    return desde, hasta, inicio, fin


def _redondeo(valor):
    return int(round(valor)) if valor is not None else 0


def _nombre_conductor(movil):
    socio = movil.socio
    return f'{socio.nombre} {socio.apellido}'.strip()


def resumen(desde=None, hasta=None):
    """Resumen de las cotizaciones del periodo, con el cruce de las reservas completadas por conductor."""
    desde, hasta, inicio, fin = _rango(desde, hasta)
    cotizaciones = list(Cotizacion.objects.select_related('usuario__rol', 'movil__socio')
                        .filter(fecha_hora__gte=inicio, fecha_hora__lt=fin).order_by('fecha_hora'))

    def medio(c):
        return (c.tarifa_minima + c.tarifa_maxima) / 2

    total = len(cotizaciones)
    base = {
        'cotizaciones': total,
        'tarifa_minima_promedio': _redondeo(sum(c.tarifa_minima for c in cotizaciones) / total) if total else 0,
        'tarifa_maxima_promedio': _redondeo(sum(c.tarifa_maxima for c in cotizaciones) / total) if total else 0,
        'tarifa_media_promedio': _redondeo(sum(medio(c) for c in cotizaciones) / total) if total else 0,
        'valor_cotizado_total': _redondeo(sum(medio(c) for c in cotizaciones)),
        'distancia_promedio_km': round(sum(c.distancia_m for c in cotizaciones) / total / 1000, 1) if total else 0,
        'duracion_promedio_min': round(sum(c.duracion_s for c in cotizaciones) / total / 60, 1) if total else 0,
    }

    por_dia, por_rol, por_origen = defaultdict(list), defaultdict(list), defaultdict(list)
    por_movil = defaultdict(list)
    for c in cotizaciones:
        por_dia[_local(c.fecha_hora).date().isoformat()].append(c)
        rol = c.usuario.rol.nombre_rol if c.usuario and c.usuario.rol else 'Sin usuario'
        por_rol[rol].append(c)
        por_origen[c.origen_tipo].append(c)
        if c.movil_id is not None:
            por_movil[int(c.movil_id)].append(c)

    def agrupar(grupos, clave):
        filas = [{clave: k, 'cotizaciones': len(v), 'tarifa_media_promedio': _redondeo(sum(medio(c) for c in v) / len(v)),
                  'valor_cotizado_total': _redondeo(sum(medio(c) for c in v))} for k, v in grupos.items()]
        return sorted(filas, key=lambda f: f[clave] if clave == 'fecha' else -f['cotizaciones'])

    # Reservas completadas en el periodo: el unico viaje con tarifa estimada guardada, por movil.
    reservas = {}
    for r in Reserva.objects.filter(estado='COMPLETADA', fecha_termino__gte=inicio, fecha_termino__lt=fin):
        if r.movil_id is None:
            continue
        acumulado = reservas.setdefault(int(r.movil_id), [0, 0])
        acumulado[0] += 1
        acumulado[1] += r.tarifa_estimada

    por_conductor = []
    for movil in Movil.objects.select_related('socio').filter(
            id_movil__in=set(por_movil) | set(reservas)).order_by('patente'):
        mias = por_movil.get(int(movil.pk), [])
        n_res, valor_res = reservas.get(int(movil.pk), (0, 0))
        por_conductor.append({
            'patente': movil.patente,
            'conductor': _nombre_conductor(movil),
            'cotizaciones': len(mias),
            'tarifa_media_promedio': _redondeo(sum(medio(c) for c in mias) / len(mias)) if mias else 0,
            'valor_cotizado_total': _redondeo(sum(medio(c) for c in mias)),
            'reservas_completadas': n_res,
            'reservas_valor_estimado': valor_res,
        })
    por_conductor.sort(key=lambda f: -(f['valor_cotizado_total'] + f['reservas_valor_estimado']))

    return {
        'periodo': {'desde': desde.isoformat(), 'hasta': hasta.isoformat()},
        'total': base,
        'por_dia': agrupar(por_dia, 'fecha'),
        'por_rol': agrupar(por_rol, 'rol'),
        'por_origen': agrupar(por_origen, 'origen_tipo'),
        'por_conductor': por_conductor,
        'nota': ('Son estimaciones del taxímetro, no cobros reales: una cotización no siempre termina en un viaje. '
                 '"Cotizado" es lo que el conductor consultó; "reservas" son los viajes agendados completados, '
                 'valorizados con su tarifa estimada.'),
    }


COLUMNAS_CSV = ['fecha_hora', 'usuario', 'rol', 'patente', 'origen_tipo', 'origen', 'destino', 'rutas',
                'distancia_km', 'duracion_min', 'tarifa_minima', 'tarifa_maxima', 'tarifa_media']


def detalle_csv(desde=None, hasta=None):
    """Una fila por cotizacion del periodo, lista para abrir en Excel (separador ';' y UTF-8 con BOM)."""
    _, _, inicio, fin = _rango(desde, hasta)
    salida = io.StringIO()
    salida.write('﻿')
    escritor = csv.writer(salida, delimiter=';')
    escritor.writerow(COLUMNAS_CSV)
    qs = (Cotizacion.objects.select_related('usuario__rol', 'movil')
          .filter(fecha_hora__gte=inicio, fecha_hora__lt=fin).order_by('fecha_hora'))
    for c in qs:
        escritor.writerow([
            _local(c.fecha_hora).strftime('%Y-%m-%d %H:%M'),
            c.usuario.username if c.usuario else '',
            c.usuario.rol.nombre_rol if c.usuario and c.usuario.rol else '',
            c.movil.patente if c.movil else '',
            c.origen_tipo, c.origen or '', c.destino, c.cantidad_rutas,
            f'{c.distancia_m / 1000:.1f}'.replace('.', ','), f'{c.duracion_s / 60:.0f}',
            c.tarifa_minima, c.tarifa_maxima, round(c.tarifa_media),
        ])
    return salida.getvalue()
