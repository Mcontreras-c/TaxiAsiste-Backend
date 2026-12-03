"""
Aviso al dueño de una cuenta cuando queda bloqueada.

Se engancha al guardar el Usuario y el Socio, asi cubre todos los caminos (bloqueo manual,
cierre de semana o de periodo por cuotas impagas, cambio de estado de la cuenta). Solo avisa
cuando el estado PASA a BLOQUEADO, una vez confirmada la transaccion. El correo sale en segundo
plano: el servidor de correo puede tardar mas de lo que el panel web espera una respuesta, y ni
esa demora ni un fallo del envio deben afectar al bloqueo.

Desde aca solo sale el correo. El aviso por WhatsApp lo envia una persona desde el panel web
(Socios, boton "Avisar por WhatsApp"), con el mismo texto del correo.
"""
import logging

from django.db import transaction
from django.db.models.signals import post_save, pre_save
from django.dispatch import receiver

from taxiasiste.socios.models import Socio
from taxiasiste.utils import segundo_plano

from .emails import enviar_aviso_bloqueo
from .models import Usuario

logger = logging.getLogger(__name__)


def _encolar(usuario, nombre):
    segundo_plano.encolar(_avisar, usuario, nombre)


def _pasa_a_bloqueado(instancia, campo, update_fields):
    if update_fields is not None and campo not in update_fields:
        return False  # por ejemplo, al iniciar sesion: no se consulta nada
    if not instancia.pk or getattr(instancia, campo) != 'BLOQUEADO':
        return False
    anterior = type(instancia).objects.filter(pk=instancia.pk).values_list(campo, flat=True).first()
    return anterior is not None and anterior != 'BLOQUEADO'  # None = se esta creando


def _avisar(usuario, nombre):
    try:
        enviar_aviso_bloqueo(usuario, nombre)
    except Exception:  # noqa: BLE001 -- avisar nunca debe impedir el bloqueo
        logger.exception('No se pudo avisar el bloqueo al usuario %s', usuario.username)


@receiver(pre_save, sender=Usuario, dispatch_uid='bloqueo_usuario_antes')
def usuario_antes_de_guardar(sender, instance, raw=False, update_fields=None, **kwargs):
    instance._avisar_bloqueo = not raw and _pasa_a_bloqueado(instance, 'estado', update_fields)


@receiver(post_save, sender=Usuario, dispatch_uid='bloqueo_usuario_despues')
def usuario_guardado(sender, instance, **kwargs):
    if getattr(instance, '_avisar_bloqueo', False):
        instance._avisar_bloqueo = False
        nombre = f'{instance.nombre or ""} {instance.apellido or ""}'.strip() or instance.username
        transaction.on_commit(lambda: _encolar(instance, nombre))


@receiver(pre_save, sender=Socio, dispatch_uid='bloqueo_socio_antes')
def socio_antes_de_guardar(sender, instance, raw=False, update_fields=None, **kwargs):
    instance._avisar_bloqueo = not raw and _pasa_a_bloqueado(instance, 'estado_socio', update_fields)


@receiver(post_save, sender=Socio, dispatch_uid='bloqueo_socio_despues')
def socio_guardado(sender, instance, **kwargs):
    if not getattr(instance, '_avisar_bloqueo', False):
        return
    instance._avisar_bloqueo = False
    usuario = instance.usuario
    if usuario is None:
        logger.warning('Socio %s bloqueado sin cuenta de acceso -- no hay correo al que avisar.', instance.pk)
        return
    nombre = f'{instance.nombre} {instance.apellido}'
    transaction.on_commit(lambda: _encolar(usuario, nombre))
