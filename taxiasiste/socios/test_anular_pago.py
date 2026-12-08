import datetime

import pytest
from django.utils import timezone

from taxiasiste.reportes.models import HistorialEvento
from taxiasiste.socios.models import Bloqueo, Cuota, TesoreriaMovimiento

URL = '/api/tesoreria/anular_pago/'


def lunes(semanas_atras=0):
    hoy = timezone.now().date()
    return hoy - datetime.timedelta(days=hoy.weekday(), weeks=semanas_atras)


@pytest.fixture
def socio(crear_usuario, crear_socio, crear_movil):
    socio = crear_socio('14141414-1', usuario=crear_usuario('cond_anula', rol_nombre='Conductor'))
    crear_movil(socio, 'ANU001')
    return socio


@pytest.fixture
def caja(autenticar, crear_usuario):
    return autenticar(crear_usuario('tesorero_anula', rol_nombre='Tesorero'))


def pagar(caja, socio, periodo):
    r = caja.post('/api/tesoreria/pagar_movil/', {
        'id_socio': int(socio.pk), 'monto': 7000, 'periodo': periodo.isoformat()})
    assert r.status_code == 200, r.data
    return Cuota.objects.get(socio=socio, periodo=periodo)


def en_caja(cuota):
    return sum(m.monto if m.tipo == 'INGRESO' else -m.monto
               for m in TesoreriaMovimiento.objects.filter(cuota=cuota))


@pytest.mark.django_db
def test_anular_deja_la_cuota_pendiente_sin_borrar_la_caja(caja, socio):
    cuota = pagar(caja, socio, lunes())

    r = caja.post(URL, {'id_cuota': int(cuota.pk)})

    assert (r.status_code, r.data['estado_pago']) == (200, 'PENDIENTE')
    cuota.refresh_from_db()
    assert (cuota.estado_pago, cuota.fecha_pago) == ('PENDIENTE', None)
    assert sorted(m.tipo for m in TesoreriaMovimiento.objects.filter(cuota=cuota)) == ['EGRESO', 'INGRESO']
    assert en_caja(cuota) == 0
    assert not Bloqueo.objects.filter(socio=socio, activo=1).exists()
    assert HistorialEvento.objects.filter(evento='PAGO_ANULADO', entidad_id=cuota.pk).count() == 1


@pytest.mark.django_db
def test_anular_una_semana_vencida_vuelve_a_bloquear(caja, socio):
    cuota = pagar(caja, socio, lunes(semanas_atras=3))

    r = caja.post(URL, {'id_cuota': int(cuota.pk)})

    assert (r.data['estado_pago'], r.data['estado_socio']) == ('VENCIDO', 'BLOQUEADO')
    assert Bloqueo.objects.filter(socio=socio, activo=1, tipo_bloqueo='CUOTA_VENCIDA').count() == 1


@pytest.mark.django_db
def test_no_se_anula_dos_veces_y_pagar_de_nuevo_cuadra_la_caja(caja, socio):
    cuota = pagar(caja, socio, lunes())
    assert caja.post(URL, {'id_cuota': int(cuota.pk)}).status_code == 200

    repetido = caja.post(URL, {'id_cuota': int(cuota.pk)})

    assert repetido.status_code == 400
    assert TesoreriaMovimiento.objects.filter(cuota=cuota).count() == 2
    pagar(caja, socio, lunes())
    assert en_caja(cuota) == 7000
    assert caja.post(URL, {'id_cuota': int(cuota.pk)}).status_code == 200
    assert en_caja(cuota) == 0


@pytest.mark.django_db
@pytest.mark.parametrize('rol', ['Conductor', 'Paletero', 'Secretario', 'Central'])
def test_solo_quien_maneja_dinero_puede_anular(autenticar, crear_usuario, caja, socio, rol):
    cuota = pagar(caja, socio, lunes())

    r = autenticar(crear_usuario('otro_rol', rol_nombre=rol)).post(URL, {'id_cuota': int(cuota.pk)})

    assert r.status_code == 403
    cuota.refresh_from_db()
    assert cuota.estado_pago == 'PAGADO'


@pytest.mark.django_db
def test_cuota_inexistente(caja):
    assert caja.post(URL, {'id_cuota': 999999}).status_code == 404


@pytest.mark.django_db
def test_recorrido_del_tesorero_desde_la_app(api_client, crear_usuario, socio):
    """Las mismas llamadas de la pantalla Cobranza, con login real de app y sin confirmar clave."""
    crear_usuario('tesorero_app', rol_nombre='Tesorero')
    login = api_client.post('/api/login/', {'username': 'tesorero_app', 'password': 'Test2026!', 'cliente': 'app'})
    assert login.status_code == 200, login.data
    api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")
    atrasada = pagar(api_client, socio, lunes(semanas_atras=2))
    assert api_client.post(URL, {'id_cuota': int(atrasada.pk)}).status_code == 200

    def fila():
        r = api_client.get('/api/reportes/resumen_tesorero/', {'periodo': lunes().isoformat()})
        assert r.status_code == 200, r.data
        return next(f for f in r.data['detalle'] if f['id_socio'] == socio.pk)

    assert (fila()['estado_pago'], fila()['estado_socio'], fila()['cuotas_vencidas']) == ('SIN_CUOTA', 'BLOQUEADO', 1)

    cuotas = api_client.get(f'/api/socios/{int(socio.pk)}/cuotas/')
    assert cuotas.status_code == 200
    assert {'estado_pago', 'fecha_vencimiento', 'monto'} <= set(cuotas.data[0])

    assert api_client.post('/api/tesoreria/pagar_atrasos/', {'id_socio': int(socio.pk)}).status_code == 200
    pagar(api_client, socio, lunes())

    final = fila()
    assert (final['estado_pago'], final['estado_socio'], final['cuotas_vencidas']) == ('PAGADO', 'ACTIVO', 0)
    assert {'id_movil', 'patente', 'socio', 'id_cuota', 'monto', 'fecha_pago'} <= set(final)
