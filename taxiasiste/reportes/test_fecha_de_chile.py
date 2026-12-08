"""
A las 22:30 en Chile, en UTC (como guarda la base) ya es el dia siguiente. Las fechas del
negocio (hoy del panel, pago de una cuota, movimiento de caja, bloqueo) son las de Chile.
"""
import datetime
from zoneinfo import ZoneInfo

import pytest
from django.utils import timezone

from taxiasiste.socios.models import Bloqueo, Cuota, TesoreriaMovimiento

CHILE = ZoneInfo('America/Santiago')
HOY = datetime.date(2026, 3, 3)


@pytest.fixture
def de_noche(monkeypatch):
    """Martes 3 de marzo de 2026, 22:30 en Chile (4 de marzo, 01:30 UTC)."""
    ahora = datetime.datetime(2026, 3, 3, 22, 30, tzinfo=CHILE).astimezone(datetime.timezone.utc)
    assert ahora.date() == datetime.date(2026, 3, 4)
    monkeypatch.setattr(timezone, 'now', lambda: ahora)
    return ahora


@pytest.mark.django_db
def test_el_panel_muestra_el_dia_de_chile(api_client, crear_usuario, de_noche):
    api_client.force_authenticate(crear_usuario('admin_noche', rol_nombre='Administrador'))

    r = api_client.get('/api/reportes/dashboard/')

    assert r.status_code == 200
    assert str(r.data['fecha']) == '2026-03-03'


@pytest.mark.django_db
def test_pago_y_movimiento_quedan_con_el_dia_de_chile(api_client, crear_usuario, crear_socio, de_noche):
    socio = crear_socio('16161616-1')
    cuota = Cuota.objects.create(socio=socio, periodo=datetime.date(2026, 3, 2), monto=7000,
                                 estado_pago='PENDIENTE', fecha_vencimiento=datetime.date(2026, 3, 4))
    api_client.force_authenticate(crear_usuario('tesorero_noche', rol_nombre='Tesorero'))

    r = api_client.post('/api/tesoreria/registrar_pago_cuota/', {'id_cuota': cuota.id_cuota})

    assert r.status_code == 200, r.data
    cuota.refresh_from_db()
    assert cuota.fecha_pago == HOY
    assert TesoreriaMovimiento.objects.get(cuota=cuota).fecha == HOY


@pytest.mark.django_db
def test_el_bloqueo_manual_queda_con_el_dia_de_chile(autenticar, crear_usuario, crear_socio, de_noche):
    socio = crear_socio('17171717-1')
    cliente = autenticar(crear_usuario('admin_noche2', rol_nombre='Administrador'))

    r = cliente.post(f'/api/socios/{socio.pk}/bloquear/', {'motivo': 'Prueba'})

    assert r.status_code == 200, r.data
    assert Bloqueo.objects.get(socio=socio, activo=1).fecha_inicio == HOY
