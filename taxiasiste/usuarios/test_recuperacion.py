"""
"Olvidé mi clave" con confirmación por correo: pedir el código no cambia nada; la clave solo cambia
cuando la persona escribe el código que llegó a su correo y elige la nueva.
"""
import re

import pytest
from django.core import mail
from rest_framework.test import APIClient
from rest_framework.throttling import SimpleRateThrottle

from taxiasiste.reportes.models import HistorialEvento
from taxiasiste.usuarios import recuperacion
from taxiasiste.usuarios.models import Usuario

CLAVE = 'ClaveVieja1'
CORREO = 'olvidadiza@example.cl'
NUEVA = 'ClaveNueva9'
PEDIR = '/api/usuarios/olvide_password/'
RESTABLECER = '/api/usuarios/restablecer_password/'


@pytest.fixture
def cuenta(crear_usuario):
    return crear_usuario('olvidadiza', password=CLAVE, rol_nombre='Central', email=CORREO)


def pedir(api_client, correo=CORREO):
    return api_client.post(PEDIR, {'email': correo}, format='json')


def codigo_enviado():
    """El código tal como lo lee la persona en el correo."""
    assert len(mail.outbox) == 1
    return re.search(r'Tu código: ([A-Z0-9]{4}-[A-Z0-9]{4})', mail.outbox[0].body).group(1)


def restablecer(api_client, codigo, correo=CORREO, nueva=NUEVA):
    return api_client.post(RESTABLECER, {'email': correo, 'codigo': codigo, 'password_nueva': nueva}, format='json')


def puede_ingresar(clave, usuario='olvidadiza'):
    return APIClient().post('/api/login/', {'username': usuario, 'password': clave}).status_code == 200


# ── Paso 1: pedir el código ──────────────────────────────────────────────────
@pytest.mark.django_db
def test_pedir_el_codigo_no_cambia_la_clave_y_lo_manda_por_correo(api_client, cuenta):
    anterior = cuenta.password_hash

    resp = pedir(api_client)

    cuenta.refresh_from_db()
    assert resp.status_code == 200
    assert cuenta.password_hash == anterior
    assert puede_ingresar(CLAVE)
    correo = mail.outbox[0]
    assert correo.to == [CORREO]
    # El correo trae un código, nunca una clave ni el hash de la actual.
    assert CLAVE not in correo.body and anterior not in correo.body
    assert 'Es válido por 15 minutos' in correo.body


@pytest.mark.django_db
def test_la_respuesta_es_la_misma_exista_o_no_el_correo(api_client, cuenta):
    existe = pedir(api_client)
    mail.outbox.clear()
    no_existe = pedir(api_client, 'nadie@example.cl')

    assert existe.status_code == no_existe.status_code == 200
    assert existe.data == no_existe.data
    assert mail.outbox == []


@pytest.mark.django_db
@pytest.mark.parametrize('estado', ['INACTIVO', 'BLOQUEADO'])
def test_una_cuenta_que_no_esta_activa_no_recibe_codigo(api_client, cuenta, estado):
    Usuario.objects.filter(pk=cuenta.pk).update(estado=estado)

    assert pedir(api_client).status_code == 200
    assert mail.outbox == []


@pytest.mark.django_db
def test_pedirlo_seguido_no_llena_la_casilla(api_client, cuenta):
    for _ in range(3):
        assert pedir(api_client).status_code == 200

    assert len(mail.outbox) == 1


@pytest.mark.django_db
@pytest.mark.parametrize('correo', [None, '', '   ', ['a@b.cl'], {'a': 1}, 123, 'x' * 500])
def test_pedir_con_datos_raros_responde_igual_y_no_falla(api_client, cuenta, correo):
    resp = pedir(api_client, correo)

    assert resp.status_code == 200
    assert mail.outbox == []


# ── Paso 2: confirmar con el código ──────────────────────────────────────────
@pytest.mark.django_db
def test_con_el_codigo_correcto_se_cambia_la_clave(api_client, cuenta):
    pedir(api_client)

    resp = restablecer(api_client, codigo_enviado())

    assert resp.status_code == 200
    assert puede_ingresar(NUEVA)
    assert not puede_ingresar(CLAVE)


@pytest.mark.django_db
def test_cambiar_la_clave_cierra_las_sesiones_y_avisa_por_correo(api_client, cuenta):
    sesion = APIClient()
    entrada = sesion.post('/api/login/', {'username': 'olvidadiza', 'password': CLAVE})
    sesion.credentials(HTTP_AUTHORIZATION=f'Bearer {entrada.data["access"]}')
    assert sesion.get('/api/usuarios/me/').status_code == 200
    pedir(api_client)
    codigo = codigo_enviado()

    restablecer(api_client, codigo)

    assert sesion.get('/api/usuarios/me/').status_code == 401
    assert len(mail.outbox) == 2
    assert mail.outbox[1].to == [CORREO]
    assert 'se cambió' in mail.outbox[1].body
    assert NUEVA not in mail.outbox[1].body


@pytest.mark.django_db
def test_el_codigo_sirve_una_sola_vez(api_client, cuenta):
    pedir(api_client)
    codigo = codigo_enviado()
    assert restablecer(api_client, codigo).status_code == 200

    otra = restablecer(api_client, codigo, nueva='OtraClave77')

    assert otra.status_code == 400
    assert puede_ingresar(NUEVA)
    assert not puede_ingresar('OtraClave77')


@pytest.mark.django_db
@pytest.mark.parametrize('escribir', [
    lambda c: c.lower(),
    lambda c: c.replace('-', ''),
    lambda c: f'  {c}  ',
    lambda c: c.replace('-', ' '),
])
def test_el_codigo_se_acepta_como_lo_escriba_la_persona(api_client, cuenta, escribir):
    pedir(api_client)

    assert restablecer(api_client, escribir(codigo_enviado())).status_code == 200


@pytest.mark.django_db
def test_un_codigo_equivocado_no_cambia_nada(api_client, cuenta):
    pedir(api_client)
    codigo = codigo_enviado()
    equivocado = ('A' if codigo[0] != 'A' else 'B') + codigo[1:]

    resp = restablecer(api_client, equivocado)

    assert resp.status_code == 400
    assert resp.data == {'detail': 'El código es incorrecto o ya venció.'}
    assert puede_ingresar(CLAVE)
    assert not puede_ingresar(NUEVA)


@pytest.mark.django_db
def test_un_correo_que_no_existe_recibe_la_misma_respuesta_que_un_codigo_malo(api_client, cuenta):
    pedir(api_client)
    codigo = codigo_enviado()

    sin_cuenta = restablecer(api_client, codigo, correo='nadie@example.cl')
    mal_codigo = restablecer(api_client, 'ZZZZ-ZZZZ')

    assert sin_cuenta.status_code == mal_codigo.status_code == 400
    assert sin_cuenta.data == mal_codigo.data


@pytest.mark.django_db
@pytest.mark.parametrize('codigo', [None, '', 'ABC', 'ABCD-EFG0', 'ABCD-EFGI', "ABCD-EF'--", '1234-5678' * 5,
                                   ['ABCD-EFGH'], 12345678, {'a': 'b'}])
def test_un_codigo_con_forma_invalida_se_rechaza_sin_error(api_client, cuenta, codigo):
    resp = restablecer(api_client, codigo)

    assert resp.status_code == 400
    assert resp.data == {'detail': 'El código es incorrecto o ya venció.'}


@pytest.mark.django_db
def test_el_codigo_de_una_cuenta_no_sirve_en_otra(api_client, cuenta, crear_usuario):
    crear_usuario('otra_persona', password=CLAVE, email='otra@example.cl')
    pedir(api_client)
    codigo = codigo_enviado()

    resp = restablecer(api_client, codigo, correo='otra@example.cl')

    assert resp.status_code == 400
    assert puede_ingresar(CLAVE, 'otra_persona')


@pytest.mark.django_db
def test_si_cambia_el_correo_de_la_cuenta_el_codigo_deja_de_servir(api_client, cuenta):
    pedir(api_client)
    codigo = codigo_enviado()
    Usuario.objects.filter(pk=cuenta.pk).update(email='nuevo@example.cl')

    assert restablecer(api_client, codigo, correo='nuevo@example.cl').status_code == 400
    assert restablecer(api_client, codigo).status_code == 400


@pytest.mark.django_db
def test_si_la_cuenta_se_da_de_baja_el_codigo_ya_no_sirve(api_client, cuenta):
    pedir(api_client)
    codigo = codigo_enviado()
    Usuario.objects.filter(pk=cuenta.pk).update(estado='INACTIVO')

    assert restablecer(api_client, codigo).status_code == 400


@pytest.mark.django_db
@pytest.mark.parametrize('nueva, falla', [
    ('corta1', True),
    ('sololetrasaqui', True),
    ('12345678', True),
    ('con espacio 1', True),
    ("comilla'1234", True),
    ('x' * 80 + '1', True),
    (None, True),
    ('', True),
    (['ClaveNueva9'], True),
    ('Larga*Clave-9', False),
])
def test_la_clave_nueva_cumple_las_mismas_reglas_de_siempre(api_client, cuenta, nueva, falla):
    pedir(api_client)

    resp = restablecer(api_client, codigo_enviado(), nueva=nueva)

    assert resp.status_code == (400 if falla else 200)
    assert puede_ingresar(CLAVE) is falla
    if not falla:
        assert puede_ingresar(nueva)


@pytest.mark.django_db
def test_una_clave_rechazada_no_gasta_el_codigo(api_client, cuenta):
    pedir(api_client)
    codigo = codigo_enviado()

    assert restablecer(api_client, codigo, nueva='corta').status_code == 400
    assert restablecer(api_client, codigo, nueva=NUEVA).status_code == 200


# ── Tiempo ───────────────────────────────────────────────────────────────────
TRAMO = 15 * 60  # el tiempo anunciado en el correo (RECUPERACION_MINUTOS)


@pytest.mark.django_db
def test_el_codigo_sirve_durante_todo_el_tiempo_anunciado_aunque_se_pida_al_final_del_tramo(
        api_client, cuenta, monkeypatch):
    reloj = [TRAMO * 1_000_000 + TRAMO - 1]  # el ultimo segundo de un tramo: el peor caso
    monkeypatch.setattr(recuperacion, '_ahora', lambda: reloj[0])
    pedir(api_client)
    codigo = codigo_enviado()

    reloj[0] += TRAMO - 1  # casi 15 minutos despues

    assert restablecer(api_client, codigo).status_code == 200


@pytest.mark.django_db
def test_el_codigo_dura_a_lo_mas_el_doble_del_tiempo(api_client, cuenta, monkeypatch):
    reloj = [TRAMO * 1_000_000]  # el primer segundo de un tramo: es cuando mas dura
    monkeypatch.setattr(recuperacion, '_ahora', lambda: reloj[0])
    pedir(api_client)
    codigo = codigo_enviado()

    reloj[0] += 2 * TRAMO - 1  # el ultimo segundo en que todavia sirve
    assert recuperacion.codigo_valido(Usuario.objects.get(pk=cuenta.pk), recuperacion.normalizar_codigo(codigo))

    reloj[0] += 1
    assert restablecer(api_client, codigo).status_code == 400
    assert puede_ingresar(CLAVE)


# ── Límites ──────────────────────────────────────────────────────────────────
@pytest.mark.django_db
def test_cinco_codigos_malos_seguidos_frenan_el_paso_incluso_con_el_bueno(api_client, cuenta):
    pedir(api_client)
    codigo = codigo_enviado()

    for _ in range(5):
        assert restablecer(api_client, 'ZZZZ-ZZZZ').status_code == 400
    resp = restablecer(api_client, codigo)

    assert resp.status_code == 429
    assert puede_ingresar(CLAVE)


@pytest.mark.django_db
def test_el_freno_es_por_ip_y_correo_no_deja_afuera_a_los_demas(api_client, cuenta, crear_usuario):
    crear_usuario('otra_persona', password=CLAVE, email='otra@example.cl')
    for _ in range(5):
        restablecer(api_client, 'ZZZZ-ZZZZ')

    # Quien ataca queda frenado con ese correo...
    assert restablecer(api_client, 'ZZZZ-ZZZZ').status_code == 429
    # ...pero la dueña real, desde otra conexión, sigue pudiendo recuperar su cuenta.
    otra_conexion = APIClient(REMOTE_ADDR='10.1.1.1')
    pedir(otra_conexion)
    assert restablecer(otra_conexion, codigo_enviado()).status_code == 200


@pytest.mark.django_db
def test_confirmar_tiene_su_propio_limite_por_hora(api_client, cuenta, monkeypatch):
    monkeypatch.setitem(SimpleRateThrottle.THROTTLE_RATES, 'recuperacion_codigo', '2/hour')

    codigos = [restablecer(api_client, 'ZZZZ-ZZZZ', correo=f'a{i}@example.cl').status_code for i in range(2)]
    tercero = restablecer(api_client, 'ZZZZ-ZZZZ', correo='b@example.cl')

    assert codigos == [400, 400]
    assert tercero.status_code == 429


@pytest.mark.django_db
@pytest.mark.parametrize('cuerpo', [{}, {'email': None, 'codigo': None, 'password_nueva': None},
                                    {'email': ['a@b.cl'], 'codigo': 'ABCD-EFGH', 'password_nueva': 'ClaveNueva9'}])
def test_confirmar_con_datos_raros_no_da_error_500(api_client, cuenta, cuerpo):
    resp = api_client.post(RESTABLECER, cuerpo, format='json')

    assert resp.status_code in (400, 429)


# ── Historial ────────────────────────────────────────────────────────────────
@pytest.mark.django_db
def test_los_pasos_quedan_en_el_historial_sin_guardar_el_codigo_ni_la_clave(api_client, cuenta):
    pedir(api_client)
    codigo = codigo_enviado()
    restablecer(api_client, 'ZZZZ-ZZZZ')
    restablecer(api_client, codigo)
    pedir(api_client, 'nadie@example.cl')

    eventos = list(HistorialEvento.objects.filter(entidad_tipo='USUARIO').order_by('id_evento')
                   .values_list('evento', 'entidad_id', 'detalle', 'usuario'))

    assert [e[0] for e in eventos] == ['RECUPERACION_SOLICITADA', 'RECUPERACION_FALLIDA',
                                       'CLAVE_RECUPERADA', 'RECUPERACION_SOLICITADA']
    assert eventos[0][1] == eventos[1][1] == eventos[2][1] == int(cuenta.pk)
    assert eventos[3][1] == 0  # una cuenta que no existe se anota igual, sin guardar el correo escrito
    assert all(e[3] is None for e in eventos)  # nadie con sesión: no hay autor
    texto = ' '.join(e[2] for e in eventos)
    for secreto in (codigo, codigo.replace('-', ''), NUEVA, CLAVE, 'nadie@example.cl', CORREO):
        assert secreto not in texto


@pytest.mark.django_db
def test_al_frenarse_se_anota_una_sola_pausa(api_client, cuenta):
    for _ in range(8):
        restablecer(api_client, 'ZZZZ-ZZZZ')

    eventos = list(HistorialEvento.objects.filter(entidad_tipo='USUARIO').values_list('evento', flat=True))

    assert eventos.count('RECUPERACION_FALLIDA') == 5
    assert eventos.count('RECUPERACION_PAUSADA') == 1


# ── El código en sí ──────────────────────────────────────────────────────────
@pytest.mark.django_db
def test_cada_cuenta_tiene_su_codigo_y_usa_solo_caracteres_legibles(crear_usuario):
    a = crear_usuario('cuenta_a', email='a@example.cl')
    b = crear_usuario('cuenta_b', email='b@example.cl')

    codigo_a, codigo_b = recuperacion.generar_codigo(a), recuperacion.generar_codigo(b)

    assert codigo_a != codigo_b
    assert len(codigo_a) == recuperacion.LARGO
    assert set(codigo_a + codigo_b) <= set(recuperacion.ALFABETO)
    assert not set('01OILU') & set(recuperacion.ALFABETO)
    assert recuperacion.formatear(codigo_a) == f'{codigo_a[:4]}-{codigo_a[4:]}'
