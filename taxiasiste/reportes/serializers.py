from rest_framework import serializers

from .models import HistorialEvento


class HistorialEventoSerializer(serializers.ModelSerializer):
    # Un ingreso fallido no tiene autor: sin esto 'usuario_nombre' salia con texto interno de Python.
    usuario_nombre = serializers.SerializerMethodField()

    class Meta:
        model = HistorialEvento
        fields = [
            'id_evento',
            'usuario',
            'usuario_nombre',
            'entidad_tipo',
            'entidad_id',
            'evento',
            'estado_anterior',
            'estado_nuevo',
            'detalle',
            'ip_origen',
            'fecha_hora',
        ]
        read_only_fields = [
            'id_evento',
            'usuario',
            'usuario_nombre',
            'entidad_tipo',
            'entidad_id',
            'evento',
            'estado_anterior',
            'estado_nuevo',
            'detalle',
            'ip_origen',
            'fecha_hora',
        ]

    def get_usuario_nombre(self, obj):
        return str(obj.usuario) if obj.usuario else None
