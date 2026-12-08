"""Un socio BLOQUEADO no entra a la fila y, si ya estaba dentro, sale de ella."""
from io import StringIO

import pytest
from django.core.management import call_command
from django.utils import timezone

from taxiasiste.moviles.models import FilaBase
from taxiasiste.socios import cobranza


@pytest.fixture
def nuevo_conductor(crear_usuario, crear_socio, crear_movil):
    """Crea un conductor con su socio y movil. Devuelve (usuario, socio, movil)."""
    contador = {'n': 0}

    def _crear():
        contador['n'] += 1
        n = contador['n']
        usuario = crear_usuario(f'cond_bloq{n}', rol_nombre='Conductor')
        socio = crear_socio(f'2{n:07d}-{n % 10}', usuario=usuario)
        movil = crear_movil(socio, f'BLOQ{n:02d}')
        return usuario, socio, movil

    return _crear


def en_fila(movil, posicion=1, estado='EN_ESPERA', **extra):
    return FilaBase.objects.create(
        movil=movil, posicion=posicion, estado=estado, fecha_ingreso=timezone.now(), **extra,
    )


def bloquear_a_mano(socio):
    socio.estado_socio = 'BLOQUEADO'
    socio.save(update_fields=['estado_socio'])


@pytest.mark.django_db
def test_bloqueado_por_cuota_no_entra_y_se_le_dice_como_resolverlo(autenticar, nuevo_conductor):
    usuario, socio, movil = nuevo_conductor()
    cobranza.bloquear_por_cuota(socio, 'Plazo vencido sin pago')

    resp = autenticar(usuario).post('/api/fila-base/', {'movil': movil.id_movil})

    assert resp.status_code == 400
    assert 'Tesorero' in resp.data['detail']
    assert not FilaBase.objects.filter(movil=movil).exists()


@pytest.mark.django_db
def test_bloqueado_a_mano_no_entra_y_el_mensaje_no_habla_de_cuotas(autenticar, nuevo_conductor):
    usuario, socio, movil = nuevo_conductor()
    bloquear_a_mano(socio)

    resp = autenticar(usuario).post('/api/fila-base/', {'movil': movil.id_movil})

    assert resp.status_code == 400
    assert 'directiva' in resp.data['detail']
    assert 'cuota' not in resp.data['detail']


@pytest.mark.django_db
def test_paletero_no_puede_meterlo_y_no_se_le_cuenta_la_deuda(autenticar, crear_usuario, nuevo_conductor):
    _, socio, movil = nuevo_conductor()
    cobranza.bloquear_por_cuota(socio, 'Plazo vencido sin pago')
    paletero = crear_usuario('paletero_bloq', rol_nombre='Paletero')

    resp = autenticar(paletero).post('/api/fila-base/', {'movil': movil.id_movil})

    assert resp.status_code == 400
    assert resp.data['detail'] == 'Este móvil está bloqueado y no puede entrar a la fila.'


@pytest.mark.django_db
def test_al_desbloquearse_puede_volver_a_entrar(autenticar, nuevo_conductor):
    usuario, socio, movil = nuevo_conductor()
    cobranza.bloquear_por_cuota(socio, 'Plazo vencido sin pago')
    cobranza.desbloquear_si_al_dia(socio)

    resp = autenticar(usuario).post('/api/fila-base/', {'movil': movil.id_movil})

    assert resp.status_code == 201


@pytest.mark.django_db
def test_al_leer_la_fila_sale_quien_quedo_bloqueado(autenticar, nuevo_conductor):
    usuario_libre, _, movil_libre = nuevo_conductor()
    _, socio, movil = nuevo_conductor()
    bloqueada = en_fila(movil, posicion=1)
    libre = en_fila(movil_libre, posicion=2)
    bloquear_a_mano(socio)

    resp = autenticar(usuario_libre).get('/api/fila-base/')

    assert [e['id_fila'] for e in resp.data] == [libre.pk]
    bloqueada.refresh_from_db()
    assert bloqueada.estado == 'RETIRADO'
    assert bloqueada.motivo_salida == 'bloqueado'
    assert bloqueada.fecha_salida is not None


@pytest.mark.django_db
def test_un_llamado_sin_confirmar_sale_pero_uno_confirmado_termina_su_servicio(autenticar, nuevo_conductor):
    usuario, socio_a, movil_a = nuevo_conductor()
    _, socio_b, movil_b = nuevo_conductor()
    sin_voy = en_fila(movil_a, 1, estado='LLAMADO', fecha_llamado=timezone.now())
    con_voy = en_fila(movil_b, 2, estado='LLAMADO', fecha_llamado=timezone.now(),
                      confirmado_en=timezone.now())
    bloquear_a_mano(socio_a)
    bloquear_a_mano(socio_b)

    autenticar(usuario).get('/api/fila-base/?todos=1')

    sin_voy.refresh_from_db()
    con_voy.refresh_from_db()
    assert sin_voy.estado == 'RETIRADO' and sin_voy.motivo_salida == 'bloqueado'
    assert con_voy.estado == 'LLAMADO'


@pytest.mark.django_db
def test_no_se_puede_llamar_a_un_bloqueado(autenticar, crear_usuario, nuevo_conductor):
    _, socio, movil = nuevo_conductor()
    entrada = en_fila(movil)
    bloquear_a_mano(socio)
    paletero = crear_usuario('paletero_llama', rol_nombre='Paletero')

    resp = autenticar(paletero).post(f'/api/fila-base/{entrada.pk:.0f}/llamar/')

    assert resp.status_code == 400
    assert 'bloqueado' in resp.data['detail']
    entrada.refresh_from_db()
    assert entrada.estado == 'RETIRADO'


@pytest.mark.django_db
def test_voy_de_un_bloqueado_le_explica_por_que_salio(autenticar, nuevo_conductor):
    usuario, socio, movil = nuevo_conductor()
    entrada = en_fila(movil, estado='LLAMADO', fecha_llamado=timezone.now())
    bloquear_a_mano(socio)

    resp = autenticar(usuario).post(f'/api/fila-base/{entrada.pk:.0f}/confirmar/')

    assert resp.status_code == 409
    assert 'bloquead' in resp.data['detail']


@pytest.mark.django_db
def test_el_temporizador_tambien_saca_a_los_bloqueados(nuevo_conductor):
    _, socio, movil = nuevo_conductor()
    entrada = en_fila(movil)
    bloquear_a_mano(socio)
    salida = StringIO()

    call_command('retirar_inactivos_fila', stdout=salida)

    entrada.refresh_from_db()
    assert entrada.estado == 'RETIRADO' and entrada.motivo_salida == 'bloqueado'
    assert 'Bloqueados: 1' in salida.getvalue()
