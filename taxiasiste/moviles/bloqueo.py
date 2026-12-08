"""
Quien esta bloqueado no puede trabajar: ni conectarse, ni entrar a la fila, ni recibir carreras o
reservas. Esta bloqueado un movil si lo esta su socio o el vehiculo mismo.

Lo que ya venia haciendo (una carrera asignada, una reserva en camino, un llamado confirmado con
"Voy") lo termina, para no dejar botado a un pasajero.
"""
from datetime import timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from taxiasiste.socios.models import Bloqueo
from taxiasiste.solicitudes.models import Reserva, ReservaEvento

from .models import SEGUNDOS_ONLINE, FilaBase, Movil


def filtro_bloqueados(prefijo=''):
    """Condicion de bloqueo para consultar moviles (prefijo='movil__' desde la fila o las reservas)."""
    return (Q(**{f'{prefijo}socio__estado_socio': 'BLOQUEADO'})
            | Q(**{f'{prefijo}estado_operativo': 'BLOQUEADO'}))


def esta_bloqueado(movil):
    return movil.estado_operativo == 'BLOQUEADO' or movil.socio.estado_socio == 'BLOQUEADO'


def mensaje_conductor(socio, no_puede):
    """Le dice al propio conductor por que y como resolverlo. `no_puede`: 'entrar a la fila', etc."""
    if socio.estado_socio != 'BLOQUEADO':
        return f'No puedes {no_puede}: tu vehículo está bloqueado. Habla con la directiva.'
    tipos = set(Bloqueo.objects.filter(socio=socio, activo=1).values_list('tipo_bloqueo', flat=True))
    if tipos == {'CUOTA_VENCIDA'}:
        return f'No puedes {no_puede}: tienes cuotas sin pagar. Paga al Tesorero para volver.'
    return f'No puedes {no_puede}: estás bloqueado. Habla con la directiva.'


def estado_al_quedar_libre(movil):
    """Estado de un movil que termina un servicio."""
    return 'INACTIVO' if movil.socio.estado_socio == 'BLOQUEADO' else 'DISPONIBLE'


def retirar_de_la_fila(ahora=None):
    """Saca de la fila a los bloqueados, salvo un llamado ya confirmado con "Voy". Devuelve cuantos."""
    ahora = ahora or timezone.now()
    sacables = Q(estado='EN_ESPERA') | Q(estado='LLAMADO', confirmado_en__isnull=True)
    pks = list(FilaBase.objects.filter(sacables & filtro_bloqueados('movil__')).values_list('pk', flat=True))

    retirados = 0
    for pk in pks:
        with transaction.atomic():
            # Se vuelve a comprobar con la fila tomada: pudo confirmar o salir entretanto.
            actual = FilaBase.objects.select_for_update().filter(sacables, pk=pk).first()
            if actual is None:
                continue
            actual.estado = 'RETIRADO'
            actual.fecha_salida = ahora
            actual.motivo_salida = 'bloqueado'
            actual.save(update_fields=['estado', 'fecha_salida', 'motivo_salida'])
            retirados += 1
    return retirados


def liberar_reservas():
    """Las reservas tomadas que aun no parten vuelven a quedar libres para otro movil."""
    pks = list(Reserva.objects.filter(filtro_bloqueados('movil__'), estado='ASIGNADA')
               .values_list('pk', flat=True))

    liberadas = 0
    for pk in pks:
        with transaction.atomic():
            reserva = Reserva.objects.select_for_update().filter(pk=pk, estado='ASIGNADA').first()
            if reserva is None:
                continue
            movil = reserva.movil
            reserva.estado = 'PROGRAMADA'
            reserva.movil = None
            reserva.fecha_tomada = None
            reserva.save(update_fields=['estado', 'movil', 'fecha_tomada'])
            ReservaEvento.objects.create(
                reserva=reserva, movil=movil, tipo='LIBERADA_POR_BLOQUEO',
                detalle='El conductor quedó bloqueado.',
            )
            liberadas += 1
    return liberadas


def sacar_de_servicio(ahora=None):
    """
    Aplica el bloqueo a lo que ya estaba andando; es seguro repetirla (la corre el temporizador).
    Devuelve (sacados_de_la_fila, reservas_liberadas).
    """
    fuera = retirar_de_la_fila(ahora)
    liberadas = liberar_reservas()
    Movil.objects.filter(socio__estado_socio='BLOQUEADO', estado_operativo='DISPONIBLE').update(
        estado_operativo='INACTIVO')
    return fuera, liberadas


def reconectar(socio, ahora=None):
    """Al desbloquear: si la app del conductor sigue abierta (reporta ubicacion), queda disponible."""
    limite = (ahora or timezone.now()) - timedelta(seconds=SEGUNDOS_ONLINE)
    Movil.objects.filter(
        socio=socio, estado_operativo='INACTIVO', ubicacion_actual__actualizado_en__gte=limite,
    ).update(estado_operativo='DISPONIBLE')
