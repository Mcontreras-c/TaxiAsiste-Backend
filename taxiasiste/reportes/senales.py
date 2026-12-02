"""Cada vez que se guarda una solicitud del dia o una reserva se actualiza su fila en COTIZACIONES."""
from django.db.models.signals import post_save, pre_delete
from django.dispatch import receiver

from taxiasiste.solicitudes.models import Reserva, Solicitud

from . import cotizaciones


@receiver(post_save, sender=Solicitud, dispatch_uid='cotizacion_solicitud')
def solicitud_guardada(sender, instance, raw=False, **kwargs):
    if not raw:
        cotizaciones.sincronizar('DEL_DIA', instance)


@receiver(post_save, sender=Reserva, dispatch_uid='cotizacion_reserva')
def reserva_guardada(sender, instance, raw=False, **kwargs):
    if not raw:
        cotizaciones.sincronizar('AGENDADA', instance)


@receiver(pre_delete, sender=Solicitud, dispatch_uid='cotizacion_solicitud_borrada')
@receiver(pre_delete, sender=Reserva, dispatch_uid='cotizacion_reserva_borrada')
def carrera_borrada(sender, instance, **kwargs):
    cotizaciones.anular_por_borrado(instance)
