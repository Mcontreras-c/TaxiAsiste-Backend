"""Gestion de clientes (pasajeros) por el administrador y edicion por Central."""
import datetime

import pytest

from taxiasiste.reportes.models import HistorialEvento
from taxiasiste.solicitudes.models import Pasajero, Reserva, Solicitud


@pytest.fixture
def admin(crear_usuario):
    return crear_usuario('admin_t', rol_nombre='Administrador')


@pytest.fixture
def central(crear_usuario):
    return crear_usuario('central_t', rol_nombre='Central')


@pytest.fixture
def conductor_u(crear_usuario):
    return crear_usuario('cond_t', rol_nombre='Conductor')


@pytest.fixture
def cliente(db):
    return Pasajero.objects.create(rut='11111111-1', nombre='Rosa', apellido='Fuentes', telefono='956781234',
                                   fecha_registro=datetime.date.today())


def _eventos(pasajero, evento):
    return HistorialEvento.objects.filter(entidad_tipo='PASAJERO', entidad_id=int(pasajero.pk), evento=evento)


# ------------------------------------------------------------------ permisos

def test_un_conductor_no_puede_ver_ni_editar_pasajeros(autenticar, conductor_u, cliente):
    api = autenticar(conductor_u)
    assert api.get('/api/pasajeros/').status_code == 403
    assert api.patch(f'/api/pasajeros/{int(cliente.pk)}/', {'nombre': 'X'}, format='json').status_code == 403


def test_central_puede_listar_y_editar_pero_no_administrar(autenticar, central, cliente):
    api = autenticar(central)
    assert api.get('/api/pasajeros/').status_code == 200
    assert api.patch(f'/api/pasajeros/{int(cliente.pk)}/', {'telefono': '911112222'}, format='json').status_code == 200
    for ruta in ('administracion/', f'{int(cliente.pk)}/bloquear/', f'{int(cliente.pk)}/dar_de_baja/',
                 f'{int(cliente.pk)}/reactivar/'):
        resp = api.get(f'/api/pasajeros/{ruta}') if ruta == 'administracion/' else api.post(f'/api/pasajeros/{ruta}')
        assert resp.status_code == 403, ruta
    assert api.delete(f'/api/pasajeros/{int(cliente.pk)}/').status_code == 403


# ------------------------------------------------------------------- edicion

def test_editar_al_pasajero_queda_en_el_historial(autenticar, admin, cliente):
    resp = autenticar(admin).patch(f'/api/pasajeros/{int(cliente.pk)}/',
                                   {'nombre': 'Rosa María', 'telefono': '900000000'}, format='json')
    assert resp.status_code == 200
    cliente.refresh_from_db()
    assert (cliente.nombre, cliente.telefono) == ('Rosa María', '+56900000000')
    ev = _eventos(cliente, 'EDITADO').get()
    assert 'nombre' in ev.detalle and 'telefono' in ev.detalle


def test_central_cambia_telefono_y_domicilio(autenticar, central, cliente):
    resp = autenticar(central).patch(f'/api/pasajeros/{int(cliente.pk)}/',
                                     {'telefono': '900000000', 'direccion_frecuente': 'Calle Dos 20'}, format='json')
    assert resp.status_code == 200
    cliente.refresh_from_db()
    assert (cliente.telefono, cliente.direccion_frecuente) == ('+56900000000', 'Calle Dos 20')


@pytest.mark.parametrize('campo, valor', [
    ('nombre', 'Otra'), ('apellido', 'Persona'), ('rut', '99999999-9'), ('activo', 0),
    ('fecha_registro', datetime.date(2020, 1, 1)),
])
def test_central_solo_puede_cambiar_telefono_y_domicilio(autenticar, central, cliente, campo, valor):
    original = getattr(cliente, campo)
    resp = autenticar(central).patch(f'/api/pasajeros/{int(cliente.pk)}/',
                                     {campo: valor, 'telefono': '900000000'}, format='json')
    assert resp.status_code == 403
    assert 'administrador' in resp.data['detail']
    cliente.refresh_from_db()
    # No se guarda nada, tampoco el telefono que venia en la misma peticion.
    assert (getattr(cliente, campo), cliente.telefono) == (original, '956781234')


def test_el_administrador_edita_la_ficha_completa(autenticar, admin, cliente):
    resp = autenticar(admin).patch(f'/api/pasajeros/{int(cliente.pk)}/', {
        'nombre': 'Ana', 'apellido': 'Rojas', 'telefono': '900000000', 'direccion_frecuente': 'Calle Dos 20',
    }, format='json')
    assert resp.status_code == 200
    cliente.refresh_from_db()
    assert (cliente.nombre, cliente.apellido, cliente.telefono, cliente.direccion_frecuente) == (
        'Ana', 'Rojas', '+56900000000', 'Calle Dos 20')


def test_central_puede_reenviar_el_nombre_sin_cambiarlo(autenticar, central, cliente):
    resp = autenticar(central).patch(f'/api/pasajeros/{int(cliente.pk)}/',
                                     {'nombre': 'Rosa', 'apellido': 'Fuentes', 'telefono': '900000000'}, format='json')
    assert resp.status_code == 200


# ------------------------------------------------------------ administracion

def test_administracion_lista_todos_incluidos_los_de_baja_y_cuenta_viajes(autenticar, admin, cliente):
    baja = Pasajero.objects.create(rut='22222222-2', nombre='Luis', apellido='Soto', activo=0,
                                   fecha_registro=datetime.date.today())
    Solicitud.objects.create(pasajero=cliente, origen='Av. Mapocho 6990', estado='COMPLETADO', canal_entrada='TELEFONO')
    api = autenticar(admin)
    datos = {d['rut']: d for d in api.get('/api/pasajeros/administracion/').data}
    assert set(datos) == {'11111111-1', '22222222-2'}
    assert datos['11111111-1']['solicitudes'] == 1 and datos['11111111-1']['reservas'] == 0
    assert datos['22222222-2']['activo'] == 0
    assert [d['rut'] for d in api.get('/api/pasajeros/administracion/?estado=baja').data] == [baja.rut]
    assert [d['rut'] for d in api.get('/api/pasajeros/administracion/?q=fuentes').data] == ['11111111-1']
    # el listado normal (el que usa Central para buscar por RUT) sigue ocultando las bajas
    assert [d['rut'] for d in api.get('/api/pasajeros/').data] == ['11111111-1']


# ------------------------------------------------------------- bloqueo y baja

def test_bloquear_y_levantar_bloqueo(autenticar, admin, cliente):
    api = autenticar(admin)
    resp = api.post(f'/api/pasajeros/{int(cliente.pk)}/bloquear/', {'motivo': 'Insultos a un conductor'}, format='json')
    assert resp.status_code == 200 and resp.data['bloqueado_domicilio'] == 1
    assert 'Insultos' in _eventos(cliente, 'BLOQUEADO').get().detalle
    assert [d['rut'] for d in api.get('/api/pasajeros/administracion/?estado=bloqueados').data] == [cliente.rut]
    api.post(f'/api/pasajeros/{int(cliente.pk)}/levantar_bloqueo/')
    cliente.refresh_from_db()
    assert cliente.bloqueado_domicilio == 0 and cliente.incumplimientos == 0


def test_baja_logica_y_reactivar(autenticar, admin, cliente):
    api = autenticar(admin)
    resp = api.post(f'/api/pasajeros/{int(cliente.pk)}/dar_de_baja/')
    assert resp.status_code == 200 and resp.data['activo'] == 0
    assert Pasajero.objects.filter(pk=cliente.pk).exists()           # no se borra la fila
    assert api.get('/api/pasajeros/').data == []                    # ya no sale al buscar
    assert _eventos(cliente, 'BAJA').count() == 1
    assert api.post(f'/api/pasajeros/{int(cliente.pk)}/reactivar/').data['activo'] == 1
    assert [d['rut'] for d in api.get('/api/pasajeros/').data] == [cliente.rut]


def test_delete_es_una_baja_logica(autenticar, admin, cliente):
    assert autenticar(admin).delete(f'/api/pasajeros/{int(cliente.pk)}/').status_code == 204
    cliente.refresh_from_db()
    assert cliente.activo == 0


def test_no_se_da_de_baja_con_una_solicitud_vigente(autenticar, admin, cliente):
    Solicitud.objects.create(pasajero=cliente, origen='Av. Mapocho 6990', estado='PENDIENTE', canal_entrada='TELEFONO')
    api = autenticar(admin)
    resp = api.post(f'/api/pasajeros/{int(cliente.pk)}/dar_de_baja/')
    assert resp.status_code == 409 and 'vigentes' in resp.data['detail']
    cliente.refresh_from_db()
    assert cliente.activo == 1


def test_no_se_da_de_baja_con_una_reserva_vigente(autenticar, admin, cliente):
    from django.utils import timezone
    Reserva.objects.create(pasajero=cliente, origen='Av. Mapocho 6990', fecha_hora_recogida=timezone.now(),
                           duracion_estimada_s=900, distancia_estimada_m=4000, tarifa_estimada=5000, estado='PROGRAMADA')
    resp = autenticar(admin).post(f'/api/pasajeros/{int(cliente.pk)}/dar_de_baja/')
    assert resp.status_code == 409
