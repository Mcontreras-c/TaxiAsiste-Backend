"""OWASP tanda 2: telefono y posicion de los moviles solo a quien los necesita; documentos solo con sesion."""
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import Resolver404, resolve
from django.utils import timezone

from taxiasiste.moviles.models import FilaBase, UbicacionActual

PDF = b'%PDF-1.4 acta de prueba'


@pytest.fixture
def flota(crear_usuario, crear_socio, crear_movil):
    """Dos moviles con posicion y telefono: el del conductor que mira y uno ajeno."""
    def _armar(socio, patente):
        socio.telefono = '+56900000000'
        socio.save(update_fields=['telefono'])
        movil = crear_movil(socio, patente)
        UbicacionActual.objects.create(movil=movil, lat=-33.45, lng=-70.66, actualizado_en=timezone.now())
        return movil

    conductor = crear_usuario('conductorFlota', rol_nombre='Conductor')
    propio = _armar(crear_socio('11111111-1', nombre='Ana', apellido='Propia', usuario=conductor), 'PROP11')
    ajeno = _armar(crear_socio('22222222-2', nombre='Luis', apellido='Ajeno'), 'AJEN22')
    return conductor, propio, ajeno


def fila_de(respuesta, movil):
    filas = respuesta.data if isinstance(respuesta.data, list) else [respuesta.data]
    return next(f for f in filas if int(f['id_movil']) == int(movil.id_movil))


@pytest.mark.django_db
@pytest.mark.parametrize('rol, ve_telefono, ve_posicion, ve_rut', [
    ('Administrador', True, True, True),
    ('Central', True, True, True),
    ('Tesorero', True, False, True),
    ('Secretario', True, False, True),
    ('Paletero', False, False, False),
    ('Conductor', False, False, False),
])
def test_lista_de_moviles_segun_el_rol(autenticar, crear_usuario, flota, rol, ve_telefono, ve_posicion, ve_rut):
    _, _, ajeno = flota
    client = autenticar(crear_usuario(f'mira{rol}', rol_nombre=rol))

    for url in ('/api/moviles/', '/api/moviles/disponibles/', f'/api/moviles/{int(ajeno.id_movil)}/'):
        resp = client.get(url)
        assert resp.status_code == 200, url
        fila = fila_de(resp, ajeno)
        assert bool(fila['socio_telefono']) is ve_telefono, url
        assert (fila['lat'] is not None and fila['lng'] is not None) is ve_posicion, url
        assert ('22222222' in fila['socio_nombre'].replace('.', '')) is ve_rut, url


@pytest.mark.django_db
def test_el_conductor_recibe_lo_suyo_completo(autenticar, flota):
    conductor, propio, _ = flota
    client = autenticar(conductor)

    for fila in (fila_de(client.get('/api/moviles/'), propio),
                 client.post(f'/api/moviles/{int(propio.id_movil)}/conectar/').data,
                 client.get('/api/usuarios/perfil_conductor/').data['movil']):
        assert fila['socio_telefono'] == '+56900000000'
        assert fila['lat'] is not None


@pytest.mark.django_db
@pytest.mark.parametrize('rol, codigo', [
    ('Administrador', 200), ('Central', 200), ('Conductor', 200),
    ('Paletero', 403), ('Tesorero', 403), ('Secretario', 403),
])
def test_el_mapa_de_la_flota_segun_el_rol(autenticar, crear_usuario, flota, rol, codigo):
    client = autenticar(crear_usuario(f'mapa{rol}', rol_nombre=rol))

    assert client.get('/api/ubicaciones/').status_code == codigo


@pytest.mark.django_db
def test_llamar_en_la_fila_no_entrega_el_rut_al_paletero(autenticar, crear_usuario, flota):
    _, _, ajeno = flota
    entrada = FilaBase.objects.create(movil=ajeno, posicion=1, fecha_ingreso=timezone.now(), estado='EN_ESPERA')
    client = autenticar(crear_usuario('paleteroLlama', rol_nombre='Paletero'))

    resp = client.post(f'/api/fila-base/{int(entrada.id_fila)}/llamar/')

    assert resp.status_code == 200, resp.data
    assert resp.data['socio_nombre'] == 'Luis Ajeno'


# ── Documentos ───────────────────────────────────────────────────────────────
@pytest.fixture
def documento(autenticar, crear_usuario, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    secretaria = crear_usuario('secreDocs', rol_nombre='Secretario')
    resp = autenticar(secretaria).post(
        '/api/documentos-agenda/', {'nombre': 'Acta', 'archivo': SimpleUploadedFile('acta.pdf', PDF)},
        format='multipart')
    assert resp.status_code == 201, resp.data
    return secretaria, resp.data


@pytest.mark.django_db
def test_el_documento_no_trae_enlace_y_se_descarga_con_sesion(autenticar, documento, api_client):
    secretaria, creado = documento
    client = autenticar(secretaria)
    url = f"/api/documentos-agenda/{int(creado['id_documento'])}/descargar/"

    listado = client.get('/api/documentos-agenda/').data
    assert 'archivo' not in listado[0] and 'archivo' not in creado
    assert listado[0]['nombre_archivo'].endswith('.pdf')

    resp = client.get(url)
    assert resp.status_code == 200
    assert b''.join(resp.streaming_content) == PDF
    assert resp['Content-Disposition'].startswith('attachment')
    assert 'no-store' in resp['Cache-Control']

    api_client.credentials()
    assert api_client.get(url).status_code == 401


@pytest.mark.django_db
@pytest.mark.parametrize('rol', ['Central', 'Tesorero', 'Conductor', 'Paletero'])
def test_los_otros_roles_no_descargan_documentos(autenticar, crear_usuario, documento, rol):
    _, creado = documento
    client = autenticar(crear_usuario(f'ajeno{rol}', rol_nombre=rol))

    assert client.get(f"/api/documentos-agenda/{int(creado['id_documento'])}/descargar/").status_code == 403


@pytest.mark.django_db
def test_si_el_archivo_ya_no_esta_se_dice_con_claridad(autenticar, documento, tmp_path):
    secretaria, creado = documento
    (tmp_path / 'documentos_agenda' / creado['nombre_archivo']).unlink()

    resp = autenticar(secretaria).get(f"/api/documentos-agenda/{int(creado['id_documento'])}/descargar/")

    assert resp.status_code == 404


def test_la_carpeta_media_no_se_publica():
    with pytest.raises(Resolver404):
        resolve('/media/documentos_agenda/acta.pdf')
