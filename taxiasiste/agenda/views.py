import logging
import os

from django.core.files.storage import default_storage
from django.http import FileResponse
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.viewsets import ModelViewSet

from taxiasiste.usuarios.permissions import ManejaAgenda

from .models import DocumentoAgenda, EventoAgenda
from .serializers import DocumentoAgendaSerializer, EventoAgendaSerializer

logger = logging.getLogger(__name__)


def _borrar_archivo(nombre):
    """Quita del disco un archivo que ya ningun documento usa. Si el disco falla, se anota y se sigue."""
    if not nombre or DocumentoAgenda.objects.filter(archivo=nombre).exists():
        return
    try:
        default_storage.delete(nombre)
    except OSError:
        logger.exception('No se pudo borrar el archivo %s', nombre)


class EventoAgendaViewSet(ModelViewSet):
    """CRUD de reuniones/fechas importantes: solo Secretario y Administrador."""
    permission_classes = [IsAuthenticated, ManejaAgenda]
    queryset = EventoAgenda.objects.select_related('usuario_creador').order_by('fecha_hora')
    serializer_class = EventoAgendaSerializer

    def perform_create(self, serializer):
        serializer.save(usuario_creador=self.request.user)


class DocumentoAgendaViewSet(ModelViewSet):
    """Documentos digitalizados de la secretaria (subida por multipart/form-data)."""
    permission_classes = [IsAuthenticated, ManejaAgenda]
    queryset = DocumentoAgenda.objects.select_related('usuario_subio').order_by('-fecha_subida')
    serializer_class = DocumentoAgendaSerializer
    parser_classes = [MultiPartParser, FormParser]

    def perform_create(self, serializer):
        serializer.save(usuario_subio=self.request.user)

    def perform_update(self, serializer):
        anterior = serializer.instance.archivo.name
        documento = serializer.save()
        if documento.archivo.name != anterior:
            _borrar_archivo(anterior)

    def perform_destroy(self, instance):
        # Primero el registro: si algo falla ahi, el archivo sigue disponible.
        nombre = instance.archivo.name
        instance.delete()
        _borrar_archivo(nombre)

    @action(detail=True, methods=['get'])
    def descargar(self, request, pk=None):
        """
        Unica via para leer un documento: con sesion y con los mismos roles que lo administran.
        La carpeta media/ no se publica (ni aqui ni en nginx).
        """
        archivo = self.get_object().archivo
        try:
            contenido = archivo.open('rb')
        except (FileNotFoundError, ValueError):
            raise NotFound({'detail': 'El archivo de este documento no está en el servidor.'})
        respuesta = FileResponse(contenido, as_attachment=True, filename=os.path.basename(archivo.name))
        respuesta['Cache-Control'] = 'private, no-store'
        return respuesta
