import datetime
from zoneinfo import ZoneInfo

import pytest

from taxiasiste.reportes.models import HistorialEvento
from taxiasiste.socios import cobranza
from taxiasiste.socios.models import Bloqueo, ConfigCobranza, Cuota

URL = '/api/tesoreria/configuracion/'
CHILE = ZoneInfo('America/Santiago')
LUNES = datetime.date(2026, 3, 2)


def momento(dia, hora=0, minuto=0):
    """Hora de Chile; dia 2 = lunes 2 de marzo de 2026."""
    return datetime.datetime(2026, 3, dia, hora, minuto, tzinfo=CHILE)


@pytest.fixture
def tesorero(crear_usuario):
    return crear_usuario('tesorero_plazo', rol_nombre='Tesorero')


@pytest.fixture
def crear_cobrable(crear_usuario, crear_socio, crear_movil):
    """Socio con movil activo, ingresado antes de las semanas que se prueban."""
    def _crear(n):
        socio = crear_socio(f'1515151{n}-{n}', usuario=crear_usuario(f'cond_plazo{n}', rol_nombre='Conductor'))
        socio.fecha_ingreso = datetime.date(2025, 1, 1)
        socio.save(update_fields=['fecha_ingreso'])
        crear_movil(socio, f'PLZ00{n}')
        return socio
    return _crear


def regla(tesorero, desde, dia=2, hora=18, auto=True, monto=7000):
    """Por defecto: miercoles a las 18:00 con bloqueo automatico."""
    return cobranza.guardar_configuracion({
        'monto_semanal': monto, 'dia_vencimiento': dia, 'hora_vencimiento': datetime.time(hora, 0),
        'bloqueo_automatico': auto}, tesorero, ahora=desde)


def estado(socio):
    socio.refresh_from_db()
    return socio.estado_socio


def cuota(socio, periodo=LUNES, estado_pago='PENDIENTE', vence=datetime.date(2026, 3, 4), monto=7000):
    return Cuota.objects.create(socio=socio, periodo=periodo, monto=monto, estado_pago=estado_pago,
                                fecha_vencimiento=vence)


# ── Cierre automatico ────────────────────────────────────────────────────────
@pytest.mark.django_db
def test_bloquea_al_cumplirse_la_hora_de_chile_y_solo_a_quien_debe(tesorero, crear_cobrable):
    debe, pago, exento = crear_cobrable(1), crear_cobrable(2), crear_cobrable(3)
    cuota(pago, estado_pago='PAGADO')
    cuota(exento, estado_pago='EXENTO')
    regla(tesorero, desde=momento(2, 9))

    assert cobranza.cierre_automatico(ahora=momento(4, 17, 59)) is None
    assert estado(debe) == 'ACTIVO'

    resultado = cobranza.cierre_automatico(ahora=momento(4, 18, 0))

    assert (resultado['periodo'], resultado['socios_bloqueados']) == (LUNES, 1)
    assert (estado(debe), estado(pago), estado(exento)) == ('BLOQUEADO', 'ACTIVO', 'ACTIVO')
    nueva = Cuota.objects.get(socio=debe, periodo=LUNES)
    assert (nueva.estado_pago, nueva.fecha_vencimiento, nueva.monto) == ('VENCIDO', datetime.date(2026, 3, 4), 7000)
    assert Cuota.objects.get(socio=exento, periodo=LUNES).estado_pago == 'EXENTO'
    assert HistorialEvento.objects.filter(evento='CIERRE_AUTOMATICO').count() == 1


@pytest.mark.django_db
def test_cada_semana_se_cierra_una_sola_vez(tesorero, crear_cobrable):
    socio = crear_cobrable(1)
    regla(tesorero, desde=momento(2, 9))
    assert cobranza.cierre_automatico(ahora=momento(4, 18, 1))
    # Se le perdona el bloqueo a mano: el temporizador no lo vuelve a bloquear.
    Bloqueo.objects.filter(socio=socio).update(activo=0)
    socio.estado_socio = 'ACTIVO'
    socio.save(update_fields=['estado_socio'])

    assert cobranza.cierre_automatico(ahora=momento(5, 10)) is None
    assert estado(socio) == 'ACTIVO'
    assert cobranza.cierre_automatico(ahora=momento(11, 18, 1))['periodo'] == datetime.date(2026, 3, 9)


@pytest.mark.django_db
def test_activar_despues_del_plazo_no_bloquea_a_nadie(tesorero, crear_cobrable):
    socio = crear_cobrable(1)
    regla(tesorero, desde=momento(5, 9))   # jueves: el miercoles de esta semana ya paso

    assert cobranza.cierre_automatico(ahora=momento(5, 9, 1)) is None
    assert estado(socio) == 'ACTIVO'
    assert cobranza.proximo_bloqueo(ConfigCobranza.objects.get(pk=1), ahora=momento(5, 9, 1)) == momento(11, 18)


@pytest.mark.django_db
def test_apagado_no_hace_nada(tesorero, crear_cobrable):
    socio = crear_cobrable(1)
    regla(tesorero, desde=momento(2, 9), auto=False)

    assert cobranza.cierre_automatico(ahora=momento(6, 12)) is None
    assert estado(socio) == 'ACTIVO'


@pytest.mark.django_db
def test_quien_ingreso_despues_del_plazo_no_queda_debiendo(tesorero, crear_cobrable):
    socio = crear_cobrable(1)
    socio.fecha_ingreso = datetime.date(2026, 3, 5)
    socio.save(update_fields=['fecha_ingreso'])
    regla(tesorero, desde=momento(2, 9))

    cobranza.cierre_automatico(ahora=momento(5, 12))

    assert estado(socio) == 'ACTIVO'
    assert not Cuota.objects.filter(socio=socio).exists()


@pytest.mark.django_db
def test_dar_mas_plazo_permite_cerrar_de_nuevo_esa_semana(tesorero, crear_cobrable):
    crear_cobrable(1)
    regla(tesorero, desde=momento(2, 9))
    cobranza.cierre_automatico(ahora=momento(4, 18, 1))

    regla(tesorero, desde=momento(4, 19), dia=4, hora=12)

    assert cobranza.cierre_automatico(ahora=momento(6, 12, 1))['periodo'] == LUNES


# ── Que cuenta como vencida ──────────────────────────────────────────────────
@pytest.mark.django_db
def test_el_plazo_se_mide_con_hora_de_chile(tesorero, crear_cobrable):
    socio = crear_cobrable(1)
    cuota(socio)
    config = regla(tesorero, desde=momento(2, 9))
    vencidas = lambda ahora: Cuota.objects.filter(cobranza.filtro_vencidas(config, ahora)).count()  # noqa: E731

    assert vencidas(momento(4, 17, 59)) == 0
    assert vencidas(momento(4, 18, 0)) == 1
    # 22:00 UTC del miercoles son las 19:00 en Chile; 20:00 UTC son las 17:00.
    assert vencidas(datetime.datetime(2026, 3, 4, 22, tzinfo=datetime.timezone.utc)) == 1
    assert vencidas(datetime.datetime(2026, 3, 4, 20, tzinfo=datetime.timezone.utc)) == 0


# ── Pagar y desbloquear ──────────────────────────────────────────────────────
@pytest.mark.django_db
def test_pagar_la_cuota_vencida_desbloquea_el_mismo_dia(autenticar, tesorero, crear_cobrable):
    socio = crear_cobrable(1)
    hoy = cobranza.hoy()
    deuda = cuota(socio, periodo=cobranza.lunes_de(hoy), estado_pago='VENCIDO', vence=hoy)
    cobranza.bloquear_por_cuota(socio, 'prueba')

    r = autenticar(tesorero).post('/api/tesoreria/pagar_atrasos/', {'id_socio': int(socio.pk)})

    assert r.status_code == 200, r.data
    deuda.refresh_from_db()
    assert (deuda.estado_pago, estado(socio)) == ('PAGADO', 'ACTIVO')


@pytest.mark.django_db
def test_pagar_no_levanta_un_bloqueo_disciplinario(autenticar, tesorero, crear_cobrable):
    socio = crear_cobrable(1)
    Bloqueo.objects.create(socio=socio, motivo='Disciplina', tipo_bloqueo='DISCIPLINARIO',
                           fecha_inicio=LUNES, activo=1)
    socio.estado_socio = 'BLOQUEADO'
    socio.save(update_fields=['estado_socio'])

    r = autenticar(tesorero).post('/api/tesoreria/pagar_movil/', {
        'id_socio': int(socio.pk), 'monto': 7000, 'periodo': cobranza.lunes_de(cobranza.hoy()).isoformat()})

    assert r.status_code == 200, r.data
    assert estado(socio) == 'BLOQUEADO'


# ── Cierre a mano ────────────────────────────────────────────────────────────
@pytest.mark.django_db
def test_no_se_puede_cerrar_una_semana_que_no_vence(autenticar, tesorero, crear_cobrable):
    socio = crear_cobrable(1)
    proxima = cobranza.lunes_de(cobranza.hoy()) + datetime.timedelta(days=7)

    r = autenticar(tesorero).post('/api/reportes/cerrar_semana/', {'periodo': proxima.isoformat(), 'tarifa': 7000})

    assert r.status_code == 400
    assert 'todavía no vence' in r.data['detail']
    assert estado(socio) == 'ACTIVO'
    assert not Cuota.objects.exists()


@pytest.mark.django_db
def test_el_cierre_a_mano_respeta_a_los_exentos(autenticar, tesorero, crear_cobrable):
    exento, debe = crear_cobrable(1), crear_cobrable(2)
    cuota(exento, estado_pago='EXENTO')

    r = autenticar(tesorero).post('/api/reportes/cerrar_semana/', {'periodo': LUNES.isoformat(), 'tarifa': 7000})

    assert r.status_code == 200, r.data
    assert (r.data['cuotas_vencidas'], r.data['socios_bloqueados']) == (1, 1)
    assert (estado(exento), estado(debe)) == ('ACTIVO', 'BLOQUEADO')


# ── Configuracion por la API ─────────────────────────────────────────────────
NUEVA = {'monto_semanal': 8000, 'dia_vencimiento': 2, 'hora_vencimiento': '18:00', 'bloqueo_automatico': True}


@pytest.mark.django_db
def test_parte_en_viernes_al_mediodia_y_apagado(autenticar, tesorero):
    r = autenticar(tesorero).get(URL)

    assert r.status_code == 200
    assert (r.data['dia_vencimiento'], r.data['hora_vencimiento'], r.data['bloqueo_automatico']) == (4, '12:00', False)
    assert r.data['proximo_bloqueo'] is None


@pytest.mark.django_db
def test_el_tesorero_la_cambia_y_queda_registrado(autenticar, tesorero):
    cliente = autenticar(tesorero)

    r = cliente.post(URL, NUEVA, format='json')

    assert r.status_code == 200, r.data
    assert r.data['proximo_bloqueo'] is not None
    leida = cliente.get(URL).data
    assert (leida['monto_semanal'], leida['dia_vencimiento'], leida['hora_vencimiento']) == (8000, 2, '18:00')
    assert HistorialEvento.objects.filter(evento='COBRANZA_CONFIGURADA', usuario=tesorero).count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize('campo, valor', [
    ('monto_semanal', 0), ('monto_semanal', -5), ('monto_semanal', 'mil'),
    ('dia_vencimiento', 7), ('dia_vencimiento', -1),
    ('hora_vencimiento', '25:00'), ('hora_vencimiento', 'medio día'),
    ('bloqueo_automatico', 'quizás'),
])
def test_valores_invalidos(autenticar, tesorero, campo, valor):
    r = autenticar(tesorero).post(URL, {**NUEVA, campo: valor}, format='json')

    assert r.status_code == 400, r.data
    assert isinstance(r.data['detail'], str)


@pytest.mark.django_db
def test_la_lista_de_cobranza_informa_plazo_y_deuda(autenticar, tesorero, crear_cobrable):
    socio = crear_cobrable(1)
    cuota(socio, estado_pago='VENCIDO')

    r = autenticar(tesorero).get('/api/reportes/resumen_tesorero/', {'periodo': LUNES.isoformat()})

    assert r.status_code == 200
    fila = next(f for f in r.data['detalle'] if f['id_socio'] == socio.pk)
    assert (fila['cuotas_vencidas'], fila['monto_vencido']) == (1, 7000.0)
    assert r.data['vencida'] is True
    assert r.data['vence'].startswith('2026-03-06T12:00')
