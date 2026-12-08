import pytest


@pytest.mark.django_db
def test_login_ok_devuelve_tokens(api_client, crear_usuario):
    crear_usuario('conductor1', password='Clave123!', rol_nombre='Conductor')

    resp = api_client.post('/api/login/', {'username': 'conductor1', 'password': 'Clave123!'})

    assert resp.status_code == 200
    assert 'access' in resp.data
    assert 'refresh' in resp.data
    assert resp.data['usuario']['rol'] == 'Conductor'


@pytest.mark.django_db
def test_login_password_incorrecta_devuelve_401(api_client, crear_usuario):
    crear_usuario('conductor2', password='Clave123!')

    resp = api_client.post('/api/login/', {'username': 'conductor2', 'password': 'otra'})

    assert resp.status_code == 401


@pytest.mark.django_db
def test_login_usuario_inexistente_devuelve_401(api_client):
    resp = api_client.post('/api/login/', {'username': 'no_existe', 'password': 'x'})

    assert resp.status_code == 401


@pytest.mark.django_db
@pytest.mark.parametrize('rol', ['Administrador', 'Central', 'Secretario'])
def test_la_app_trata_a_los_roles_web_como_credenciales_incorrectas(api_client, crear_usuario, rol):
    usuario = crear_usuario('personal1', password='Clave123!', rol_nombre=rol, sesion_actual='sesion-web')

    resp = api_client.post('/api/login/', {'username': 'personal1', 'password': 'Clave123!', 'cliente': 'app'})
    mala = api_client.post('/api/login/', {'username': 'personal1', 'password': 'otra', 'cliente': 'app'})

    # Indistinguible de una clave erronea, sin tokens ni datos del usuario.
    assert (resp.status_code, resp.data) == (mala.status_code, mala.data) == (401, {'detail': 'Credenciales incorrectas.'})
    # Y la sesion que tenia abierta en la web sigue intacta.
    usuario.refresh_from_db()
    assert usuario.sesion_actual == 'sesion-web'


@pytest.mark.django_db
@pytest.mark.parametrize('rol', ['Conductor', 'Paletero', 'Tesorero'])
def test_la_app_deja_entrar_a_conductor_paletero_y_tesorero(api_client, crear_usuario, rol):
    crear_usuario('movil1', password='Clave123!', rol_nombre=rol)

    resp = api_client.post('/api/login/', {'username': 'movil1', 'password': 'Clave123!', 'cliente': 'app'})

    assert resp.status_code == 200
    assert resp.data['usuario']['rol'] == rol


@pytest.mark.django_db
def test_el_panel_web_sigue_dejando_entrar_al_personal(api_client, crear_usuario):
    crear_usuario('admin9', password='Clave123!', rol_nombre='Administrador')

    resp = api_client.post('/api/login/', {'username': 'admin9', 'password': 'Clave123!'})

    assert resp.status_code == 200


@pytest.mark.django_db
@pytest.mark.parametrize('estado', ['BLOQUEADO', 'INACTIVO'])
def test_cuenta_no_activa_responde_como_credenciales_incorrectas(api_client, crear_usuario, estado):
    usuario = crear_usuario('conductor3', password='Clave123!', estado=estado, sesion_actual='previa')

    resp = api_client.post('/api/login/', {'username': 'conductor3', 'password': 'Clave123!'})

    # Con la clave correcta no se confirma nada: ni que es valida ni que la cuenta esta bloqueada.
    assert (resp.status_code, resp.data) == (401, {'detail': 'Credenciales incorrectas.'})
    usuario.refresh_from_db()
    assert usuario.sesion_actual == 'previa'


@pytest.mark.django_db
def test_el_paletero_no_entra_al_panel_web(api_client, crear_usuario):
    usuario = crear_usuario('paletero1', password='Clave123!', rol_nombre='Paletero', sesion_actual='sesion-app')

    resp = api_client.post('/api/login/', {'username': 'paletero1', 'password': 'Clave123!', 'cliente': 'web'})

    assert (resp.status_code, resp.data) == (401, {'detail': 'Credenciales incorrectas.'})
    usuario.refresh_from_db()
    assert usuario.sesion_actual == 'sesion-app'


@pytest.mark.django_db
@pytest.mark.parametrize('rol', ['Administrador', 'Central', 'Tesorero', 'Secretario', 'Conductor'])
def test_los_roles_con_panel_entran_a_la_web(api_client, crear_usuario, rol):
    crear_usuario('web1', password='Clave123!', rol_nombre=rol)

    resp = api_client.post('/api/login/', {'username': 'web1', 'password': 'Clave123!', 'cliente': 'web'})

    assert resp.status_code == 200


@pytest.mark.django_db
def test_login_nuevo_invalida_sesion_anterior(api_client, crear_usuario):
    """Sesion unica (ver authentication.py): loguearse de nuevo debe dejar
    inservible cualquier token viejo, incluso si todavia no vencio."""
    usuario = crear_usuario('conductor4', password='Clave123!')

    primer_login = api_client.post('/api/login/', {'username': 'conductor4', 'password': 'Clave123!'})
    token_viejo = primer_login.data['access']

    api_client.post('/api/login/', {'username': 'conductor4', 'password': 'Clave123!'})

    api_client.credentials(HTTP_AUTHORIZATION=f'Bearer {token_viejo}')
    resp = api_client.get('/api/usuarios/me/')

    assert resp.status_code == 401
