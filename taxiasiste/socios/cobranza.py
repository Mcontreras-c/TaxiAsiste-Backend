"""
Reglas de la cuota semanal. El plazo se mide con la hora de Chile (la base guarda en UTC):
una cuota vence a la hora configurada de su dia de vencimiento, no a la medianoche UTC.
"""
import datetime
from zoneinfo import ZoneInfo

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from taxiasiste.moviles import bloqueo as movil_bloqueo
from taxiasiste.moviles.models import Movil
from taxiasiste.reportes.models import HistorialEvento

from .models import Bloqueo, ConfigCobranza, Cuota

ZONA = ZoneInfo('America/Santiago')
SEMANA = datetime.timedelta(days=7)
DIAS = ('lunes', 'martes', 'miércoles', 'jueves', 'viernes', 'sábado', 'domingo')


def configuracion():
    return ConfigCobranza.objects.get_or_create(pk=1)[0]


def ahora_chile(ahora=None):
    return (ahora or timezone.now()).astimezone(ZONA)


def hoy():
    return ahora_chile().date()


def lunes_de(fecha):
    return fecha - datetime.timedelta(days=fecha.weekday())


def dia_de_vencimiento(periodo, config):
    """Fecha en que vence la semana que parte el lunes `periodo`."""
    return lunes_de(periodo) + datetime.timedelta(days=config.dia_vencimiento)


def momento_limite(fecha, config):
    return datetime.datetime.combine(fecha, config.hora_vencimiento, tzinfo=ZONA)


def limite_de(periodo, config):
    return momento_limite(dia_de_vencimiento(periodo, config), config)


def texto_plazo(momento):
    return f'{DIAS[momento.weekday()]} {momento:%d-%m} a las {momento:%H:%M}'


def filtro_vencidas(config=None, ahora=None):
    """Condicion sobre Cuota: sin pagar y con el plazo ya cumplido."""
    config = config or configuracion()
    local = ahora_chile(ahora)
    plazo = Q(fecha_vencimiento__lt=local.date())
    if local.time() >= config.hora_vencimiento:
        plazo |= Q(fecha_vencimiento=local.date())
    return Q(estado_pago='VENCIDO') | (Q(estado_pago='PENDIENTE') & plazo)


def bloquear_por_cuota(socio, motivo, usuario=None):
    """Bloquea por no pago. Devuelve True si el bloqueo es nuevo."""
    nuevo = not Bloqueo.objects.filter(socio=socio, activo=1, tipo_bloqueo='CUOTA_VENCIDA').exists()
    if nuevo:
        Bloqueo.objects.create(
            socio=socio, usuario_registra=usuario, motivo=motivo[:200],
            tipo_bloqueo='CUOTA_VENCIDA', fecha_inicio=hoy(), activo=1,
        )
    if socio.estado_socio != 'BLOQUEADO':
        socio.estado_socio = 'BLOQUEADO'
        socio.save(update_fields=['estado_socio'])
    return nuevo


def desbloquear_si_al_dia(socio):
    """Despues de un pago: levanta el bloqueo por cuotas si ya no debe nada vencido."""
    if Cuota.objects.filter(filtro_vencidas(), socio=socio).exists():
        return
    levantados = Bloqueo.objects.filter(socio=socio, activo=1, tipo_bloqueo='CUOTA_VENCIDA').update(
        activo=0, fecha_fin=hoy())
    # Un bloqueo disciplinario o manual sigue en pie aunque pague.
    if levantados and socio.estado_socio == 'BLOQUEADO' and not Bloqueo.objects.filter(socio=socio, activo=1).exists():
        socio.estado_socio = 'ACTIVO'
        socio.save(update_fields=['estado_socio'])
        movil_bloqueo.reconectar(socio)


@transaction.atomic
def cerrar(periodo, monto, motivo, config=None, usuario=None):
    """
    Deja VENCIDA la cuota de la semana de todo socio con movil activo que no la haya pagado,
    y lo bloquea. No toca pagadas ni exentas, ni a quien ingreso despues del plazo.
    """
    config = config or configuracion()
    vencimiento = dia_de_vencimiento(periodo, config)
    cuotas = {c.socio_id: c for c in Cuota.objects.select_for_update().filter(periodo=periodo)}
    socios = {m.socio_id: m.socio
              for m in Movil.objects.exclude(estado_operativo='INACTIVO').select_related('socio')}

    resultado = {'recaudado': 0.0, 'cuotas_vencidas': 0, 'socios_bloqueados': 0}
    for id_socio, socio in socios.items():
        cuota = cuotas.get(id_socio)
        if cuota and cuota.estado_pago == 'PAGADO':
            resultado['recaudado'] += float(cuota.monto)
            continue
        if cuota and cuota.estado_pago == 'EXENTO':
            continue
        if socio.estado_socio == 'INACTIVO' or (socio.fecha_ingreso and socio.fecha_ingreso > vencimiento):
            continue
        if cuota is None:
            Cuota.objects.create(socio=socio, periodo=periodo, monto=monto,
                                 fecha_vencimiento=vencimiento, estado_pago='VENCIDO')
        elif cuota.estado_pago != 'VENCIDO':
            cuota.estado_pago = 'VENCIDO'
            cuota.save(update_fields=['estado_pago'])
        resultado['cuotas_vencidas'] += 1
        resultado['socios_bloqueados'] += bloquear_por_cuota(socio, motivo, usuario)
    return resultado


def _con_candado():
    configuracion()
    return ConfigCobranza.objects.select_for_update().get(pk=1)


@transaction.atomic
def cierre_automatico(ahora=None):
    """
    Cierra la ultima semana cuyo plazo ya se cumplio, una sola vez. Nunca aplica un plazo que
    ya habia pasado cuando se fijo la regla: activar o cambiar el plazo no bloquea a nadie al instante.
    """
    config = _con_candado()
    if not config.bloqueo_automatico or config.regla_desde is None:
        return None
    local = ahora_chile(ahora)
    periodo = lunes_de(local.date())
    if limite_de(periodo, config) > local:
        periodo -= SEMANA
    if limite_de(periodo, config) <= config.regla_desde:
        return None
    if config.ultimo_cierre and periodo <= config.ultimo_cierre:
        return None

    resultado = cerrar(periodo, config.monto_semanal, f'Plazo vencido sin pago — semana {periodo}', config)
    config.ultimo_cierre = periodo
    config.save(update_fields=['ultimo_cierre'])
    HistorialEvento.objects.create(
        entidad_tipo='USUARIO', entidad_id=config.usuario_actualiza_id or 0, evento='CIERRE_AUTOMATICO',
        detalle=f'Semana {periodo}: {resultado["cuotas_vencidas"]} cuota(s) vencida(s), '
                f'{resultado["socios_bloqueados"]} socio(s) bloqueado(s)',
    )
    return {'periodo': periodo, **resultado}


@transaction.atomic
def guardar_configuracion(datos, usuario, ahora=None):
    config = _con_candado()
    momento = ahora or timezone.now()
    cambia_regla = any(getattr(config, campo) != datos[campo]
                       for campo in ('dia_vencimiento', 'hora_vencimiento', 'bloqueo_automatico'))
    for campo, valor in datos.items():
        setattr(config, campo, valor)
    if cambia_regla or config.regla_desde is None:
        config.regla_desde = momento
        semana = lunes_de(ahora_chile(momento).date())
        # Plazo nuevo y todavia por cumplirse: esta semana puede volver a cerrarse.
        if limite_de(semana, config) > momento and config.ultimo_cierre and config.ultimo_cierre >= semana:
            config.ultimo_cierre = None
    config.usuario_actualiza = usuario
    config.fecha_actualizacion = momento
    config.save()
    return config


def proximo_bloqueo(config, ahora=None):
    """Cuando aplicara el bloqueo automatico la proxima vez, o None si esta apagado."""
    if not config.bloqueo_automatico or config.regla_desde is None:
        return None
    local = ahora_chile(ahora)
    periodo = lunes_de(local.date())
    while limite_de(periodo, config) <= local or (config.ultimo_cierre and periodo <= config.ultimo_cierre):
        periodo += SEMANA
    return limite_de(periodo, config)


def datos_configuracion(config=None, ahora=None):
    config = config or configuracion()
    siguiente = proximo_bloqueo(config, ahora)
    return {
        'monto_semanal': int(config.monto_semanal),
        'dia_vencimiento': config.dia_vencimiento,
        'hora_vencimiento': config.hora_vencimiento.strftime('%H:%M'),
        'bloqueo_automatico': config.bloqueo_automatico,
        'proximo_bloqueo': siguiente.isoformat() if siguiente else None,
    }
