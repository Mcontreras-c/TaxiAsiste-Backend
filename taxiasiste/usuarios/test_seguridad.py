"""Reglas de campos, permisos por rol y protecciones contra abuso."""
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework import serializers
from rest_framework.throttling import SimpleRateThrottle

from taxiasiste.utils import campos

INYECCIONES = ["' OR '1'='1", '1; DROP TABLE "SOCIOS"; --', '<script>alert(1)</script>', '" UNION SELECT * FROM x --']


# ── Reglas de campos ─────────────────────────────────────────────────────────
@pytest.mark.parametrize('regla, entrada, esperado', [
    (campos.rut, '12.345.678-5', '123456785'),
    (campos.rut, '12345678-5', '123456785'),
    (campos.telefono_chile, '912345678', '+56912345678'),
    (campos.telefono_chile, '+56 9 1234 5678', '+56912345678'),
    (campos.telefono_chile, '+569', None),
    (campos.nombre_persona, "María O'Higgins-Núñez", "María O'Higgins-Núñez"),
    (campos.direccion, 'Av. Pajaritos #3000, Depto 4°', 'Av. Pajaritos #3000, Depto 4°'),
    (campos.patente, 'abcd-12', 'ABCD12'),
    (campos.texto_libre, '¿Llega a las 10:30? (2° piso) - $5.000!', '¿Llega a las 10:30? (2° piso) - $5.000!'),
    (campos.password_nueva, 'Cl4ve!@#segura', 'Cl4ve!@#segura'),
    (campos.email, 'persona.1+x@correo.cl', 'persona.1+x@correo.cl'),
    (campos.monto, '5000.00', 5000),
    (campos.monto, Decimal('7500.00'), 7500),
])
def test_valores_validos_se_normalizan(regla, entrada, esperado):
    assert regla(entrada) == esperado


@pytest.mark.parametrize('regla, entrada', [
    (campos.rut, '12345678-9'),
    (campos.rut, "' OR 1=1"),
    (campos.telefono_chile, '+5491122334455'),
    (campos.telefono_chile, '12345'),
    (campos.nombre_persona, 'Juan2'),
    (campos.nombre_persona, '<b>Juan</b>'),
    (campos.direccion, 'Calle 1; DROP TABLE x'),
    (campos.texto_libre, '<img src=x>'),
    (campos.texto_libre, 'a\x00b'),
    (campos.username, "admin' --"),
    (campos.password_nueva, 'abc123'),
    (campos.password_nueva, 'abcdefghij'),
    (campos.password_nueva, 'a1' * 40),
    (campos.monto, '-5'),
    (campos.monto, '1e9'),
    (campos.monto, True),
    (campos.patente, 'A1'),
    (campos.texto_libre, 'x; DROP TABLE y'),
    (campos.texto_libre, 'a = "b"'),
    (campos.password_nueva, 'Clave 1234'),
    (campos.password_nueva, "Clave1234'"),
    (campos.email, "a'b@correo.cl"),
    (campos.email, 'a@@correo.cl'),
    (campos.nombre_persona, '-Juan'),
])
def test_valores_invalidos_se_rechazan(regla, entrada):
    with pytest.raises(serializers.ValidationError):
        regla(entrada)


@pytest.mark.django_db
def test_el_rut_se_guarda_sin_guion_y_no_se_repite_en_otro_formato(autenticar, crear_usuario):
    from taxiasiste.solicitudes.models import Pasajero

    client = autenticar(crear_usuario('central1', rol_nombre='Central'))
    datos = {'rut': '12.345.678-5', 'nombre': 'Rosa', 'apellido': 'Fuentes', 'telefono': '912345678',
             'fecha_registro': '2026-01-01'}

    assert client.post('/api/pasajeros/', datos, format='json').status_code == 201
    pasajero = Pasajero.objects.get()
    assert (pasajero.rut, pasajero.telefono) == ('123456785', '+56912345678')

    repetido = client.post('/api/pasajeros/', {**datos, 'rut': '123456785'}, format='json')
    assert repetido.status_code == 400
    # Se encuentra escrito de cualquiera de las dos formas.
    for buscado in ('12345678-5', '123456785'):
        assert len(client.get('/api/pasajeros/buscar_rut/', {'rut': buscado}).data) == 1


@pytest.mark.django_db
def test_una_clave_nueva_con_signos_no_permitidos_responde_400(autenticar, crear_usuario):
    client = autenticar(crear_usuario('cambia', password='Clave1234'))

    resp = client.post('/api/usuarios/cambiar_password/',
                       {'password_actual': 'Clave1234', 'password_nueva': 'Clave 1234;'}, format='json')

    assert resp.status_code == 400, resp.data
    assert 'signos' in resp.data['detail']


# ── Inyección ────────────────────────────────────────────────────────────────
@pytest.mark.django_db
@pytest.mark.parametrize('texto', INYECCIONES)
def test_el_ingreso_no_cae_con_texto_de_inyeccion(api_client, crear_usuario, texto):
    crear_usuario('admin', password='Clave1234', rol_nombre='Administrador')

    for datos in ({'username': texto, 'password': 'x'}, {'username': 'admin', 'password': texto}):
        resp = api_client.post('/api/login/', datos, format='json')
        assert resp.status_code in (400, 401)
        assert 'access' not in resp.data


@pytest.mark.django_db
@pytest.mark.parametrize('texto', INYECCIONES)
def test_las_busquedas_tratan_la_inyeccion_como_texto(autenticar, crear_usuario, texto):
    from taxiasiste.solicitudes.models import Pasajero

    Pasajero.objects.create(rut='123456785', nombre='Rosa', apellido='Fuentes', fecha_registro='2026-01-01')
    client = autenticar(crear_usuario('admin2', rol_nombre='Administrador'))

    resp = client.get('/api/pasajeros/buscar_rut/', {'rut': texto})

    assert resp.status_code in (200, 400)
    if resp.status_code == 200:
        assert resp.data == []
    assert Pasajero.objects.count() == 1


@pytest.mark.django_db
def test_bytes_nulos_y_cuerpos_que_no_son_objeto_se_rechazan(api_client, autenticar, crear_usuario):
    assert api_client.get('/api/ping/?a=%00').status_code == 400
    assert api_client.post('/api/login/', ['admin'], format='json').status_code == 400
    assert api_client.post('/api/login/', {'username': ['a'], 'password': {'b': 1}}, format='json').status_code in (400, 401)


@pytest.mark.django_db
def test_montos_negativos_o_raros_no_entran_a_tesoreria(autenticar, crear_usuario):
    client = autenticar(crear_usuario('tesorero1', rol_nombre='Tesorero'))
    base = {'tipo': 'EGRESO', 'categoria': 'OTRO', 'descripcion': 'Arriendo', 'fecha': '2026-01-05'}

    for monto in (-5000, 0, '10.5', 10**12):
        assert client.post('/api/tesoreria/', {**base, 'monto': monto}, format='json').status_code == 400, monto
    resp = client.post('/api/tesoreria/', {**base, 'monto': 5000}, format='json')
    assert resp.status_code == 201, resp.data


# ── Permisos por rol ─────────────────────────────────────────────────────────
ROLES = ['Administrador', 'Central', 'Tesorero', 'Secretario', 'Conductor', 'Paletero']


@pytest.mark.django_db
@pytest.mark.parametrize('metodo, url, permitidos', [
    ('get', '/api/usuarios/', {'Administrador'}),
    ('get', '/api/roles/', {'Administrador'}),
    ('get', '/api/socios/', {'Administrador', 'Tesorero', 'Secretario'}),
    ('post', '/api/socios/999999/bloquear/', {'Administrador', 'Tesorero', 'Secretario'}),
    ('get', '/api/tesoreria/', {'Administrador', 'Tesorero'}),
    ('post', '/api/tesoreria/', {'Administrador', 'Tesorero'}),
    ('delete', '/api/tesoreria/999999/', {'Administrador'}),
    ('post', '/api/reportes/cerrar_semana/', {'Administrador', 'Tesorero'}),
    ('post', '/api/reportes/cerrar_periodo/', {'Administrador', 'Tesorero'}),
    ('get', '/api/reportes/dashboard/', {'Administrador', 'Central', 'Tesorero', 'Secretario'}),
    ('post', '/api/moviles/', {'Administrador'}),
    ('delete', '/api/solicitudes/999999/', {'Administrador'}),
    ('post', '/api/eventos-agenda/', {'Administrador', 'Secretario'}),
])
def test_cada_rol_llega_solo_a_lo_suyo(autenticar, crear_usuario, metodo, url, permitidos):
    for numero, rol in enumerate(ROLES):
        client = autenticar(crear_usuario(f'rol{numero}', rol_nombre=rol))

        codigo = getattr(client, metodo)(url, {}, format='json').status_code

        assert (codigo != 403) == (rol in permitidos), f'{rol} {metodo.upper()} {url} -> {codigo}'


# ── Abuso ────────────────────────────────────────────────────────────────────
@pytest.mark.django_db
def test_cinco_claves_erroneas_pausan_el_ingreso(api_client, crear_usuario):
    crear_usuario('victima', password='Clave1234')
    for _ in range(5):
        assert api_client.post('/api/login/', {'username': 'victima', 'password': 'mala'}).status_code == 401

    resp = api_client.post('/api/login/', {'username': 'victima', 'password': 'Clave1234'})

    assert resp.status_code == 429
    assert 'Demasiados intentos' in resp.data['detail']
    # El bloqueo es por usuario: no deja afuera a los demás.
    crear_usuario('otro', password='Clave1234')
    assert api_client.post('/api/login/', {'username': 'otro', 'password': 'Clave1234'}).status_code == 200


@pytest.mark.django_db
def test_la_recuperacion_de_clave_tiene_limite_y_avisa_en_espanol(api_client, monkeypatch):
    monkeypatch.setitem(SimpleRateThrottle.THROTTLE_RATES, 'recuperacion', '2/hour')

    codigos = [api_client.post('/api/usuarios/olvide_password/', {'email': 'a@b.cl'}).status_code for _ in range(2)]
    tercero = api_client.post('/api/usuarios/olvide_password/', {'email': 'a@b.cl'})

    assert codigos == [200, 200]
    assert tercero.status_code == 429
    assert tercero.data == {'detail': 'Demasiadas solicitudes seguidas. Espera un momento.'}


@pytest.mark.django_db
@pytest.mark.parametrize('sale', [True, False])
def test_olvide_mi_clave_solo_la_cambia_si_el_correo_sale(api_client, crear_usuario, monkeypatch, sale):
    usuario = crear_usuario('olvidadizo', email='olvido@example.cl', estado='ACTIVO')
    anterior = usuario.password_hash
    monkeypatch.setattr('taxiasiste.usuarios.views.enviar_clave_temporal', lambda u, clave: sale)

    resp = api_client.post('/api/usuarios/olvide_password/', {'email': 'olvido@example.cl'})

    usuario.refresh_from_db()
    assert resp.status_code == 200
    assert (usuario.password_hash != anterior) is sale


# ── Archivos ─────────────────────────────────────────────────────────────────
@pytest.mark.django_db
@pytest.mark.parametrize('nombre, contenido, codigo', [
    ('acta.pdf', b'%PDF-1.4 contenido', 201),
    ('virus.exe', b'MZ contenido', 400),
    ('pagina.html', b'<script>alert(1)</script>', 400),
    ('disfrazado.pdf', b'<script>alert(1)</script>', 400),
])
def test_la_agenda_solo_guarda_documentos_permitidos(autenticar, crear_usuario, settings, tmp_path,
                                                    nombre, contenido, codigo):
    settings.MEDIA_ROOT = tmp_path
    client = autenticar(crear_usuario('secre1', rol_nombre='Secretario'))

    resp = client.post('/api/documentos-agenda/',
                       {'nombre': 'Acta', 'archivo': SimpleUploadedFile(nombre, contenido)}, format='multipart')

    assert resp.status_code == codigo, resp.data
