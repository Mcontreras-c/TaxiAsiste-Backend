"""
Dos moviles no se pueden quedar con la misma solicitud, aunque toquen "Aceptar" casi al mismo tiempo.

Para reproducir el cruce sin hilos, el segundo movil se cuela justo despues de que la peticion del
primero leyo la solicitud como PENDIENTE y antes de que la guarde.
"""
import pytest

from taxiasiste.moviles import bloqueo
from taxiasiste.solicitudes.models import Solicitud


@pytest.fixture
def solicitud(db):
    return Solicitud.objects.create(origen='Plaza de Armas', destino='Hospital')


@pytest.fixture
def conductor(crear_usuario, crear_socio, crear_movil):
    contador = {'n': 0}

    def _crear():
        contador['n'] += 1
        n = contador['n']
        usuario = crear_usuario(f'cond_cruce{n}', rol_nombre='Conductor')
        return usuario, crear_movil(crear_socio(f'4{n:07d}-{n}', usuario=usuario), f'CRU{n:03d}')

    return _crear


def cambiar(client, solicitud, estado, **extra):
    return client.post(f'/api/solicitudes/{int(solicitud.pk)}/cambiar_estado/', {'estado': estado, **extra}, format='json')


def aceptar(client, solicitud, movil):
    return cambiar(client, solicitud, 'ASIGNADO', movil=int(movil.pk))


def colarse(monkeypatch, accion):
    """Ejecuta `accion` una vez, entre la lectura de la solicitud y su guardado."""
    original = bloqueo.esta_bloqueado
    pendiente = [accion]

    def con_cruce(movil):
        if pendiente:
            pendiente.pop()()
        return original(movil)

    monkeypatch.setattr(bloqueo, 'esta_bloqueado', con_cruce)


@pytest.mark.django_db
def test_si_otro_la_toma_entremedio_el_viaje_sigue_siendo_del_que_llego_primero(
        autenticar, conductor, solicitud, monkeypatch):
    usuario_lento, movil_lento = conductor()
    _, movil_rapido = conductor()
    colarse(monkeypatch, lambda: Solicitud.objects.filter(pk=solicitud.pk).update(estado='ASIGNADO', movil=movil_rapido))

    r = aceptar(autenticar(usuario_lento), solicitud, movil_lento)

    assert r.status_code == 409
    assert 'Otro móvil tomó esta solicitud' in r.data['detail']
    solicitud.refresh_from_db()
    assert solicitud.movil_id == movil_rapido.pk
    movil_lento.refresh_from_db()
    assert movil_lento.estado_operativo == 'DISPONIBLE'


@pytest.mark.django_db
def test_si_la_cancelan_entremedio_no_revive(autenticar, conductor, solicitud, monkeypatch):
    usuario, movil = conductor()
    colarse(monkeypatch, lambda: Solicitud.objects.filter(pk=solicitud.pk).update(estado='CANCELADO'))

    r = aceptar(autenticar(usuario), solicitud, movil)

    assert r.status_code == 409
    assert 'cancelada' in r.data['detail']
    solicitud.refresh_from_db()
    assert (solicitud.estado, solicitud.movil_id) == ('CANCELADO', None)
    movil.refresh_from_db()
    assert movil.estado_operativo == 'DISPONIBLE'


@pytest.mark.django_db
def test_llegar_tarde_da_un_mensaje_entendible(autenticar, conductor, solicitud):
    usuario_a, movil_a = conductor()
    usuario_b, movil_b = conductor()
    assert aceptar(autenticar(usuario_a), solicitud, movil_a).status_code == 200

    r = aceptar(autenticar(usuario_b), solicitud, movil_b)

    assert r.status_code == 409
    assert r.data['detail'] == 'Otro móvil tomó esta solicitud antes que tú.'


@pytest.mark.django_db
def test_tocar_aceptar_dos_veces_no_le_dice_que_fue_otro(autenticar, conductor, solicitud):
    usuario, movil = conductor()
    client = autenticar(usuario)
    assert aceptar(client, solicitud, movil).status_code == 200

    r = aceptar(client, solicitud, movil)

    assert r.status_code == 409
    assert r.data['detail'] == 'Ya tomaste esta solicitud.'


@pytest.mark.django_db
def test_no_se_pisa_un_cambio_de_estado_hecho_entremedio(autenticar, crear_usuario, conductor, solicitud, monkeypatch):
    """Central completa el viaje mientras otra peticion lo estaba cancelando: gana lo que se guardo primero."""
    from taxiasiste.solicitudes import views

    _, movil = conductor()
    Solicitud.objects.filter(pk=solicitud.pk).update(estado='EN_CURSO', movil=movil)
    original = views.SolicitudViewSet.get_object

    def leer_y_que_cambie(self):
        leida = original(self)
        Solicitud.objects.filter(pk=leida.pk).update(estado='COMPLETADO')
        return leida

    monkeypatch.setattr(views.SolicitudViewSet, 'get_object', leer_y_que_cambie)

    r = cambiar(autenticar(crear_usuario('central_cruce', rol_nombre='Central')), solicitud, 'CANCELADO')

    assert r.status_code == 409
    solicitud.refresh_from_db()
    assert solicitud.estado == 'COMPLETADO'
