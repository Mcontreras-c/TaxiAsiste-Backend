"""Registro de cada cotizacion de tarifa y su reporte de analisis (solo Administrador)."""
import datetime
from zoneinfo import ZoneInfo

import pytest
from django.utils import timezone

from taxiasiste.reportes.models import Cotizacion
from taxiasiste.solicitudes.models import Reserva
from taxiasiste.test_cotizar_tarifa import _fake_get


@pytest.fixture
def admin(crear_usuario):
    return crear_usuario('admin_c', rol_nombre='Administrador')


@pytest.fixture
def paletero(crear_usuario):
    return crear_usuario('paletero_c', rol_nombre='Paletero')


def _cotizar(api, monkeypatch, destino='Av. Pajaritos 3000', **extra):
    monkeypatch.setattr('taxiasiste.views.requests.get',
                        _fake_get([], [('Ruta A', 3000, 600), ('Ruta B', 4000, 500)]))
    return api.get('/api/cotizar_tarifa/', {'destino_texto': destino, **extra})


# ----------------------------------------------------------------- registro

@pytest.mark.django_db
def test_cada_cotizacion_queda_registrada(autenticar, paletero, monkeypatch):
    resp = _cotizar(autenticar(paletero), monkeypatch)
    assert resp.status_code == 200
    c = Cotizacion.objects.get()
    recomendada = resp.data['rutas'][0]
    assert c.usuario_id == paletero.id_usuario and c.movil_id is None
    assert c.origen_tipo == 'HOSPITAL'
    assert c.cantidad_rutas == 2
    assert (c.distancia_m, c.duracion_s) == (recomendada['distancia_m'], recomendada['duracion_s'])
    assert (c.tarifa_minima, c.tarifa_maxima) == (recomendada['tarifa_minima'], recomendada['tarifa_maxima'])


@pytest.mark.django_db
def test_el_origen_por_gps_y_por_texto_se_distinguen(autenticar, paletero, monkeypatch):
    api = autenticar(paletero)
    _cotizar(api, monkeypatch, origen_lat='-33.45', origen_lng='-70.66')
    _cotizar(api, monkeypatch, origen_texto='Av. Mapocho 6990')
    assert sorted(Cotizacion.objects.values_list('origen_tipo', flat=True)) == ['GPS', 'TEXTO']


@pytest.mark.django_db
def test_cotiza_un_conductor_y_queda_ligada_a_su_movil(autenticar, crear_usuario, crear_socio, crear_movil, monkeypatch):
    usuario = crear_usuario('cond_c', rol_nombre='Conductor')
    movil = crear_movil(crear_socio('12345678-5', usuario=usuario), 'ZZZZ99')
    _cotizar(autenticar(usuario), monkeypatch)
    assert Cotizacion.objects.get().movil_id == movil.pk


@pytest.mark.django_db
def test_si_falla_el_registro_igual_se_cotiza(autenticar, paletero, monkeypatch):
    def falla(*a, **k):
        raise RuntimeError('base caida')
    monkeypatch.setattr('taxiasiste.reportes.cotizaciones.Cotizacion.objects.create', falla)
    resp = _cotizar(autenticar(paletero), monkeypatch)
    assert resp.status_code == 200 and len(resp.data['rutas']) == 2


# ------------------------------------------------------------------ reporte

@pytest.mark.django_db
def test_el_reporte_es_solo_del_administrador(autenticar, paletero, crear_usuario):
    assert autenticar(paletero).get('/api/reportes/cotizaciones/').status_code == 403
    assert autenticar(crear_usuario('tes_c', rol_nombre='Tesorero')).get('/api/reportes/cotizaciones/').status_code == 403


@pytest.mark.django_db
def test_resumen_con_totales_por_rol_y_origen(autenticar, admin, paletero, monkeypatch):
    api = autenticar(paletero)
    _cotizar(api, monkeypatch)
    _cotizar(api, monkeypatch, origen_texto='Av. Mapocho 6990')
    datos = autenticar(admin).get('/api/reportes/cotizaciones/').data
    assert datos['total']['cotizaciones'] == 2
    esperado = Cotizacion.objects.first().tarifa_media
    assert datos['total']['tarifa_media_promedio'] == round(esperado)
    assert datos['total']['valor_cotizado_total'] == round(esperado * 2)
    assert [f['rol'] for f in datos['por_rol']] == ['Paletero'] and datos['por_rol'][0]['cotizaciones'] == 2
    assert {f['origen_tipo'] for f in datos['por_origen']} == {'HOSPITAL', 'TEXTO'}
    assert len(datos['por_dia']) == 1 and 'estimaciones' in datos['nota']


@pytest.mark.django_db
def test_resumen_por_conductor_cruza_cotizaciones_y_reservas_completadas(
        autenticar, admin, crear_usuario, crear_socio, crear_movil, monkeypatch):
    usuario = crear_usuario('cond_r', rol_nombre='Conductor')
    movil = crear_movil(crear_socio('13579246-8', usuario=usuario), 'RRRR11')
    _cotizar(autenticar(usuario), monkeypatch)
    ahora = timezone.now()
    Reserva.objects.create(movil=movil, origen='Av. Mapocho 6990', fecha_hora_recogida=ahora, duracion_estimada_s=900,
                           distancia_estimada_m=4000, tarifa_estimada=5500, estado='COMPLETADA', fecha_termino=ahora)
    Reserva.objects.create(movil=movil, origen='Av. Mapocho 6990', fecha_hora_recogida=ahora, duracion_estimada_s=900,
                           distancia_estimada_m=4000, tarifa_estimada=9000, estado='CANCELADA', fecha_termino=ahora)
    fila = autenticar(admin).get('/api/reportes/cotizaciones/').data['por_conductor'][0]
    assert fila['patente'] == 'RRRR11' and fila['cotizaciones'] == 1
    assert fila['reservas_completadas'] == 1 and fila['reservas_valor_estimado'] == 5500   # la cancelada no cuenta


@pytest.mark.django_db
def test_el_periodo_filtra_por_fechas(autenticar, admin, paletero, monkeypatch):
    _cotizar(autenticar(paletero), monkeypatch)
    api = autenticar(admin)
    ayer = (datetime.datetime.now(ZoneInfo('America/Santiago')).date() - datetime.timedelta(days=1)).isoformat()
    assert api.get('/api/reportes/cotizaciones/', {'desde': ayer, 'hasta': ayer}).data['total']['cotizaciones'] == 0
    assert api.get('/api/reportes/cotizaciones/', {'desde': ayer}).data['total']['cotizaciones'] == 1


@pytest.mark.django_db
def test_fechas_invalidas_se_rechazan(autenticar, admin):
    api = autenticar(admin)
    assert api.get('/api/reportes/cotizaciones/', {'desde': 'ayer'}).status_code == 400
    assert api.get('/api/reportes/cotizaciones/', {'desde': '2026-12-10', 'hasta': '2026-12-01'}).status_code == 400


@pytest.mark.django_db
def test_exportar_a_csv_trae_una_fila_por_cotizacion(autenticar, admin, paletero, monkeypatch):
    _cotizar(autenticar(paletero), monkeypatch)
    resp = autenticar(admin).get('/api/reportes/cotizaciones/', {'formato': 'csv'})
    assert resp.status_code == 200 and resp['Content-Type'].startswith('text/csv')
    lineas = resp.content.decode('utf-8-sig').strip().splitlines()
    assert len(lineas) == 2 and lineas[0].startswith('fecha_hora;usuario;rol;patente')
    assert 'paletero_c;Paletero' in lineas[1] and 'HOSPITAL' in lineas[1]


@pytest.mark.django_db
def test_el_dia_se_cuenta_en_hora_de_chile_no_en_utc(autenticar, admin, paletero, monkeypatch):
    _cotizar(autenticar(paletero), monkeypatch)
    # 01:30 UTC del 2 de diciembre son las 22:30 del 1 de diciembre en Chile (UTC-3 en verano)
    Cotizacion.objects.update(fecha_hora=datetime.datetime(2026, 12, 2, 1, 30, tzinfo=datetime.timezone.utc))
    api = autenticar(admin)
    datos = api.get('/api/reportes/cotizaciones/', {'desde': '2026-12-01', 'hasta': '2026-12-01'}).data
    assert datos['total']['cotizaciones'] == 1 and datos['por_dia'][0]['fecha'] == '2026-12-01'
    assert api.get('/api/reportes/cotizaciones/', {'desde': '2026-12-02', 'hasta': '2026-12-02'}).data['total']['cotizaciones'] == 0
    fila = api.get('/api/reportes/cotizaciones/', {'formato': 'csv', 'desde': '2026-12-01', 'hasta': '2026-12-01'}).content.decode('utf-8-sig')
    assert '2026-12-01 22:30' in fila
