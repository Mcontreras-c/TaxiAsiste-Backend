"""Teléfono del pasajero: celular (+569) o fijo de Santiago (+562). Socios y usuarios siguen con celular."""
import datetime

import pytest
from rest_framework import serializers

from taxiasiste.solicitudes.models import Pasajero
from taxiasiste.utils import campos


@pytest.fixture
def central(crear_usuario):
    return crear_usuario('central_tel', rol_nombre='Central')


@pytest.fixture
def cliente(db):
    return Pasajero.objects.create(rut='11111111-1', nombre='Rosa', apellido='Fuentes', telefono='+56956781234',
                                   fecha_registro=datetime.date.today())


# ------------------------------------------------------------------- la regla
@pytest.mark.parametrize('escrito, guardado', [
    ('+56 2 2123 4567', '+56221234567'),   # fijo de Santiago
    ('221234567', '+56221234567'),
    ('(2) 2123-4567', '+56221234567'),
    ('+56912345678', '+56912345678'),      # celular
    ('56 9 8765 4321', '+56987654321'),
    ('987654321', '+56987654321'),
])
def test_acepta_celular_y_fijo_de_santiago(escrito, guardado):
    assert campos.telefono_pasajero(escrito) == guardado


@pytest.mark.parametrize('escrito', ['', None, '+56', '+569', '+562', ' +562 '])
def test_vacio_o_solo_el_prefijo_es_sin_telefono(escrito):
    assert campos.telefono_pasajero(escrito) is None


@pytest.mark.parametrize('escrito', [
    '+56322123456',          # fijo de otra región (32 = Valparaíso)
    '22123456',              # sin el código de área
    '+56 5 1234 5678',       # no empieza con 2 ni 9
    '+5491122334455',        # otro país
    '+569123',               # incompleto
    '+5622123456789',        # de más
    '12345',
    '<b>221234567</b>',
    "' OR '1'='1",
])
def test_rechaza_lo_que_no_es_celular_ni_fijo_de_santiago(escrito):
    with pytest.raises(serializers.ValidationError):
        campos.telefono_pasajero(escrito)


def test_el_mensaje_explica_las_dos_formas_validas():
    with pytest.raises(serializers.ValidationError) as error:
        campos.telefono_pasajero('+56322123456')
    texto = str(error.value.detail[0])
    assert '+569' in texto and '+562' in texto


def test_socios_y_usuarios_siguen_solo_con_celular():
    """A ellos se les escribe por WhatsApp: un fijo no sirve."""
    with pytest.raises(serializers.ValidationError):
        campos.telefono_chile('+56221234567')
    assert campos.telefono_chile('912345678') == '+56912345678'


# ------------------------------------------------------------------ por la API
def test_central_guarda_un_fijo_de_santiago(autenticar, central, cliente):
    resp = autenticar(central).patch(f'/api/pasajeros/{int(cliente.pk)}/', {'telefono': '+56 2 2123 4567'},
                                     format='json')
    assert resp.status_code == 200
    cliente.refresh_from_db()
    assert cliente.telefono == '+56221234567'


def test_central_sigue_guardando_celulares(autenticar, central, cliente):
    resp = autenticar(central).patch(f'/api/pasajeros/{int(cliente.pk)}/', {'telefono': '987654321'}, format='json')
    assert resp.status_code == 200
    cliente.refresh_from_db()
    assert cliente.telefono == '+56987654321'


@pytest.mark.parametrize('invalido', ['+56322123456', '22123456', '+56 5 1234 5678', '+569123'])
def test_la_api_rechaza_otros_telefonos_y_no_cambia_el_guardado(autenticar, central, cliente, invalido):
    resp = autenticar(central).patch(f'/api/pasajeros/{int(cliente.pk)}/', {'telefono': invalido}, format='json')
    assert resp.status_code == 400
    assert 'telefono' in resp.data
    cliente.refresh_from_db()
    assert cliente.telefono == '+56956781234'


def test_central_crea_un_pasajero_con_telefono_fijo(autenticar, central):
    resp = autenticar(central).post(
        '/api/pasajeros/',
        {'rut': '12.345.678-5', 'nombre': 'Ana', 'apellido': 'Soto', 'telefono': '+56 2 2123 4567',
         'fecha_registro': datetime.date.today().isoformat()},  # la web lo manda igual
        format='json',
    )
    assert resp.status_code == 201, resp.data
    assert Pasajero.objects.get(rut='123456785').telefono == '+56221234567'
