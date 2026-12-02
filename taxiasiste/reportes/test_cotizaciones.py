"""COTIZACIONES: valor estimado de cada carrera que un movil toma por la aplicacion, y su reporte."""
import datetime
import io
from zoneinfo import ZoneInfo

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from taxiasiste.reportes import cotizaciones
from taxiasiste.reportes.models import Cotizacion
from taxiasiste.solicitudes.models import Pasajero, Reserva, Solicitud
from taxiasiste.test_cotizar_tarifa import _fake_get

VALOR = (4200, 600, 4700)   # distancia, duracion, tarifa


@pytest.fixture
def estima(monkeypatch):
    """Estimacion fija para las carreras del dia (sin llamar a Google)."""
    monkeypatch.setattr(cotizaciones, 'estimar_ruta_solicitud', lambda s: VALOR)


@pytest.fixture
def movil(crear_socio, crear_movil):
    return crear_movil(crear_socio('12345678-5'), 'AAAA11')


@pytest.fixture
def otro_movil(crear_socio, crear_movil):
    return crear_movil(crear_socio('23456789-6', nombre='Pedro', apellido='Soto'), 'BBBB22')


def _solicitud(**extra):
    datos = {'origen': 'Av. Mapocho 6990', 'estado': 'PENDIENTE', 'canal_entrada': 'TELEFONO', **extra}
    return Solicitud.objects.create(**datos)


def _tomar(solicitud, movil, estado='ASIGNADO'):
    solicitud.movil, solicitud.estado = movil, estado
    solicitud.save()
    return solicitud


def _terminar(carrera, estado):
    carrera.estado, carrera.fecha_termino = estado, timezone.now()
    carrera.save()


def _reserva(**extra):
    ahora = timezone.now()
    datos = {'origen': 'Huelen 1450', 'fecha_hora_recogida': ahora, 'duracion_estimada_s': 900,
             'distancia_estimada_m': 4000, 'tarifa_estimada': 5500, 'estado': 'PROGRAMADA', **extra}
    return Reserva.objects.create(**datos)


def _comando(*args):
    salida = io.StringIO()
    call_command('reporte_cotizaciones', *args, stdout=salida)
    return salida.getvalue()


# ------------------------------------------------- las consultas del cotizador NO se guardan

@pytest.mark.django_db
def test_una_consulta_del_cotizador_no_se_guarda(autenticar, crear_usuario, monkeypatch):
    monkeypatch.setattr('taxiasiste.views.requests.get', _fake_get([], [('Ruta A', 3000, 600)]))
    api = autenticar(crear_usuario('paletero_c', rol_nombre='Paletero'))
    assert api.get('/api/cotizar_tarifa/', {'destino_texto': 'Av. Pajaritos 3000'}).status_code == 200
    assert not Cotizacion.objects.exists()


# ------------------------------------------------------------------- carreras del dia

@pytest.mark.django_db
def test_una_solicitud_pendiente_no_genera_nada(estima):
    _solicitud()
    assert not Cotizacion.objects.exists()


@pytest.mark.django_db
def test_al_tomar_una_carrera_del_dia_se_guarda_su_valor(estima, movil):
    s = _tomar(_solicitud(), movil)
    c = Cotizacion.objects.get()
    assert (c.tipo, c.estado, c.folio) == ('DEL_DIA', 'ASIGNADA', s.folio)
    assert c.movil_id == movil.pk and c.solicitud_id == s.pk and c.reserva_id is None
    assert (c.distancia_m, c.duracion_s, c.tarifa_estimada) == VALOR
    assert c.destino.startswith('Hospital')


@pytest.mark.django_db
def test_al_completarla_queda_completada_sin_duplicarse(estima, movil):
    s = _tomar(_solicitud(), movil)
    _tomar(s, movil, 'EN_CURSO')
    _terminar(s, 'COMPLETADO')
    c = Cotizacion.objects.get()
    assert c.estado == 'COMPLETADA' and c.fecha_termino is not None


@pytest.mark.django_db
def test_cancelada_o_devuelta_queda_anulada(estima, movil):
    s = _tomar(_solicitud(), movil)
    _terminar(s, 'CANCELADO')
    assert Cotizacion.objects.get().estado == 'ANULADA'


@pytest.mark.django_db
def test_si_pasa_a_otro_movil_se_anula_la_anterior(estima, movil, otro_movil):
    s = _tomar(_solicitud(), movil)
    _tomar(s, otro_movil)
    assert sorted((int(c.movil_id), c.estado) for c in Cotizacion.objects.all()) == sorted(
        [(int(movil.pk), 'ANULADA'), (int(otro_movil.pk), 'ASIGNADA')])


@pytest.mark.django_db
def test_aceptar_desde_la_app_por_la_api_tambien_se_guarda(estima, autenticar, crear_usuario, movil):
    s = _solicitud()
    api = autenticar(crear_usuario('central_c', rol_nombre='Central'))
    resp = api.post(f'/api/solicitudes/{int(s.pk)}/cambiar_estado/', {'estado': 'ASIGNADO', 'movil': int(movil.pk)}, format='json')
    assert resp.status_code == 200
    assert Cotizacion.objects.get().tarifa_estimada == VALOR[2]


@pytest.mark.django_db
def test_la_estimacion_real_usa_la_ruta_hasta_el_hospital(sin_estimaciones_externas, monkeypatch, movil):
    monkeypatch.setattr(cotizaciones, 'estimar_ruta_solicitud', sin_estimaciones_externas)
    llamadas = []
    monkeypatch.setattr('taxiasiste.views.requests.get', _fake_get(llamadas, [('Ruta', 3000, 600)]))
    _tomar(_solicitud(origen_lat='-33.430000', origen_lng='-70.730000'), movil)
    c = Cotizacion.objects.get()
    assert (c.distancia_m, c.duracion_s) == (3000, 600) and c.tarifa_estimada == 500 + 15 * 200
    assert any('directions' in url for url, _ in llamadas)


@pytest.mark.django_db
def test_si_falla_google_se_guarda_igual_y_se_puede_recalcular(monkeypatch, movil):
    def falla(s):
        raise RuntimeError('sin red')
    monkeypatch.setattr(cotizaciones, 'estimar_ruta_solicitud', falla)
    s = _tomar(_solicitud(), movil)
    assert s.estado == 'ASIGNADO' and Cotizacion.objects.get().tarifa_estimada is None
    monkeypatch.setattr(cotizaciones, 'estimar_ruta_solicitud', lambda s: VALOR)
    assert cotizaciones.recalcular_faltantes() == 1
    assert Cotizacion.objects.get().tarifa_estimada == VALOR[2]


# ----------------------------------------------------------------- carreras agendadas

@pytest.mark.django_db
def test_una_reserva_sin_conductor_no_genera_nada():
    _reserva()
    assert not Cotizacion.objects.exists()


@pytest.mark.django_db
def test_al_tomar_una_agendada_se_guarda_su_tarifa(movil):
    r = _reserva()
    r.movil, r.estado = movil, 'ASIGNADA'
    r.save()
    c = Cotizacion.objects.get()
    assert (c.tipo, c.estado, c.tarifa_estimada, c.distancia_m) == ('AGENDADA', 'ASIGNADA', 5500, 4000)
    assert c.reserva_id == r.pk and c.solicitud_id is None


@pytest.mark.django_db
def test_soltar_una_agendada_la_anula_y_otro_la_puede_tomar(movil, otro_movil):
    r = _reserva()
    r.movil, r.estado = movil, 'ASIGNADA'
    r.save()
    r.movil, r.estado = None, 'PROGRAMADA'
    r.save(update_fields=['movil', 'estado'])
    assert Cotizacion.objects.get().estado == 'ANULADA'
    r.movil, r.estado = otro_movil, 'ASIGNADA'
    r.save()
    _terminar(r, 'COMPLETADA')
    assert sorted(c.estado for c in Cotizacion.objects.all()) == ['ANULADA', 'COMPLETADA']
    assert Cotizacion.objects.get(estado='COMPLETADA').movil_id == otro_movil.pk


@pytest.mark.django_db
def test_pasajero_ausente_no_cuenta_como_carrera(movil):
    r = _reserva()
    r.movil, r.estado = movil, 'EN_CAMINO'
    r.save()
    _terminar(r, 'PASAJERO_AUSENTE')
    assert Cotizacion.objects.get().estado == 'ANULADA'


# ------------------------------------------------------------------ reporte y comando

@pytest.mark.django_db
def test_el_resumen_suma_solo_las_completadas_por_conductor(estima, movil, otro_movil):
    _terminar(_tomar(_solicitud(), movil), 'COMPLETADO')
    r = _reserva()
    r.movil, r.estado = movil, 'ASIGNADA'
    r.save()
    _terminar(r, 'COMPLETADA')
    _tomar(_solicitud(), otro_movil)                      # en curso: no suma
    _terminar(_tomar(_solicitud(), otro_movil), 'CANCELADO')  # anulada: no suma
    datos = cotizaciones.resumen()
    assert datos['completadas']['carreras'] == 2 and datos['completadas']['valor'] == VALOR[2] + 5500
    assert datos['en_curso'] == 1 and datos['anuladas'] == 1
    assert {f['tipo'] for f in datos['por_tipo']} == {'AGENDADA', 'DEL_DIA'}
    assert len(datos['por_conductor']) == 1
    fila = datos['por_conductor'][0]
    assert (fila['patente'], fila['agendadas'], fila['del_dia'], fila['valor']) == ('AAAA11', 1, 1, VALOR[2] + 5500)


@pytest.mark.django_db
def test_el_dia_se_cuenta_en_hora_de_chile(estima, movil):
    _terminar(_tomar(_solicitud(), movil), 'COMPLETADO')
    # 01:30 UTC del 2 de diciembre son las 22:30 del 1 de diciembre en Chile (UTC-3 en verano)
    Cotizacion.objects.update(fecha_termino=datetime.datetime(2026, 12, 2, 1, 30, tzinfo=datetime.timezone.utc))
    dia1, dia2 = datetime.date(2026, 12, 1), datetime.date(2026, 12, 2)
    assert cotizaciones.resumen(dia1, dia1)['por_dia'][0]['fecha'] == '2026-12-01'
    assert cotizaciones.resumen(dia2, dia2)['completadas']['carreras'] == 0
    assert '2026-12-01;22:30' in cotizaciones.detalle_csv(dia1, dia1)


@pytest.mark.django_db
def test_el_comando_muestra_el_resumen_y_guarda_el_csv(estima, movil, tmp_path):
    s = _tomar(_solicitud(), movil)
    _terminar(s, 'COMPLETADO')
    archivo = tmp_path / 'carreras.csv'
    texto = _comando('--csv', str(archivo))
    assert 'CARRERAS DE LA APLICACIÓN' in texto and 'AAAA11' in texto and '$4.700' in texto
    lineas = archivo.read_bytes().decode('utf-8-sig').strip().splitlines()
    assert len(lineas) == 2 and lineas[0].startswith('fecha;hora;folio;tipo;estado')
    assert s.folio in lineas[1] and 'DEL_DIA;COMPLETADA;AAAA11' in lineas[1]


@pytest.mark.django_db
def test_el_comando_sin_datos_y_con_fechas_malas():
    assert 'No hay carreras' in _comando('--desde', '2020-01-01', '--hasta', '2020-01-31')
    with pytest.raises(CommandError):
        _comando('--desde', '2026-12-10', '--hasta', '2026-12-01')
    with pytest.raises(CommandError):
        _comando('--desde', 'ayer')


@pytest.mark.django_db
def test_no_hay_acceso_web_al_reporte(autenticar, crear_usuario):
    api = autenticar(crear_usuario('admin_c', rol_nombre='Administrador'))
    assert api.get('/api/reportes/cotizaciones/').status_code == 404
