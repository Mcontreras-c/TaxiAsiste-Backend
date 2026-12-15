"""
Las dos filas del sindicato: la base (sin limite) y la salida del hospital (3 cupos).

* Un llamado ocupa un cupo de la salida aunque todavia no confirme "Voy".
* El paletero puede llamar 2 o 3 a la vez, pero no mas que los cupos libres.
* El lugar que se muestra es el real, sin huecos, y sube cuando alguien de adelante sale.
"""
from datetime import timedelta

import pytest
from django.utils import timezone

from taxiasiste.moviles import fila_logic
from taxiasiste.moviles.models import FilaBase


@pytest.fixture
def paletero(autenticar, crear_usuario):
    """
    Cliente entrado como paletero. `autenticar` reutiliza un unico cliente, asi que se vuelve a
    llamar cada vez que el paletero actua despues de que un conductor lo haya usado.
    """
    usuario = crear_usuario('paletero_fila', rol_nombre='Paletero')
    return lambda: autenticar(usuario)


@pytest.fixture
def en_base(crear_usuario, crear_socio, crear_movil):
    """Pone un movil nuevo en la fila base con la posicion guardada que se pida. Devuelve (usuario, entrada)."""
    contador = {'n': 0}

    def _entrar(posicion=None):
        contador['n'] += 1
        n = contador['n']
        usuario = crear_usuario(f'cond_dos{n}', rol_nombre='Conductor')
        movil = crear_movil(crear_socio(f'2{n:07d}-{n % 10}', usuario=usuario), f'DOS{n:03d}')
        entrada = FilaBase.objects.create(
            movil=movil, posicion=posicion or n, estado='EN_ESPERA',
            fecha_ingreso=timezone.now() - timedelta(minutes=10 - n),
        )
        return usuario, entrada

    return _entrar


def url(entrada, accion):
    return f'/api/fila-base/{int(entrada.id_fila)}/{accion}/'


def lugares_por_patente(client):
    return {e['patente']: (e['estado'], e['posicion']) for e in client.get('/api/fila-base/?todos=1').data
            if e['estado'] in ('EN_ESPERA', 'LLAMADO')}


# ============ El lugar en la fila base ============

@pytest.mark.django_db
def test_cuando_el_primero_sale_los_de_atras_suben_un_lugar(paletero, en_base):
    _, primero = en_base()
    _, segundo = en_base()
    _, tercero = en_base()

    assert paletero().post(url(primero, 'retirar')).status_code == 200

    assert fila_logic.lugares() == {segundo.pk: 1, tercero.pk: 2}
    # La respuesta de la API muestra lo mismo, no el numero guardado al entrar (2 y 3).
    por_patente = lugares_por_patente(paletero())
    assert por_patente[segundo.movil.patente] == ('EN_ESPERA', 1)
    assert por_patente[tercero.movil.patente] == ('EN_ESPERA', 2)


@pytest.mark.django_db
def test_el_lugar_de_la_base_no_cuenta_a_los_que_ya_fueron_llamados(paletero, en_base):
    _, primero = en_base()
    _, segundo = en_base()
    _, tercero = en_base()

    assert paletero().post(url(primero, 'llamar')).status_code == 200

    por_patente = lugares_por_patente(paletero())
    assert por_patente[segundo.movil.patente] == ('EN_ESPERA', 1)
    assert por_patente[tercero.movil.patente] == ('EN_ESPERA', 2)


@pytest.mark.django_db
def test_los_numeros_guardados_con_huecos_se_muestran_sin_huecos(en_base):
    _, a = en_base(posicion=4)
    _, b = en_base(posicion=9)

    assert fila_logic.lugares() == {a.pk: 1, b.pk: 2}


# ============ Se llama siempre al primero ============

@pytest.mark.django_db
def test_solo_se_puede_llamar_al_primero_de_la_base(paletero, en_base):
    _, primero = en_base()
    _, segundo = en_base()

    respuesta = paletero().post(url(segundo, 'llamar'))

    assert respuesta.status_code == 400
    assert primero.movil.patente in respuesta.data['detail']
    segundo.refresh_from_db()
    assert segundo.estado == 'EN_ESPERA'


@pytest.mark.django_db
def test_el_segundo_se_puede_llamar_cuando_el_primero_ya_fue_llamado(paletero, en_base):
    _, primero = en_base()
    _, segundo = en_base()

    assert paletero().post(url(primero, 'llamar')).status_code == 200
    assert paletero().post(url(segundo, 'llamar')).status_code == 200


@pytest.mark.django_db
def test_el_segundo_pasa_a_ser_el_primero_cuando_el_primero_sale_de_la_base(paletero, en_base):
    _, primero = en_base()
    _, segundo = en_base()
    paletero().post(url(primero, 'retirar'))

    assert paletero().post(url(segundo, 'llamar')).status_code == 200


@pytest.mark.django_db
def test_el_orden_lo_da_la_llegada_aunque_el_numero_guardado_tenga_huecos(paletero, en_base):
    _, a = en_base(posicion=4)
    _, b = en_base(posicion=9)

    assert paletero().post(url(b, 'llamar')).status_code == 400
    assert paletero().post(url(a, 'llamar')).status_code == 200


# ============ Los cupos de la salida del hospital ============

@pytest.mark.django_db
def test_se_pueden_llamar_tres_a_la_vez_y_el_cuarto_espera(paletero, en_base):
    entradas = [en_base()[1] for _ in range(4)]

    respuestas = [paletero().post(url(e, 'llamar')) for e in entradas]

    assert [r.status_code for r in respuestas] == [200, 200, 200, 400]
    assert 'cupos ocupados' in respuestas[3].data['detail']
    entradas[3].refresh_from_db()
    assert entradas[3].estado == 'EN_ESPERA'
    assert FilaBase.objects.filter(estado='LLAMADO').count() == 3


@pytest.mark.django_db
def test_al_salir_un_movil_de_la_salida_queda_un_cupo_libre(paletero, en_base):
    entradas = [en_base()[1] for _ in range(4)]
    for e in entradas[:3]:
        paletero().post(url(e, 'llamar'))
    assert paletero().post(url(entradas[3], 'llamar')).status_code == 400

    # El primero carga pasajero y sale en carrera.
    assert paletero().post(url(entradas[0], 'retirar')).status_code == 200

    assert paletero().post(url(entradas[3], 'llamar')).status_code == 200


@pytest.mark.django_db
def test_un_llamado_sin_voy_que_se_vence_devuelve_su_cupo(paletero, en_base):
    entradas = [en_base()[1] for _ in range(4)]
    for e in entradas[:3]:
        paletero().post(url(e, 'llamar'))
    # El tercero lleva mas de 3 minutos sin responder.
    FilaBase.objects.filter(pk=entradas[2].pk).update(fecha_llamado=timezone.now() - timedelta(seconds=400))

    respuesta = paletero().post(url(entradas[3], 'llamar'))

    assert respuesta.status_code == 200
    entradas[2].refresh_from_db()
    assert entradas[2].estado == 'EN_ESPERA' and entradas[2].no_respuestas == 1


@pytest.mark.django_db
def test_los_cupos_se_pueden_cambiar_con_el_ajuste(paletero, en_base, settings):
    settings.FILA_SALIDA_CUPOS = 1
    _, primero = en_base()
    _, segundo = en_base()

    assert paletero().post(url(primero, 'llamar')).status_code == 200
    assert paletero().post(url(segundo, 'llamar')).status_code == 400


@pytest.mark.django_db
def test_llamar_a_un_movil_que_ya_esta_llamado_sigue_siendo_error(paletero, en_base):
    _, entrada = en_base()
    paletero().post(url(entrada, 'llamar'))

    assert paletero().post(url(entrada, 'llamar')).status_code == 400


# ============ El lugar en la salida del hospital ============

@pytest.mark.django_db
def test_el_lugar_en_la_salida_lo_da_el_orden_en_que_confirman_voy(autenticar, paletero, en_base):
    (u1, e1), (u2, e2), (_, e3) = en_base(), en_base(), en_base()
    for e in (e1, e2, e3):
        paletero().post(url(e, 'llamar'))

    # Llegan en otro orden que el del llamado: primero el 2.º, despues el 1.º.
    assert autenticar(u2).post(url(e2, 'confirmar')).status_code == 200
    assert autenticar(u1).post(url(e1, 'confirmar')).status_code == 200

    # Los que ya llegaron toman los primeros lugares; el que va en camino, el siguiente.
    assert fila_logic.lugares() == {e2.pk: 1, e1.pk: 2, e3.pk: 3}
    por_patente = lugares_por_patente(paletero())
    assert por_patente[e2.movil.patente] == ('LLAMADO', 1)
    assert por_patente[e1.movil.patente] == ('LLAMADO', 2)
    assert por_patente[e3.movil.patente] == ('LLAMADO', 3)


@pytest.mark.django_db
def test_cuando_carga_el_primero_de_la_salida_los_otros_suben(autenticar, paletero, en_base):
    (u1, e1), (u2, e2), (u3, e3) = en_base(), en_base(), en_base()
    for u, e in ((u1, e1), (u2, e2), (u3, e3)):
        paletero().post(url(e, 'llamar'))
        autenticar(u).post(url(e, 'confirmar'))
    assert fila_logic.lugares() == {e1.pk: 1, e2.pk: 2, e3.pk: 3}

    paletero().post(url(e1, 'retirar'))  # sale en carrera

    assert fila_logic.lugares() == {e2.pk: 1, e3.pk: 2}


@pytest.mark.django_db
def test_la_base_y_la_salida_se_numeran_por_separado(autenticar, paletero, en_base):
    (u1, e1), (_, e2), (_, e3) = en_base(), en_base(), en_base()
    paletero().post(url(e1, 'llamar'))
    autenticar(u1).post(url(e1, 'confirmar'))

    lugares = fila_logic.lugares()

    assert lugares[e1.pk] == 1                   # primero en la salida
    assert (lugares[e2.pk], lugares[e3.pk]) == (1, 2)  # la base cuenta desde 1 sin el que ya avanzo


@pytest.mark.django_db
def test_un_conductor_puede_dejar_su_lugar_en_la_salida(autenticar, paletero, en_base):
    """Se retira por un problema personal o porque tomo una carrera por otra aplicacion."""
    (u1, e1), (u2, e2) = en_base(), en_base()
    for u, e in ((u1, e1), (u2, e2)):
        paletero().post(url(e, 'llamar'))
        autenticar(u).post(url(e, 'confirmar'))

    assert autenticar(u1).post(url(e1, 'retirar')).status_code == 200

    e1.refresh_from_db()
    assert e1.estado == 'RETIRADO' and e1.motivo_salida is None  # lo decidio una persona
    assert fila_logic.lugares() == {e2.pk: 1}


# ============ Lo que piden las pantallas: ?vigentes=1 ============

@pytest.mark.django_db
def test_vigentes_trae_las_dos_filas_y_solo_las_salidas_recientes(paletero, en_base):
    _, en_la_base = en_base()
    _, llamado = en_base()
    _, salio_hace_poco = en_base()
    _, salio_hace_dias = en_base()
    FilaBase.objects.filter(pk=llamado.pk).update(estado='LLAMADO', fecha_llamado=timezone.now())
    FilaBase.objects.filter(pk=salio_hace_poco.pk).update(estado='RETIRADO', fecha_salida=timezone.now() - timedelta(minutes=10))
    FilaBase.objects.filter(pk=salio_hace_dias.pk).update(estado='RETIRADO', fecha_salida=timezone.now() - timedelta(days=3))

    por_defecto = {e['id_fila'] for e in paletero().get('/api/fila-base/').data}
    vigentes = {e['id_fila'] for e in paletero().get('/api/fila-base/?vigentes=1').data}
    todos = {e['id_fila'] for e in paletero().get('/api/fila-base/?todos=1').data}

    assert por_defecto == {en_la_base.pk}                                   # como antes
    assert vigentes == {en_la_base.pk, llamado.pk, salio_hace_poco.pk}
    assert todos == {en_la_base.pk, llamado.pk, salio_hace_poco.pk, salio_hace_dias.pk}
