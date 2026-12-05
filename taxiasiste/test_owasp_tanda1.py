"""
Tanda 1 del plan OWASP:
- A07: cerrar sesion y cambiar la clave dejan sin efecto los tokens ya emitidos.
- A01: cada rol recibe solo los datos del pasajero que necesita.
- A09: ingresos fallidos, pagos y cierres quedan en el historial, con una IP que no se falsea.
"""
import datetime

import pytest
from django.test import RequestFactory
from rest_framework.test import APIClient

from taxiasiste.reportes.auditoria import ip_de
from taxiasiste.reportes.models import HistorialEvento
from taxiasiste.socios.models import Cuota
from taxiasiste.solicitudes.models import Pasajero, Solicitud

CLAVE = 'Clave1234'
# Los tipos que admite la restriccion chk_hist_entidad de la base real (la de pruebas no la tiene).
TIPOS_ADMITIDOS = {'SOLICITUD', 'BLOQUEO', 'CUOTA', 'MOVIL', 'SOCIO', 'USUARIO', 'PASAJERO', 'FILA_BASE'}
DATOS_PASAJERO = ('pasajero', 'pasajero_nombre', 'pasajero_telefono', 'origen', 'destino', 'observaciones')


def ingresar(username, password=CLAVE, **extra):
    """Ingreso real por la API; devuelve un cliente propio con ese token y la respuesta."""
    cliente = APIClient()
    resp = cliente.post('/api/login/', {'username': username, 'password': password, **extra})
    if resp.status_code == 200:
        cliente.credentials(HTTP_AUTHORIZATION=f'Bearer {resp.data["access"]}')
    return cliente, resp


def sigue_dentro(cliente):
    return cliente.get('/api/usuarios/me/').status_code == 200


@pytest.fixture
def cuenta(crear_usuario):
    return crear_usuario('cuenta1', password=CLAVE, rol_nombre='Central', email='cuenta1@gmail.com')


@pytest.fixture
def admin(crear_usuario):
    return crear_usuario('admin_t1', rol_nombre='Administrador')


# ── A07: sesiones ──────────────────────────────────────────────────────────

@pytest.mark.django_db
def test_cerrar_sesion_anula_el_access_y_el_refresh(cuenta):
    cliente, resp = ingresar('cuenta1')
    assert sigue_dentro(cliente)

    assert cliente.post('/api/logout/', {'refresh': resp.data['refresh']}).status_code == 205

    assert not sigue_dentro(cliente)
    assert APIClient().post('/api/token/refresh/', {'refresh': resp.data['refresh']}).status_code == 401


@pytest.mark.django_db
def test_cerrar_una_sesion_antigua_no_corta_la_nueva(cuenta):
    _, primera = ingresar('cuenta1')
    nuevo, _ = ingresar('cuenta1')

    APIClient().post('/api/logout/', {'refresh': primera.data['refresh']})

    assert sigue_dentro(nuevo)


@pytest.mark.django_db
def test_se_puede_cerrar_sesion_con_el_access_vencido(cuenta):
    cliente, resp = ingresar('cuenta1')
    otro = APIClient()
    otro.credentials(HTTP_AUTHORIZATION='Bearer vencido-o-roto')

    assert otro.post('/api/logout/', {'refresh': resp.data['refresh']}).status_code == 205
    assert not sigue_dentro(cliente)


@pytest.mark.django_db
def test_cambiar_la_clave_cierra_la_sesion(cuenta):
    cliente, resp = ingresar('cuenta1')

    cambio = cliente.post('/api/usuarios/cambiar_password/',
                          {'password_actual': CLAVE, 'password_nueva': 'OtraClave99'})

    assert cambio.status_code == 200
    assert not sigue_dentro(cliente)
    # Un refresh guardado tampoco devuelve el acceso: lo que entregue lleva la sesion anterior.
    renovado = APIClient().post('/api/token/refresh/', {'refresh': resp.data['refresh']})
    if renovado.status_code == 200:
        cliente.credentials(HTTP_AUTHORIZATION=f'Bearer {renovado.data["access"]}')
        assert not sigue_dentro(cliente)
    assert ingresar('cuenta1', 'OtraClave99')[1].status_code == 200


@pytest.mark.django_db
def test_una_clave_actual_equivocada_no_cierra_nada(cuenta):
    cliente, _ = ingresar('cuenta1')
    cliente.post('/api/usuarios/cambiar_password/', {'password_actual': 'no-es', 'password_nueva': 'OtraClave99'})
    assert sigue_dentro(cliente)


@pytest.mark.django_db
def test_resetear_la_clave_de_otro_le_cierra_la_sesion(autenticar, admin, cuenta):
    cliente, _ = ingresar('cuenta1')

    resp = autenticar(admin).post(f'/api/usuarios/{cuenta.pk}/resetear_password/', {'password_nueva': 'OtraClave99'})

    assert resp.status_code == 200
    assert not sigue_dentro(cliente)


@pytest.mark.django_db
@pytest.mark.parametrize('correo_sale', [True, False])
def test_reenviar_credenciales_cierra_la_sesion_solo_si_el_correo_salio(
        autenticar, admin, cuenta, monkeypatch, correo_sale):
    monkeypatch.setattr('taxiasiste.usuarios.views.enviar_credenciales_reenviadas', lambda *a: correo_sale)
    cliente, _ = ingresar('cuenta1')

    autenticar(admin).post(f'/api/usuarios/{cuenta.pk}/reenviar_credenciales/')

    assert sigue_dentro(cliente) is (not correo_sale)


@pytest.mark.django_db
def test_reactivar_una_cuenta_no_revive_los_tokens_antiguos(autenticar, admin, cuenta):
    cliente, _ = ingresar('cuenta1')
    oficina = autenticar(admin)
    assert oficina.post(f'/api/usuarios/{cuenta.pk}/dar_de_baja/').status_code == 200
    assert oficina.post(f'/api/usuarios/{cuenta.pk}/reactivar/').status_code == 200

    assert not sigue_dentro(cliente)


# ── A01: datos del pasajero ────────────────────────────────────────────────

@pytest.fixture
def viaje(crear_usuario, crear_socio, crear_movil):
    conductor = crear_usuario('cond_t1', rol_nombre='Conductor')
    movil = crear_movil(crear_socio('13131313-1', usuario=conductor), 'TAN001')
    pasajero = Pasajero.objects.create(rut='111111111', nombre='Rosa', apellido='Diaz', telefono='+56900000000',
                                       fecha_registro=datetime.date.today())
    solicitud = Solicitud.objects.create(pasajero=pasajero, origen='Calle Uno 123', observaciones='Silla de ruedas')
    return conductor, movil, solicitud


@pytest.mark.django_db
def test_el_paletero_cuenta_las_pendientes_sin_ver_al_pasajero(autenticar, crear_usuario, viaje):
    cliente = autenticar(crear_usuario('palet_t1', rol_nombre='Paletero'))

    resp = cliente.get('/api/solicitudes/pendientes/')

    assert resp.status_code == 200 and len(resp.data) == 1
    assert all(resp.data[0].get(campo) is None for campo in DATOS_PASAJERO)
    assert cliente.get('/api/solicitudes/pendientes_con_distancia/?lat=-33.4&lng=-70.7').status_code == 403
    assert cliente.get('/api/solicitudes/').status_code == 403


@pytest.mark.django_db
def test_antes_de_tomar_el_viaje_el_conductor_no_ve_rut_ni_telefono(autenticar, viaje):
    conductor, _, _ = viaje
    cliente = autenticar(conductor)

    for ruta in ('pendientes/', 'pendientes_con_distancia/?lat=-33.4&lng=-70.7'):
        item = cliente.get(f'/api/solicitudes/{ruta}').data[0]
        assert item['pasajero_nombre'] == 'Rosa Diaz', ruta
        assert item['pasajero_telefono'] is None, ruta
        assert item['origen'] == 'Calle Uno 123', ruta


@pytest.mark.django_db
def test_al_tomar_el_viaje_recibe_el_telefono_pero_nunca_el_rut(autenticar, viaje):
    conductor, movil, solicitud = viaje
    cliente = autenticar(conductor)

    tomada = cliente.post(f'/api/solicitudes/{int(solicitud.pk)}/cambiar_estado/',
                          {'estado': 'ASIGNADO', 'movil': int(movil.pk)})

    assert tomada.status_code == 200
    assert tomada.data['pasajero_nombre'] == 'Rosa Diaz'
    en_su_perfil = cliente.get('/api/usuarios/perfil_conductor/').data['solicitudes_hoy'][0]
    assert en_su_perfil['pasajero_nombre'] == 'Rosa Diaz'
    assert en_su_perfil['pasajero_telefono'] == '+56900000000'
    avanzada = cliente.post(f'/api/solicitudes/{int(solicitud.pk)}/cambiar_estado/', {'estado': 'EN_CURSO'})
    assert avanzada.data['pasajero_nombre'] == 'Rosa Diaz'


@pytest.mark.django_db
def test_la_central_sigue_viendo_la_ficha_completa(autenticar, crear_usuario, viaje):
    cliente = autenticar(crear_usuario('central_t1', rol_nombre='Central'))

    item = cliente.get('/api/solicitudes/pendientes/').data[0]

    assert item['pasajero_nombre'] == 'Rosa Diaz (11111111-1)'
    assert item['pasajero_telefono'] == '+56900000000'
    assert cliente.get('/api/solicitudes/resumen_central/').data['pendientes'][0]['pasajero_telefono']


# ── A09: historial ─────────────────────────────────────────────────────────

def eventos(nombre):
    return HistorialEvento.objects.filter(evento=nombre)


@pytest.mark.django_db
def test_un_ingreso_fallido_queda_registrado_sin_la_clave(cuenta):
    ingresar('cuenta1', 'MalaClave123', cliente='web')

    ev = eventos('INGRESO_FALLIDO').get()
    assert ev.entidad_tipo == 'USUARIO' and ev.entidad_id == cuenta.pk and ev.usuario_id is None
    assert 'cuenta1' in ev.detalle and 'panel web' in ev.detalle
    assert 'MalaClave123' not in ev.detalle


@pytest.mark.django_db
def test_un_cliente_que_no_es_texto_no_rompe_el_registro(cuenta):
    resp = APIClient().post('/api/login/', {'username': 'cuenta1', 'password': 'mala', 'cliente': ['x']},
                            format='json')

    assert resp.status_code == 401
    assert 'origen no indicado' in eventos('INGRESO_FALLIDO').get().detalle


@pytest.mark.django_db
def test_de_un_usuario_inexistente_no_se_guarda_lo_escrito(db):
    ingresar('MiClaveEscritaAqui1', 'x')

    ev = eventos('INGRESO_FALLIDO').get()
    assert ev.entidad_id == 0
    assert 'MiClaveEscritaAqui1' not in ev.detalle and 'no existe' in ev.detalle


@pytest.mark.django_db
def test_la_pausa_por_intentos_se_anota_una_vez(cuenta, settings):
    settings.LOGIN_MAX_INTENTOS = 3

    respuestas = [ingresar('cuenta1', 'mala')[1].status_code for _ in range(5)]

    assert respuestas == [401, 401, 401, 429, 429]
    assert eventos('INGRESO_FALLIDO').count() == 3
    assert eventos('INGRESO_PAUSADO').count() == 1


@pytest.mark.django_db
def test_un_ingreso_rechazado_con_la_clave_correcta_queda_registrado(crear_usuario):
    crear_usuario('palet_web', password=CLAVE, rol_nombre='Paletero')

    assert ingresar('palet_web', cliente='web')[1].status_code == 401
    assert 'su rol no usa esta aplicación' in eventos('INGRESO_RECHAZADO').get().detalle


@pytest.mark.django_db
def test_el_historial_muestra_sin_autor_los_intentos_anonimos(autenticar, admin, cuenta):
    ingresar('cuenta1', 'mala')

    resp = autenticar(admin).get('/api/historial/')

    assert resp.data[0]['usuario_nombre'] is None


@pytest.fixture
def socio_con_movil(crear_usuario, crear_socio, crear_movil):
    usuario = crear_usuario('cond_pago', rol_nombre='Conductor')
    socio = crear_socio('14141414-1', usuario=usuario)
    crear_movil(socio, 'PAG001')
    return usuario, socio


@pytest.fixture
def tesorero(crear_usuario):
    return crear_usuario('tesorero_t1', rol_nombre='Tesorero')


def cuota_atrasada(socio, periodo=datetime.date(2026, 1, 5), estado='VENCIDO'):
    return Cuota.objects.create(socio=socio, periodo=periodo, monto=5000, estado_pago=estado,
                                fecha_vencimiento=periodo + datetime.timedelta(days=6))


@pytest.mark.django_db
def test_las_tres_formas_de_pagar_quedan_registradas(autenticar, admin, tesorero, socio_con_movil):
    usuario, socio = socio_con_movil
    primera = cuota_atrasada(socio)
    segunda = cuota_atrasada(socio, datetime.date(2026, 1, 12))
    caja = autenticar(tesorero)

    assert caja.post('/api/tesoreria/registrar_pago_cuota/', {'id_cuota': int(primera.pk)}).status_code == 200
    assert caja.post('/api/tesoreria/pagar_atrasos/', {'id_socio': int(socio.pk)}).status_code == 200
    assert caja.post('/api/tesoreria/pagar_movil/', {
        'id_socio': int(socio.pk), 'monto': 5000, 'periodo': '2026-01-19'}).status_code == 200

    pagos = eventos('PAGO')
    assert pagos.count() == 3
    assert {p.entidad_tipo for p in pagos} == {'CUOTA'}
    assert {p.usuario_id for p in pagos} == {tesorero.pk}
    assert pagos.get(entidad_id=segunda.pk).estado_anterior == 'VENCIDO'
    ficha = autenticar(admin).get(f'/api/usuarios/{usuario.pk}/historial/')
    assert [e['evento'] for e in ficha.data].count('PAGO') == 3


@pytest.mark.django_db
def test_los_movimientos_de_caja_quedan_registrados(autenticar, admin, tesorero):
    creado = autenticar(tesorero).post('/api/tesoreria/', {
        'tipo': 'EGRESO', 'categoria': 'OTRO', 'descripcion': 'Compra de toner', 'monto': 3000, 'fecha': '2026-01-05'})
    assert creado.status_code == 201
    ruta = f'/api/tesoreria/{int(float(creado.data["id_movimiento"]))}/'
    oficina = autenticar(admin)
    assert oficina.patch(ruta, {'monto': 4000}).status_code == 200
    assert oficina.delete(ruta).status_code == 204

    assert eventos('MOVIMIENTO_CREADO').get().usuario_id == tesorero.pk
    assert '$3000' in eventos('MOVIMIENTO_EDITADO').get().detalle
    assert '$4000' in eventos('MOVIMIENTO_EDITADO').get().detalle
    assert 'Compra de toner' in eventos('MOVIMIENTO_ELIMINADO').get().detalle


@pytest.mark.django_db
def test_los_cierres_quedan_registrados(autenticar, tesorero, socio_con_movil):
    _, socio = socio_con_movil
    cuota_atrasada(socio, estado='PENDIENTE')
    caja = autenticar(tesorero)

    assert caja.post('/api/reportes/cerrar_periodo/').status_code == 200
    assert caja.post('/api/reportes/cerrar_semana/', {'periodo': '2026-01-12', 'tarifa': 5000}).status_code == 200

    assert '1 cuota(s) vencida(s)' in eventos('CIERRE_PERIODO').get().detalle
    semana = eventos('CIERRE_SEMANA').get()
    assert semana.usuario_id == tesorero.pk and '2026-01-12' in semana.detalle
    assert set(HistorialEvento.objects.values_list('entidad_tipo', flat=True)) <= TIPOS_ADMITIDOS


@pytest.mark.parametrize('proxies, cabecera, esperada', [
    (0, '1.2.3.4', '10.9.9.9'),                       # sin proxy, la cabecera no se cree
    (1, 'inventada, 200.1.2.3', '200.1.2.3'),         # con nginx vale lo que el agrego, al final
    (1, '', '10.9.9.9'),
    (2, '200.1.2.3', '200.1.2.3'),
])
def test_la_ip_del_historial_no_se_puede_inventar(settings, proxies, cabecera, esperada):
    settings.REST_FRAMEWORK = {**settings.REST_FRAMEWORK, 'NUM_PROXIES': proxies}
    request = RequestFactory().get('/', HTTP_X_FORWARDED_FOR=cabecera, REMOTE_ADDR='10.9.9.9')

    assert ip_de(request) == esperada
