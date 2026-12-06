from rest_framework import serializers

from taxiasiste.usuarios.permissions import rol_de
from taxiasiste.utils import campos

from .models import Pasajero, Solicitud


class PasajeroSerializer(campos.ReglasCamposMixin, serializers.ModelSerializer):
    reglas = {
        'nombre': campos.nombre_persona, 'apellido': campos.nombre_persona,
        'telefono': campos.telefono_pasajero, 'direccion_frecuente': campos.direccion,
    }
    nombre_completo = serializers.SerializerMethodField()
    activo = serializers.IntegerField(required=False, min_value=0, max_value=1)

    class Meta:
        model = Pasajero
        fields = [
            'id_pasajero',
            'rut',
            'nombre',
            'apellido',
            'nombre_completo',
            'telefono',
            'direccion_frecuente',
            'fecha_registro',
            'activo',
            'incumplimientos',
            'bloqueado_domicilio',
        ]
        # El bloqueo lo maneja el sistema (3 incumplimientos) y un administrador (levantarlo).
        read_only_fields = ['id_pasajero', 'incumplimientos', 'bloqueado_domicilio']

    def validate_rut(self, valor):
        if self.instance is not None and campos.limpiar_rut(valor) == campos.limpiar_rut(self.instance.rut):
            return self.instance.rut
        limpio = campos.rut(valor)
        otros = Pasajero.objects.filter(rut__in=campos.variantes_rut(limpio))
        if self.instance is not None:
            otros = otros.exclude(pk=self.instance.pk)
        if otros.exists():
            raise serializers.ValidationError('Ya existe un pasajero con ese RUT.')
        return limpio

    def get_nombre_completo(self, obj):
        return f'{obj.nombre} {obj.apellido}'


ROLES_CON_FICHA_PASAJERO = ('Administrador', 'Central')
# Lo que identifica al pasajero o dice donde esta.
CAMPOS_DEL_PASAJERO = ('pasajero', 'pasajero_nombre', 'pasajero_telefono', 'origen', 'destino', 'observaciones')


def proteger_pasajero(datos, solicitud, request):
    """
    Los datos del pasajero, solo a quien los necesita:
    - Administrador y Central: todo.
    - Conductor: el nombre (sin RUT) y el origen; el telefono recien cuando el viaje es de su movil.
    - Cualquier otro rol (el Paletero solo cuenta las pendientes), o sin saber quien mira: nada.
    """
    rol = rol_de(request) if request is not None else None
    if rol in ROLES_CON_FICHA_PASAJERO:
        return datos
    if rol != 'Conductor':
        for campo in CAMPOS_DEL_PASAJERO:
            if campo in datos:
                datos[campo] = None
        return datos
    if solicitud.pasajero:
        datos['pasajero_nombre'] = f'{solicitud.pasajero.nombre} {solicitud.pasajero.apellido}'
    es_su_viaje = (
        solicitud.estado != 'PENDIENTE' and solicitud.movil is not None
        and solicitud.movil.socio.usuario_id == request.user.pk
    )
    if not es_su_viaje and 'pasajero_telefono' in datos:
        datos['pasajero_telefono'] = None
    return datos


class SolicitudListSerializer(serializers.ModelSerializer):
    """Serializer liviano para listados — evita queries pesadas."""
    pasajero_nombre = serializers.SerializerMethodField()
    pasajero_telefono = serializers.CharField(source='pasajero.telefono', read_only=True)
    movil_patente = serializers.SerializerMethodField()

    class Meta:
        model = Solicitud
        fields = [
            'id_solicitud',
            'folio',
            'estado',
            'canal_entrada',
            'pasajero_nombre',
            'pasajero_telefono',
            'movil_patente',
            'origen',
            'destino',
            'fecha_hora',
        ]

    def get_pasajero_nombre(self, obj):
        return str(obj.pasajero) if obj.pasajero else None

    def get_movil_patente(self, obj):
        return obj.movil.patente if obj.movil else None

    def to_representation(self, instance):
        return proteger_pasajero(super().to_representation(instance), instance, self.context.get('request'))


class SolicitudSerializer(campos.ReglasCamposMixin, serializers.ModelSerializer):
    """Serializer completo para crear, editar y ver detalle."""
    reglas = {'origen': campos.direccion, 'observaciones': campos.texto_libre}
    canal_entrada = serializers.ChoiceField(choices=['TELEFONO', 'APP', 'PRESENCIAL'], required=False)
    pasajero_nombre = serializers.SerializerMethodField()
    movil_patente = serializers.SerializerMethodField()

    class Meta:
        model = Solicitud
        fields = [
            'id_solicitud',
            'folio',
            'pasajero',
            'pasajero_nombre',
            'movil',
            'movil_patente',
            'usuario_central',
            'origen',
            'destino',
            'fecha_hora',
            'estado',
            'canal_entrada',
            'observaciones',
            'fecha_asignacion',
            'fecha_inicio',
            'fecha_termino',
        ]
        # El estado y el movil solo cambian por cambiar_estado, que valida el flujo.
        read_only_fields = [
            'id_solicitud', 'folio', 'fecha_hora', 'destino', 'estado', 'movil', 'usuario_central',
            'fecha_asignacion', 'fecha_inicio', 'fecha_termino',
        ]

    def get_pasajero_nombre(self, obj):
        return str(obj.pasajero) if obj.pasajero else None

    def get_movil_patente(self, obj):
        return obj.movil.patente if obj.movil else None

    def to_representation(self, instance):
        return proteger_pasajero(super().to_representation(instance), instance, self.context.get('request'))
