"""
Quien esta bloqueado no puede trabajar de ninguna forma; solo termina lo que ya venia haciendo.
La fila se prueba en test_fila_bloqueados.py.
"""
from datetime import timedelta
from io import StringIO

import pytest
from django.core.management import call_command
from django.utils import timezone

from taxiasiste.moviles import bloqueo
from taxiasiste.moviles.models import Movil, UbicacionActual
from taxiasiste.socios import cobranza
from taxiasiste.solicitudes.models import Reserva, ReservaEvento, Solicitud


@pytest.fixture
def conductor(crear_usuario, crear_socio, crear_movil):
    """Devuelve (usuario, socio, movil)."""
    contador = {'n': 0}

    def _crear(bloqueado=False, estado='INACTIVO'):
        contador['n'] += 1
        n = contador['n']
        usuario = crear_usuario(f'cond_trab{n}', rol_nombre='Conductor')
        socio = crear_socio(f'3{n:07d}-{n % 10}', usuario=usuario)
        movil = crear_movil(socio, f'TRAB{n:02d}', estado_operativo=estado)
        if bloqueado:
            cobranza.bloquear_por_cuota(socio, 'Plazo vencido sin pago')
        return usuario, socio, movil

    return _crear


def solicitud(movil=None, estado='PENDIENTE'):
    return Solicitud.objects.create(origen='Calle Test 1', destino='Hospital', movil=movil, estado=estado)


def reserva(movil, estado='ASIGNADA', minutos=180):
    return Reserva.objects.create(
        origen='Calle Test 1', fecha_hora_recogida=timezone.now() + timedelta(minutes=minutos),
        duracion_estimada_s=1200, distancia_estimada_m=6000, tarifa_estimada=2000,
        movil=movil, estado=estado,
    )


def con_gps(movil, hace_s=5):
    UbicacionActual.objects.create(
        movil=movil, lat=-33.45, lng=-70.66, actualizado_en=timezone.now() - timedelta(seconds=hace_s))


def estado_de(movil):
    return Movil.objects.get(pk=movil.pk).estado_operativo


def accion(cliente, recurso, objeto, nombre, **datos):
    return cliente.post(f'/api/{recurso}/{int(objeto.pk)}/{nombre}/', datos)


# ------------------------------------------------------------------ conectarse

@pytest.mark.django_db
def test_no_puede_conectarse(autenticar, conductor):
    usuario, _, movil = conductor(bloqueado=True)

    resp = accion(autenticar(usuario), 'moviles', movil, 'conectar')

    assert resp.status_code == 403
    assert 'Tesorero' in resp.data['detail']
    assert estado_de(movil) == 'INACTIVO'


@pytest.mark.django_db
def test_vehiculo_bloqueado_no_se_desbloquea_solo_al_salir_y_volver(autenticar, conductor):
    usuario, _, movil = conductor(estado='BLOQUEADO')
    cliente = autenticar(usuario)

    accion(cliente, 'moviles', movil, 'desconectar')
    resp = accion(cliente, 'moviles', movil, 'conectar')

    assert resp.status_code == 403
    assert 'vehículo' in resp.data['detail']
    assert estado_de(movil) == 'BLOQUEADO'


@pytest.mark.django_db
def test_no_aparece_como_disponible_ni_en_el_mapa(autenticar, crear_usuario, conductor):
    _, _, bloqueado = conductor(bloqueado=True, estado='DISPONIBLE')
    _, _, libre = conductor(estado='DISPONIBLE')
    _, _, terminando = conductor(bloqueado=True, estado='EN_VIAJE')
    for movil in (bloqueado, libre, terminando):
        con_gps(movil)
    cliente = autenticar(crear_usuario('central_mapa', rol_nombre='Central'))

    disponibles = cliente.get('/api/moviles/disponibles/')
    mapa = cliente.get('/api/ubicaciones/')

    assert [m['patente'] for m in disponibles.data] == [libre.patente]
    assert sorted(u['patente'] for u in mapa.data) == sorted([libre.patente, terminando.patente])


# ------------------------------------------------------------------- carreras

@pytest.mark.django_db
def test_central_no_puede_asignarle_un_viaje(autenticar, crear_usuario, conductor):
    _, _, movil = conductor(bloqueado=True)
    pedido = solicitud()
    cliente = autenticar(crear_usuario('central_asigna', rol_nombre='Central'))

    resp = accion(cliente, 'solicitudes', pedido, 'cambiar_estado', estado='ASIGNADO', movil=int(movil.pk))

    assert resp.status_code == 409
    assert 'bloqueado' in resp.data['detail']
    pedido.refresh_from_db()
    assert pedido.estado == 'PENDIENTE' and pedido.movil_id is None


@pytest.mark.django_db
def test_no_puede_ver_ni_tomar_viajes_pendientes(autenticar, conductor):
    usuario, _, movil = conductor(bloqueado=True)
    pedido = solicitud()
    cliente = autenticar(usuario)

    for url in ('/api/solicitudes/pendientes/', '/api/solicitudes/pendientes_con_distancia/?lat=-33.4&lng=-70.7'):
        resp = cliente.get(url)
        assert resp.status_code == 403 and 'Tesorero' in resp.data['detail']
    resp = accion(cliente, 'solicitudes', pedido, 'cambiar_estado', estado='ASIGNADO', movil=int(movil.pk))
    assert resp.status_code == 409 and 'Tesorero' in resp.data['detail']


@pytest.mark.django_db
def test_el_viaje_que_ya_llevaba_lo_termina_y_queda_fuera_de_servicio(autenticar, conductor):
    usuario, socio, movil = conductor(estado='EN_SERVICIO')
    viaje = solicitud(movil, 'ASIGNADO')
    cobranza.bloquear_por_cuota(socio, 'Plazo vencido sin pago')
    cliente = autenticar(usuario)

    assert accion(cliente, 'solicitudes', viaje, 'cambiar_estado', estado='EN_CURSO').status_code == 200
    assert accion(cliente, 'solicitudes', viaje, 'cambiar_estado', estado='COMPLETADO').status_code == 200
    assert estado_de(movil) == 'INACTIVO'


# ------------------------------------------------------------------- reservas

@pytest.mark.django_db
def test_sus_reservas_futuras_vuelven_a_quedar_libres(conductor):
    _, socio, movil = conductor()
    futura = reserva(movil)
    en_camino = reserva(movil, 'EN_CAMINO', minutos=20)
    cobranza.bloquear_por_cuota(socio, 'Plazo vencido sin pago')

    _, liberadas = bloqueo.sacar_de_servicio()

    assert liberadas == 1
    futura.refresh_from_db()
    en_camino.refresh_from_db()
    assert futura.estado == 'PROGRAMADA' and futura.movil_id is None
    assert en_camino.estado == 'EN_CAMINO'
    assert ReservaEvento.objects.filter(reserva=futura, tipo='LIBERADA_POR_BLOQUEO').exists()


@pytest.mark.django_db
def test_la_reserva_que_va_en_camino_la_ve_y_la_termina(autenticar, conductor):
    usuario, socio, movil = conductor(estado='EN_SERVICIO')
    en_camino = reserva(movil, 'EN_CAMINO', minutos=5)
    cobranza.bloquear_por_cuota(socio, 'Plazo vencido sin pago')
    cliente = autenticar(usuario)

    assert [r['folio'] for r in cliente.get('/api/reservas/mias/').data] == [en_camino.folio]
    assert accion(cliente, 'reservas', en_camino, 'completar').status_code == 200
    assert estado_de(movil) == 'INACTIVO'


@pytest.mark.django_db
def test_no_puede_salir_a_una_reserva_ni_tomar_otra(autenticar, conductor):
    usuario, _, movil = conductor(bloqueado=True)
    suya = reserva(movil, minutos=20)
    libre = reserva(None, 'PROGRAMADA', minutos=300)
    cliente = autenticar(usuario)

    for objeto, nombre in ((suya, 'en_camino'), (libre, 'tomar')):
        resp = accion(cliente, 'reservas', objeto, nombre)
        assert resp.status_code == 403 and 'Tesorero' in resp.data['detail']
    item = cliente.get('/api/reservas/disponibles/').data[0]
    assert item['puede_tomar'] is False and 'Tesorero' in item['motivo_bloqueo']


# ------------------------------------------------------- al volver a estar al dia

@pytest.mark.django_db
@pytest.mark.parametrize('gps_hace_s, esperado', [(5, 'DISPONIBLE'), (600, 'INACTIVO')])
def test_al_pagar_queda_disponible_solo_si_su_app_sigue_abierta(conductor, gps_hace_s, esperado):
    _, socio, movil = conductor(bloqueado=True)
    con_gps(movil, hace_s=gps_hace_s)

    cobranza.desbloquear_si_al_dia(socio)

    assert estado_de(movil) == esperado


@pytest.mark.django_db
def test_el_desbloqueo_manual_tambien_lo_deja_disponible(autenticar, crear_usuario, conductor):
    _, socio, movil = conductor(bloqueado=True)
    con_gps(movil)
    admin = crear_usuario('admin_desbloquea', rol_nombre='Administrador')

    resp = accion(autenticar(admin), 'socios', socio, 'desbloquear')

    assert resp.status_code == 200
    assert estado_de(movil) == 'DISPONIBLE'


@pytest.mark.django_db
def test_el_temporizador_aplica_el_bloqueo_a_lo_que_ya_estaba(conductor):
    _, socio, movil = conductor(estado='DISPONIBLE')
    reserva(movil)
    cobranza.bloquear_por_cuota(socio, 'Plazo vencido sin pago')
    salida = StringIO()

    call_command('retirar_inactivos_fila', stdout=salida)

    assert estado_de(movil) == 'INACTIVO'
    assert '1 reserva(s) liberada(s)' in salida.getvalue()
