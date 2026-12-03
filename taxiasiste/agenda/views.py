from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.viewsets import ModelViewSet

from taxiasiste.usuarios.permissions import ManejaAgenda

from .models import DocumentoAgenda, EventoAgenda
from .serializers import DocumentoAgendaSerializer, EventoAgendaSerializer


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
