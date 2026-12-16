"""
Anotar un movil directo en la paleta (aviso por radio) y entrar a la fila base solo estando en la base.
"""
from datetime import timedelta

import pytest
from django.utils import timezone

from taxiasiste.moviles import geocerca
from taxiasiste.moviles.models import FilaBase, UbicacionActual
from taxiasiste.reportes.models import HistorialEvento

ANOTAR = '/api/fila-base/anotar/'
EN_LA_BASE = {'lat': -33.42546, 'lng': -70.74574}
LEJOS = {'lat': -33.4263, 'lng': -70.6105}


@pytest.fixture
def paletero(autenticar, crear_usuario):
    usuario = crear_usuario('paletero_paleta', rol_nombre='Paletero')
    return lambda: autenticar(usuario)


@pytest.fixture
def nuevo_movil(crear_usuario, crear_socio, crear_movil):
    contador = {'n': 0}

    def _crear():
        contador['n'] += 1
        n = contador['n']
        usuario = crear_usuario(f'cond_paleta{n}', rol_nombre='Conductor')
        return usuario, crear_movil(crear_socio(f'3{n:07d}-{n % 10}', usuario=usuario), f'PAL{n:03d}')

    return _crear


def anotar(client, movil):
    return client.post(ANOTAR, {'movil': int(movil.pk)}, format='json')


# ============ Anotar en la paleta ============

@pytest.mark.django_db
def test_con_la_base_vacia_el_movil_queda_primero_en_la_salida_y_confirmado(paletero, nuevo_movil):
    _, movil = nuevo_movil()

    r = anotar(paletero(), movil)

    assert r.status_code == 201
    assert (r.data['estado'], r.data['posicion'], r.data['confirmado'], r.data['directo']) == ('LLAMADO', 1, True, True)
    assert r.data['segundos_restantes'] is None


@pytest.mark.django_db
def test_los_siguientes_toman_el_2_y_el_3_y_el_cuarto_no_cabe(paletero, nuevo_movil):
    respuestas = [anotar(paletero(), nuevo_movil()[1]) for _ in range(4)]

    assert [r.status_code for r in respuestas] == [201, 201, 201, 400]
    assert [r.data['posicion'] for r in respuestas[:3]] == [1, 2, 3]
    assert 'llena' in respuestas[3].data['detail']


@pytest.mark.django_db
def test_con_alguien_esperando_en_la_base_no_se_puede_anotar(paletero, nuevo_movil):
    _, esperando = nuevo_movil()
    FilaBase.objects.create(movil=esperando, posicion=1, estado='EN_ESPERA', fecha_ingreso=timezone.now())

    r = anotar(paletero(), nuevo_movil()[1])

    assert r.status_code == 400
    assert 'esperando en la base' in r.data['detail']


@pytest.mark.django_db
def test_no_se_anota_un_movil_bloqueado_ni_con_carrera_ni_repetido(paletero, nuevo_movil):
    _, bloqueado = nuevo_movil()
    bloqueado.estado_operativo = 'BLOQUEADO'
    bloqueado.save(update_fields=['estado_operativo'])
    _, ocupado = nuevo_movil()
    ocupado.estado_operativo = 'EN_VIAJE'
    ocupado.save(update_fields=['estado_operativo'])
    _, repetido = nuevo_movil()

    assert 'bloqueado' in anotar(paletero(), bloqueado).data['detail']
    assert 'carrera' in anotar(paletero(), ocupado).data['detail']
    assert anotar(paletero(), repetido).status_code == 201
    assert 'ya está en la fila' in anotar(paletero(), repetido).data['detail']


@pytest.mark.django_db
def test_un_conductor_no_se_puede_anotar_solo(autenticar, nuevo_movil):
    usuario, movil = nuevo_movil()

    assert anotar(autenticar(usuario), movil).status_code == 403
    assert not FilaBase.objects.filter(movil=movil).exists()


@pytest.mark.django_db
def test_sin_movil_responde_400(paletero):
    assert paletero().post(ANOTAR, {}, format='json').status_code == 400


@pytest.mark.django_db
def test_queda_registrado_quien_lo_anoto(paletero, nuevo_movil):
    _, movil = nuevo_movil()
    r = anotar(paletero(), movil)

    evento = HistorialEvento.objects.get(evento='ANOTADO_EN_PALETA', entidad_id=int(r.data['id_fila']))
    assert evento.usuario.username == 'paletero_paleta'
    assert movil.patente in evento.detalle


@pytest.mark.django_db
def test_un_llamado_normal_que_confirma_no_figura_como_directo(paletero, nuevo_movil, autenticar):
    usuario, movil = nuevo_movil()
    entrada = FilaBase.objects.create(movil=movil, posicion=1, estado='EN_ESPERA',
                                      fecha_ingreso=timezone.now() - timedelta(minutes=5))
    assert paletero().post(f'/api/fila-base/{int(entrada.id_fila)}/llamar/').status_code == 200

    r = autenticar(usuario).post(f'/api/fila-base/{int(entrada.id_fila)}/confirmar/')

    assert r.status_code == 200 and r.data['directo'] is False


@pytest.mark.django_db
def test_disponibles_trae_solo_a_los_que_se_pueden_anotar(paletero, nuevo_movil):
    _, libre = nuevo_movil()
    _, en_fila = nuevo_movil()
    FilaBase.objects.create(movil=en_fila, posicion=1, estado='EN_ESPERA', fecha_ingreso=timezone.now())
    _, bloqueado = nuevo_movil()
    bloqueado.estado_operativo = 'BLOQUEADO'
    bloqueado.save(update_fields=['estado_operativo'])

    patentes = {m['patente'] for m in paletero().get('/api/fila-base/disponibles/').data}

    assert libre.patente in patentes
    assert not {en_fila.patente, bloqueado.patente} & patentes


@pytest.mark.django_db
def test_un_conductor_no_ve_la_lista_de_disponibles(autenticar, nuevo_movil):
    usuario, _ = nuevo_movil()
    assert autenticar(usuario).get('/api/fila-base/disponibles/').status_code == 403


# ============ Entrar a la fila solo desde la base ============

def entrar(client, movil, **extra):
    return client.post('/api/fila-base/', {'movil': int(movil.pk), **extra}, format='json')


@pytest.mark.django_db
def test_apagado_se_entra_desde_cualquier_parte(autenticar, nuevo_movil, settings):
    settings.FILA_GEOCERCA_ACTIVA = False
    usuario, movil = nuevo_movil()
    assert entrar(autenticar(usuario), movil, **LEJOS).status_code == 201


@pytest.mark.django_db
def test_prendido_se_entra_estando_en_la_base(autenticar, nuevo_movil, settings):
    settings.FILA_GEOCERCA_ACTIVA = True
    usuario, movil = nuevo_movil()
    assert entrar(autenticar(usuario), movil, **EN_LA_BASE).status_code == 201


@pytest.mark.django_db
def test_prendido_de_lejos_se_rechaza_y_dice_a_cuanto_esta(autenticar, nuevo_movil, settings):
    settings.FILA_GEOCERCA_ACTIVA = True
    usuario, movil = nuevo_movil()

    r = entrar(autenticar(usuario), movil, **LEJOS)

    assert r.status_code == 400
    assert 'km de la base' in str(r.data['detail'])
    assert not FilaBase.objects.filter(movil=movil).exists()


@pytest.mark.django_db
def test_prendido_una_ubicacion_simulada_se_rechaza(autenticar, nuevo_movil, settings):
    settings.FILA_GEOCERCA_ACTIVA = True
    usuario, movil = nuevo_movil()

    r = entrar(autenticar(usuario), movil, simulada=True, **EN_LA_BASE)

    assert r.status_code == 400 and 'simulada' in str(r.data['detail'])


@pytest.mark.django_db
def test_prendido_sin_ninguna_ubicacion_se_rechaza(autenticar, nuevo_movil, settings):
    settings.FILA_GEOCERCA_ACTIVA = True
    usuario, movil = nuevo_movil()

    r = entrar(autenticar(usuario), movil)

    assert r.status_code == 400 and 'No pudimos ubicarte' in str(r.data['detail'])


@pytest.mark.django_db
def test_una_app_que_no_manda_coordenadas_se_decide_con_su_ultima_ubicacion(autenticar, nuevo_movil, settings):
    settings.FILA_GEOCERCA_ACTIVA = True
    usuario, movil = nuevo_movil()
    UbicacionActual.objects.create(movil=movil, actualizado_en=timezone.now(), **EN_LA_BASE)

    assert entrar(autenticar(usuario), movil).status_code == 201


@pytest.mark.django_db
def test_una_ubicacion_guardada_vieja_no_sirve(autenticar, nuevo_movil, settings):
    settings.FILA_GEOCERCA_ACTIVA = True
    usuario, movil = nuevo_movil()
    UbicacionActual.objects.create(movil=movil, actualizado_en=timezone.now() - timedelta(minutes=10), **EN_LA_BASE)

    assert entrar(autenticar(usuario), movil).status_code == 400


@pytest.mark.django_db
def test_al_paletero_no_se_le_exige_estar_en_la_base(paletero, nuevo_movil, settings):
    settings.FILA_GEOCERCA_ACTIVA = True
    _, movil = nuevo_movil()
    assert entrar(paletero(), movil).status_code == 201


@pytest.mark.django_db
def test_la_app_puede_leer_la_configuracion(autenticar, nuevo_movil, settings):
    settings.FILA_GEOCERCA_ACTIVA = True
    usuario, _ = nuevo_movil()

    r = autenticar(usuario).get('/api/fila-base/geocerca/')

    assert r.status_code == 200
    assert r.data == {'activa': True, 'lat': settings.FILA_BASE_LAT, 'lng': settings.FILA_BASE_LNG,
                      'radio_m': settings.FILA_BASE_RADIO_M}


def test_distancias():
    assert geocerca.metros_entre(-33.42546, -70.74574, -33.42546, -70.74574) == 0
    # El pin del borde oriente de la plaza queda a unos 18 m del centro.
    assert 15 < geocerca.metros_entre(-33.425474, -70.745547, -33.42546, -70.74574) < 21
    assert geocerca.texto_distancia(642) == '640 m'
    assert geocerca.texto_distancia(9412) == '9,4 km'
