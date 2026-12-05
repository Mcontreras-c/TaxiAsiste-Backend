"""Borrados que fallaban: una cuota con movimiento de caja y el archivo de un documento eliminado."""
from datetime import date

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from taxiasiste.reportes.models import HistorialEvento
from taxiasiste.socios.models import Cuota, TesoreriaMovimiento


# ── Cuotas ───────────────────────────────────────────────────────────────────
@pytest.fixture
def cuota(crear_socio):
    return Cuota.objects.create(socio=crear_socio('11111111-1'), periodo=date(2026, 3, 2), monto=1000,
                                fecha_vencimiento=date(2026, 3, 8))


@pytest.mark.django_db
def test_una_cuota_con_pago_en_caja_no_se_borra_y_se_explica(autenticar, crear_usuario, cuota):
    client = autenticar(crear_usuario('tesoreroBorra', rol_nombre='Tesorero'))
    pk = int(cuota.id_cuota)
    assert client.post('/api/tesoreria/registrar_pago_cuota/', {'id_cuota': pk}, format='json').status_code == 200

    resp = client.delete(f'/api/cuotas/{pk}/')

    assert resp.status_code == 409
    assert 'movimiento de caja' in resp.data['detail']
    assert Cuota.objects.filter(pk=pk).exists()
    assert TesoreriaMovimiento.objects.filter(cuota=cuota).count() == 1
    assert not HistorialEvento.objects.filter(entidad_tipo='CUOTA', evento='CUOTA_ELIMINADA').exists()


@pytest.mark.django_db
def test_una_cuota_sin_movimientos_si_se_borra(autenticar, crear_usuario, cuota):
    client = autenticar(crear_usuario('tesoreroLimpia', rol_nombre='Tesorero'))
    pk = int(cuota.id_cuota)

    assert client.delete(f'/api/cuotas/{pk}/').status_code == 204
    assert not Cuota.objects.filter(pk=pk).exists()


# ── Documentos ───────────────────────────────────────────────────────────────
@pytest.fixture
def secretaria(autenticar, crear_usuario, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    return autenticar(crear_usuario('secreBorra', rol_nombre='Secretario'))


def subir(client, nombre='acta.pdf'):
    resp = client.post('/api/documentos-agenda/',
                       {'nombre': 'Acta', 'archivo': SimpleUploadedFile(nombre, b'%PDF-1.4 x')}, format='multipart')
    assert resp.status_code == 201, resp.data
    return int(resp.data['id_documento']), resp.data['nombre_archivo']


@pytest.mark.django_db
def test_borrar_un_documento_elimina_su_archivo_y_solo_el_suyo(secretaria, tmp_path):
    carpeta = tmp_path / 'documentos_agenda'
    pk, archivo = subir(secretaria)
    _, otro = subir(secretaria)  # mismo nombre al subir: el servidor los guarda por separado
    assert archivo != otro

    assert secretaria.delete(f'/api/documentos-agenda/{pk}/').status_code == 204

    assert not (carpeta / archivo).exists()
    assert (carpeta / otro).exists()


@pytest.mark.django_db
def test_reemplazar_el_archivo_elimina_el_anterior(secretaria, tmp_path):
    carpeta = tmp_path / 'documentos_agenda'
    pk, anterior = subir(secretaria)

    resp = secretaria.patch(f'/api/documentos-agenda/{pk}/',
                            {'archivo': SimpleUploadedFile('nueva.pdf', b'%PDF-1.4 y')}, format='multipart')

    assert resp.status_code == 200, resp.data
    assert not (carpeta / anterior).exists()
    assert (carpeta / resp.data['nombre_archivo']).exists()


@pytest.mark.django_db
def test_cambiar_solo_el_nombre_conserva_el_archivo(secretaria, tmp_path):
    pk, archivo = subir(secretaria)

    resp = secretaria.patch(f'/api/documentos-agenda/{pk}/', {'nombre': 'Acta corregida'}, format='multipart')

    assert resp.status_code == 200, resp.data
    assert (tmp_path / 'documentos_agenda' / archivo).exists()


@pytest.mark.django_db
def test_si_el_disco_no_deja_borrar_el_documento_igual_se_elimina(secretaria, monkeypatch):
    from django.core.files.storage import FileSystemStorage

    pk, _ = subir(secretaria)

    def sin_permiso(self, nombre):
        raise PermissionError(nombre)

    monkeypatch.setattr(FileSystemStorage, 'delete', sin_permiso)

    assert secretaria.delete(f'/api/documentos-agenda/{pk}/').status_code == 204
    assert secretaria.get('/api/documentos-agenda/').data == []
