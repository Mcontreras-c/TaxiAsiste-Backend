"""Aviso por correo cuando una cuenta o un socio queda bloqueado."""
import datetime
import threading

import pytest

from taxiasiste.socios.models import Socio
from taxiasiste.usuarios import avisos_bloqueo

ASUNTO = 'Tu cuenta de TaxiAsiste fue bloqueada'

_encolar_real = avisos_bloqueo._encolar


@pytest.fixture(autouse=True)
def envio_inmediato(monkeypatch):
    """Sin segundo plano, para poder mirar el buzon apenas termina la accion."""
    monkeypatch.setattr(avisos_bloqueo, '_encolar', avisos_bloqueo._avisar)


@pytest.fixture
def conductor(crear_usuario):
    usuario = crear_usuario('chofer_aviso', rol_nombre='Conductor', email='chofer@example.com')
    socio = Socio.objects.create(usuario=usuario, rut='12121212-1', nombre='Juan', apellido='Soto',
                                 fecha_ingreso=datetime.date.today())
    return usuario, socio


@pytest.fixture
def admin(crear_usuario):
    return crear_usuario('admin_aviso', rol_nombre='Administrador', email='admin@example.com')


def test_bloquear_la_cuenta_avisa_una_sola_vez(conductor, mailoutbox, django_capture_on_commit_callbacks):
    usuario, _ = conductor
    with django_capture_on_commit_callbacks(execute=True):
        usuario.estado = 'BLOQUEADO'
        usuario.save(update_fields=['estado'])
    with django_capture_on_commit_callbacks(execute=True):
        usuario.save(update_fields=['estado'])  # ya estaba bloqueado: no repite

    assert [(m.subject, m.to) for m in mailoutbox] == [(ASUNTO, ['chofer@example.com'])]
    assert 'bloqueada' in mailoutbox[0].body


def test_bloquear_al_socio_desde_la_api_avisa_y_desbloquear_no(
        autenticar, admin, conductor, mailoutbox, django_capture_on_commit_callbacks):
    _, socio = conductor
    api = autenticar(admin)

    with django_capture_on_commit_callbacks(execute=True):
        resp = api.post(f'/api/socios/{int(socio.pk)}/bloquear/', {'motivo': 'Prueba'}, format='json')
    assert resp.status_code == 200
    assert [(m.subject, m.to) for m in mailoutbox] == [(ASUNTO, ['chofer@example.com'])]
    assert 'Juan Soto' in mailoutbox[0].body
    assert 'Prueba' not in mailoutbox[0].body  # el motivo no viaja en el correo

    with django_capture_on_commit_callbacks(execute=True):
        assert api.post(f'/api/socios/{int(socio.pk)}/desbloquear/').status_code == 200
    assert len(mailoutbox) == 1


def test_otros_cambios_no_avisan(conductor, mailoutbox, django_capture_on_commit_callbacks):
    usuario, socio = conductor
    with django_capture_on_commit_callbacks(execute=True):
        usuario.estado = 'INACTIVO'
        usuario.save(update_fields=['estado'])
        socio.telefono = '900000000'
        socio.save(update_fields=['telefono'])

    assert mailoutbox == []


def test_si_el_correo_falla_o_no_hay_correo_el_bloqueo_igual_se_hace(
        conductor, crear_usuario, monkeypatch, django_capture_on_commit_callbacks):
    from taxiasiste.usuarios import emails

    def fallar(**kwargs):
        raise OSError('sin conexion')

    monkeypatch.setattr(emails, 'send_mail', fallar)
    usuario, _ = conductor
    sin_correo = crear_usuario('sin_correo_aviso', rol_nombre='Central')

    with django_capture_on_commit_callbacks(execute=True):
        for u in (usuario, sin_correo):
            u.estado = 'BLOQUEADO'
            u.save(update_fields=['estado'])

    for u in (usuario, sin_correo):
        u.refresh_from_db()
        assert u.estado == 'BLOQUEADO'


def test_el_bloqueo_no_espera_al_servidor_de_correo(
        conductor, monkeypatch, settings, django_capture_on_commit_callbacks):
    from taxiasiste.usuarios import emails

    liberar, enviado = threading.Event(), threading.Event()

    def correo_lento(**kwargs):
        liberar.wait(10)
        enviado.set()

    monkeypatch.setattr(emails, 'send_mail', correo_lento)
    monkeypatch.setattr(avisos_bloqueo, '_encolar', _encolar_real)
    settings.TAREAS_EN_LINEA = False
    usuario, _ = conductor

    with django_capture_on_commit_callbacks(execute=True):
        usuario.estado = 'BLOQUEADO'
        usuario.save(update_fields=['estado'])

    assert not enviado.is_set()  # la accion termino con el correo todavia pendiente
    liberar.set()
    assert enviado.wait(10)
