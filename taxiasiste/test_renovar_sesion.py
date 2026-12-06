"""Renovar la sesion (POST /api/token/refresh/): solo para cuentas que existen y siguen activas."""
import pytest
from django.core.exceptions import ImproperlyConfigured
from rest_framework_simplejwt.settings import api_settings
from rest_framework_simplejwt.tokens import RefreshToken

from taxiasiste.usuarios.models import Usuario

CLAVE = 'Clave123!'


def ingresar(api_client, crear_usuario, username='renueva1', **extra):
    usuario = crear_usuario(username, password=CLAVE, **extra)
    login = api_client.post('/api/login/', {'username': username, 'password': CLAVE})
    assert login.status_code == 200
    return usuario, login.data['refresh']


@pytest.mark.django_db
def test_una_cuenta_activa_renueva_el_acceso(api_client, crear_usuario):
    _, refresh = ingresar(api_client, crear_usuario)

    resp = api_client.post('/api/token/refresh/', {'refresh': refresh})

    assert resp.status_code == 200
    assert resp.data['access']
    assert 'refresh' not in resp.data  # sin rotacion: ver settings.SIMPLE_JWT


@pytest.mark.django_db
@pytest.mark.parametrize('estado', ['INACTIVO', 'BLOQUEADO'])
def test_una_cuenta_dada_de_baja_ya_no_renueva(api_client, crear_usuario, estado):
    usuario, refresh = ingresar(api_client, crear_usuario)
    Usuario.objects.filter(pk=usuario.pk).update(estado=estado)

    resp = api_client.post('/api/token/refresh/', {'refresh': refresh})

    assert resp.status_code == 401
    assert resp.data['detail'].code == 'no_active_account'
    assert 'access' not in resp.data


@pytest.mark.django_db
def test_una_cuenta_que_ya_no_existe_responde_401_y_no_error_500(api_client):
    refresh = RefreshToken()
    refresh['user_id'] = 987654321

    resp = api_client.post('/api/token/refresh/', {'refresh': str(refresh)})

    assert resp.status_code == 401


@pytest.mark.django_db
def test_un_token_que_no_es_un_refresh_no_renueva(api_client, crear_usuario):
    usuario, _ = ingresar(api_client, crear_usuario)
    emitido = RefreshToken()
    emitido['user_id'] = int(usuario.id_usuario)
    acceso = emitido.access_token  # token de acceso, no de renovacion

    assert api_client.post('/api/token/refresh/', {'refresh': str(acceso)}).status_code == 401
    assert api_client.post('/api/token/refresh/', {'refresh': 'basura'}).status_code == 401
    assert api_client.post('/api/token/refresh/', {}).status_code == 400


@pytest.mark.django_db
def test_activar_la_rotacion_falla_a_la_vista(api_client, crear_usuario, monkeypatch):
    _, refresh = ingresar(api_client, crear_usuario)
    monkeypatch.setattr(api_settings, 'ROTATE_REFRESH_TOKENS', True)

    with pytest.raises(ImproperlyConfigured):
        api_client.post('/api/token/refresh/', {'refresh': refresh})
