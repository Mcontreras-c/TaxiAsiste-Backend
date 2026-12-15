"""Agenda del conductor: horarios, reparto parejo y choques entre reservas y carreras del dia."""
from datetime import datetime, timedelta, timezone as tz_utc

import pytest
from django.utils import timezone

from taxiasiste.reportes import cotizaciones
from taxiasiste.reportes.models import Cotizacion
from taxiasiste.solicitudes import reservas_logic
from taxiasiste.solicitudes.models import Reserva, Solicitud

from .test_reservas import _google_ok

DURACION = 1200  # 20 min de la recogida al hospital


def _chile(dia, hora, minuto=0):
    """Fecha con zona de Chile (diciembre de 2026)."""
    return datetime(2026, 12, dia, hora, minuto, tzinfo=reservas_logic.ZONA_CHILE)


@pytest.fixture
def horarios(settings):
    """Los horarios reales (las demas pruebas los tienen desactivados)."""
    settings.ATENCION_DESDE, settings.ATENCION_HASTA = '06:30', '17:00'
    settings.RESERVA_RECOGIDA_DESDE, settings.RESERVA_RECOGIDA_HASTA = '06:00', '18:00'


@pytest.fixture
def reloj(monkeypatch):
    """Fija "ahora" para las pruebas que dependen de la hora."""
    def _fijar(dt):
        utc = dt.astimezone(tz_utc.utc)
        monkeypatch.setattr(timezone, 'now', lambda: utc)
        return utc
    return _fijar


@pytest.fixture
def conductor(crear_usuario, crear_socio, crear_movil):
    def _crear(nombre, patente, rut):
        usuario = crear_usuario(nombre, rol_nombre='Conductor')
        movil = crear_movil(crear_socio(rut, nombre=nombre.capitalize(), usuario=usuario), patente,
                            estado_operativo='DISPONIBLE')
        return usuario, movil
    return _crear


def _reserva(en_minutos, movil=None, estado=None, **extra):
    return Reserva.objects.create(
        origen='Calle Test 1', fecha_hora_recogida=timezone.now() + timedelta(minutes=en_minutos),
        duracion_estimada_s=DURACION, distancia_estimada_m=6000, tarifa_estimada=2000,
        movil=movil, estado=estado or ('ASIGNADA' if movil else 'PROGRAMADA'), **extra,
    )


def _solicitud(**extra):
    return Solicitud.objects.create(**{'origen': 'Calle Test 2', 'estado': 'PENDIENTE', 'canal_entrada': 'TELEFONO', **extra})


def _aceptar(api, solicitud, movil):
    return api.post(f'/api/solicitudes/{int(solicitud.pk)}/cambiar_estado/',
                    {'estado': 'ASIGNADO', 'movil': int(movil.pk)}, format='json')


# ------------------------------------------------------------------- reglas puras

@pytest.mark.parametrize('hora,minuto,abierto', [(6, 29, False), (6, 30, True), (12, 0, True), (17, 0, True), (17, 1, False)])
def test_horario_de_atencion(horarios, hora, minuto, abierto):
    assert (reservas_logic.error_atencion(_chile(2, hora, minuto)) is None) is abierto


@pytest.mark.parametrize('dia,hora,minuto,valida', [
    (3, 6, 0, True), (3, 5, 55, False), (3, 18, 0, True), (3, 18, 5, False),
    (2, 17, 45, True), (4, 10, 0, False),
])
def test_horario_y_dias_de_recogida(horarios, dia, hora, minuto, valida):
    assert (reservas_logic.error_recogida(_chile(dia, hora, minuto), _chile(2, 9)) is None) is valida


def test_manana_a_media_manana_se_puede_aunque_falten_mas_de_24_horas(horarios):
    assert reservas_logic.error_recogida(_chile(3, 11), _chile(2, 9)) is None


def test_por_defecto_se_agenda_a_cualquier_hora():
    for recogida in (_chile(2, 23, 30), _chile(3, 0, 0), _chile(3, 4, 15)):
        assert reservas_logic.error_recogida(recogida, _chile(2, 20)) is None


def test_sin_horarios_configurados_no_se_restringe():
    assert reservas_logic.error_atencion(_chile(2, 3)) is None


def test_tope_del_dia_y_su_liberacion():
    ahora = _chile(2, 9)
    dos_manana = [_chile(3, 7), _chile(3, 10)]
    assert reservas_logic.tope_del_dia_alcanzado(_chile(3, 14), dos_manana, ahora)
    assert not reservas_logic.tope_del_dia_alcanzado(_chile(3, 14), dos_manana[:1], ahora)
    # las de otro dia no cuentan
    assert not reservas_logic.tope_del_dia_alcanzado(_chile(2, 14), dos_manana, ahora)
    # faltando 2 horas se libera
    assert not reservas_logic.tope_del_dia_alcanzado(_chile(3, 14), dos_manana, _chile(3, 12))
    assert reservas_logic.tope_del_dia_alcanzado(_chile(3, 14), dos_manana, _chile(3, 11, 59))


# ------------------------------------------------------------- registro por la API

@pytest.mark.django_db
@pytest.mark.parametrize('hora,esperado', [(6, 400), (10, 201), (18, 400)])
def test_las_solicitudes_solo_se_registran_en_horario(horarios, reloj, autenticar, crear_usuario, monkeypatch, hora, esperado):
    monkeypatch.setattr('taxiasiste.views.requests.get', _google_ok())
    api = autenticar(crear_usuario('cen_hor', rol_nombre='Central'))
    reloj(_chile(2, hora))
    resp = api.post('/api/solicitudes/', {'origen': 'Av. Falsa 123', 'canal_entrada': 'TELEFONO'})
    assert resp.status_code == esperado, resp.data
    if esperado == 400:
        assert 'horario de atención' in str(resp.data['detail'])
        assert not Solicitud.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize('ahora_h,recogida,esperado,texto', [
    (9, (3, 6, 0), 201, ''),
    (16, (2, 18, 0), 201, ''),
    (9, (3, 18, 30), 400, 'recogidas agendadas'),
    (18, (3, 10, 0), 400, 'horario de atención'),
])
def test_agendar_respeta_atencion_y_recogidas(horarios, reloj, autenticar, crear_usuario, monkeypatch,
                                              ahora_h, recogida, esperado, texto):
    monkeypatch.setattr('taxiasiste.views.requests.get', _google_ok())
    api = autenticar(crear_usuario('cen_age', rol_nombre='Central'))
    reloj(_chile(2, ahora_h))
    resp = api.post('/api/reservas/', {'origen': 'Av. Falsa 123', 'fecha_hora_recogida': _chile(*recogida).isoformat()})
    assert resp.status_code == esperado, resp.data
    assert texto in str(resp.data.get('detail', ''))


# ------------------------------------------------------------------ reparto parejo

@pytest.mark.django_db
def test_no_puede_acaparar_las_reservas_de_un_dia(reloj, autenticar, conductor):
    reloj(_chile(2, 8))
    usuario, movil = conductor('cond_tope', 'AGE001', '11111111-1')
    otro, _ = conductor('cond_otro', 'AGE002', '22222222-2')
    reservas = [_reserva(m) for m in (240, 360, 480)]  # 12:00, 14:00 y 16:00 de hoy
    api = autenticar(usuario)
    assert api.post(f'/api/reservas/{reservas[0].pk}/tomar/').status_code == 200
    assert api.post(f'/api/reservas/{reservas[1].pk}/tomar/').status_code == 200
    resp = api.post(f'/api/reservas/{reservas[2].pk}/tomar/')
    assert resp.status_code == 409 and 'Ya tienes 2 reservas' in resp.data['detail']
    lista = api.get('/api/reservas/disponibles/').data
    assert lista[0]['puede_tomar'] is False and 'Ya tienes 2' in lista[0]['motivo_bloqueo']
    # otro conductor si puede tomarla
    assert autenticar(otro).post(f'/api/reservas/{reservas[2].pk}/tomar/').status_code == 200
    assert Reserva.objects.get(pk=reservas[2].pk).movil_id != movil.pk


@pytest.mark.django_db
def test_las_completadas_del_dia_tambien_cuentan(reloj, autenticar, conductor):
    reloj(_chile(2, 8))
    usuario, movil = conductor('cond_comp', 'AGE003', '33333333-3')
    _reserva(-60, movil, 'COMPLETADA')
    _reserva(200, movil)
    nueva = _reserva(420)
    assert autenticar(usuario).post(f'/api/reservas/{nueva.pk}/tomar/').status_code == 409


@pytest.mark.django_db
def test_faltando_dos_horas_se_libera_el_tope(reloj, autenticar, conductor):
    reloj(_chile(2, 8))
    usuario, movil = conductor('cond_libre', 'AGE004', '44444444-4')
    _reserva(300, movil)
    _reserva(480, movil)
    sin_conductor = _reserva(110)  # faltan menos de 2 horas
    assert autenticar(usuario).post(f'/api/reservas/{sin_conductor.pk}/tomar/').status_code == 200


# --------------------------------------------- una carrera del dia contra la agenda

@pytest.mark.django_db
def test_no_puede_aceptar_una_carrera_si_no_le_alcanza(autenticar, conductor):
    usuario, movil = conductor('cond_choca', 'AGE005', '55555555-5')
    reserva = _reserva(70, movil)  # debe salir en 35 min; la carrera supuesta ocupa 55
    s = _solicitud()
    resp = _aceptar(autenticar(usuario), s, movil)
    assert resp.status_code == 409
    assert 'No te alcanza' in resp.data['detail'] and reserva.folio in resp.data['detail']
    s.refresh_from_db()
    movil.refresh_from_db()
    assert s.estado == 'PENDIENTE' and s.movil_id is None and movil.estado_operativo == 'DISPONIBLE'
    assert not Cotizacion.objects.filter(folio=s.folio).exists()


@pytest.mark.django_db
def test_central_tampoco_puede_asignarla(autenticar, crear_usuario, conductor):
    _, movil = conductor('cond_cen', 'AGE006', '66666666-6')
    _reserva(70, movil)
    resp = _aceptar(autenticar(crear_usuario('cen_asig', rol_nombre='Central')), _solicitud(), movil)
    assert resp.status_code == 409 and 'El móvil AGE006 no alcanza' in resp.data['detail']


@pytest.mark.django_db
def test_si_le_alcanza_la_puede_aceptar(autenticar, conductor):
    usuario, movil = conductor('cond_ok', 'AGE007', '77777777-7')
    _reserva(180, movil)
    s = _solicitud()
    assert _aceptar(autenticar(usuario), s, movil).status_code == 200
    s.refresh_from_db()
    movil.refresh_from_db()
    assert s.estado == 'ASIGNADO' and s.movil_id == movil.pk and movil.estado_operativo == 'EN_SERVICIO'


@pytest.mark.django_db
def test_la_duracion_real_de_la_carrera_decide(autenticar, conductor, monkeypatch):
    usuario, movil = conductor('cond_dur', 'AGE008', '88888888-8')
    _reserva(70, movil)  # debe salir en 35 min
    llamadas = []
    monkeypatch.setattr(cotizaciones, 'estimar_ruta_solicitud',
                        lambda s: llamadas.append(1) or getattr(s, 'estimacion', None) or (2000, 480, 2500))
    # 8 min de ida y 8 de vuelta + 15 = 31 min: alcanza
    assert _aceptar(autenticar(usuario), _solicitud(), movil).status_code == 200


@pytest.mark.django_db
def test_un_movil_inexistente_se_rechaza(autenticar, crear_usuario):
    s = _solicitud()
    resp = autenticar(crear_usuario('cen_mov', rol_nombre='Central')).post(
        f'/api/solicitudes/{int(s.pk)}/cambiar_estado/', {'estado': 'ASIGNADO', 'movil': 999999}, format='json')
    assert resp.status_code == 400


# --------------------------------------------- tomar una reserva haciendo una carrera

@pytest.mark.django_db
def test_haciendo_una_carrera_no_puede_tomar_una_reserva_que_se_cruza(autenticar, conductor):
    usuario, movil = conductor('cond_rev', 'AGE009', '99999999-9')
    _solicitud(estado='EN_CURSO', movil=movil, fecha_asignacion=timezone.now())
    cerca, lejos = _reserva(70), _reserva(240)
    api = autenticar(usuario)
    resp = api.post(f'/api/reservas/{cerca.pk}/tomar/')
    assert resp.status_code == 409 and 'carrera que estás haciendo' in resp.data['detail']
    motivos = {r['folio']: r['motivo_bloqueo'] for r in api.get('/api/reservas/disponibles/').data}
    assert 'carrera que estás haciendo' in motivos[cerca.folio] and motivos[lejos.folio] is None
    assert api.post(f'/api/reservas/{lejos.pk}/tomar/').status_code == 200
