import os

from django.utils import timezone
from rest_framework import serializers

from taxiasiste.utils import campos

from .models import DocumentoAgenda, EventoAgenda


TAMANO_MAXIMO_DOCUMENTO = 10 * 1024 * 1024
# Extension permitida -> como debe empezar el archivo (no basta con el nombre).
FIRMAS_DOCUMENTO = {
    'pdf': (b'%PDF',),
    'png': (b'\x89PNG\r\n\x1a\n',),
    'jpg': (b'\xff\xd8\xff',),
    'jpeg': (b'\xff\xd8\xff',),
    'docx': (b'PK\x03\x04',),
    'xlsx': (b'PK\x03\x04',),
    'doc': (b'\xd0\xcf\x11\xe0',),
    'xls': (b'\xd0\xcf\x11\xe0',),
}


class EventoAgendaSerializer(campos.ReglasCamposMixin, serializers.ModelSerializer):
    reglas = {
        'titulo': lambda v: campos.texto_libre(v, 150),
        'descripcion': lambda v: campos.texto_libre(v, 1000),
        'lugar': campos.direccion,
    }
    usuario_creador_nombre = serializers.CharField(source='usuario_creador.username', read_only=True)
    fecha_creacion = serializers.DateTimeField(required=False, default=timezone.now)

    class Meta:
        model = EventoAgenda
        fields = [
            'id_evento_agenda',
            'titulo',
            'descripcion',
            'fecha_hora',
            'lugar',
            'usuario_creador',
            'usuario_creador_nombre',
            'fecha_creacion',
        ]
        read_only_fields = ['id_evento_agenda', 'usuario_creador', 'fecha_creacion']


class DocumentoAgendaSerializer(campos.ReglasCamposMixin, serializers.ModelSerializer):
    reglas = {'nombre': lambda v: campos.texto_libre(v, 200), 'categoria': lambda v: campos.texto_libre(v, 50)}
    usuario_subio_nombre = serializers.CharField(source='usuario_subio.username', read_only=True)
    fecha_subida = serializers.DateTimeField(required=False, default=timezone.now)
    # No se entrega la ruta del archivo: se descarga con sesion por /documentos-agenda/{id}/descargar/.
    nombre_archivo = serializers.SerializerMethodField()

    class Meta:
        model = DocumentoAgenda
        fields = [
            'id_documento',
            'nombre',
            'archivo',
            'nombre_archivo',
            'categoria',
            'usuario_subio',
            'usuario_subio_nombre',
            'fecha_subida',
            'tamano_bytes',
        ]
        read_only_fields = ['id_documento', 'usuario_subio', 'fecha_subida', 'tamano_bytes']
        extra_kwargs = {'archivo': {'write_only': True}}

    def get_nombre_archivo(self, obj):
        return os.path.basename(obj.archivo.name) if obj.archivo else ''

    def validate_archivo(self, archivo):
        extension = archivo.name.rsplit('.', 1)[-1].lower() if '.' in archivo.name else ''
        firmas = FIRMAS_DOCUMENTO.get(extension)
        if not firmas:
            raise serializers.ValidationError('Solo se aceptan PDF, Word, Excel o imágenes JPG/PNG.')
        if archivo.size > TAMANO_MAXIMO_DOCUMENTO:
            raise serializers.ValidationError('El archivo supera los 10 MB.')
        inicio = archivo.read(8)
        archivo.seek(0)
        if not inicio.startswith(firmas):
            raise serializers.ValidationError('El contenido no corresponde al tipo de archivo.')
        return archivo

    def create(self, validated_data):
        archivo = validated_data.get('archivo')
        if archivo is not None:
            validated_data['tamano_bytes'] = archivo.size
        return super().create(validated_data)
