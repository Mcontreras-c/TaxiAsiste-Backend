from django.utils import timezone
from rest_framework import serializers

from taxiasiste.utils import campos

from . import cobranza
from .models import Bloqueo, Cuota, Socio, TesoreriaMovimiento


class SocioSerializer(campos.ReglasCamposMixin, serializers.ModelSerializer):
    reglas = {
        'nombre': campos.nombre_persona, 'apellido': campos.nombre_persona,
        'telefono': campos.telefono_chile, 'direccion': campos.direccion,
    }
    estado_socio = serializers.ChoiceField(choices=['ACTIVO', 'INACTIVO', 'BLOQUEADO'], required=False)
    nombre_completo = serializers.SerializerMethodField()
    cuotas_vencidas = serializers.SerializerMethodField()
    # La columna tiene DEFAULT CURRENT_DATE a nivel de Postgres, pero el
    # modelo es managed=False y Django no lo sabe -- sin esto, DRF exige
    # fecha_ingreso en el body y "Nuevo socio" fallaba siempre con un 400
    # generico ("Error al guardar.") que no decia por que.
    fecha_ingreso = serializers.DateField(required=False, default=timezone.localdate)

    class Meta:
        model = Socio
        fields = [
            'id_socio',
            'usuario',
            'rut',
            'nombre',
            'apellido',
            'nombre_completo',
            'telefono',
            'direccion',
            'estado_socio',
            'fecha_ingreso',
            'fecha_egreso',
            'cuotas_vencidas',
        ]
        read_only_fields = ['id_socio']

    def validate_rut(self, valor):
        if self.instance is not None and campos.limpiar_rut(valor) == campos.limpiar_rut(self.instance.rut):
            return self.instance.rut
        limpio = campos.rut(valor)
        otros = Socio.objects.filter(rut__in=campos.variantes_rut(limpio))
        if self.instance is not None:
            otros = otros.exclude(pk=self.instance.pk)
        if otros.exists():
            raise serializers.ValidationError('Ya existe un socio con ese RUT.')
        return limpio

    def get_nombre_completo(self, obj):
        return f'{obj.nombre} {obj.apellido}'

    def get_cuotas_vencidas(self, obj):
        # La condicion se arma una vez por respuesta, no una por socio.
        if not hasattr(self, '_vencidas'):
            self._vencidas = cobranza.filtro_vencidas()
        return obj.cuotas.filter(self._vencidas).count()


class CuotaSerializer(campos.ReglasCamposMixin, serializers.ModelSerializer):
    reglas = {'monto': campos.monto, 'observacion': campos.texto_libre}
    socio_nombre = serializers.CharField(source='socio.__str__', read_only=True)
    estado_pago = serializers.ChoiceField(choices=['PENDIENTE', 'PAGADO', 'VENCIDO'], required=False)

    class Meta:
        model = Cuota
        fields = [
            'id_cuota',
            'socio',
            'socio_nombre',
            'periodo',
            'monto',
            'estado_pago',
            'fecha_vencimiento',
            'fecha_pago',
            'observacion',
        ]
        read_only_fields = ['id_cuota']


class ConfigCobranzaSerializer(serializers.Serializer):
    """Lo que el Tesorero puede cambiar de la cuota semanal."""

    monto_semanal = serializers.CharField()
    dia_vencimiento = serializers.IntegerField(
        min_value=0, max_value=6,
        error_messages={'invalid': 'Día inválido.', 'min_value': 'Día inválido.', 'max_value': 'Día inválido.'})
    hora_vencimiento = serializers.TimeField(
        input_formats=['%H:%M'], error_messages={'invalid': 'Hora inválida (use HH:MM, por ejemplo 12:00).'})
    bloqueo_automatico = serializers.BooleanField()

    def validate_monto_semanal(self, valor):
        return campos.monto(valor)


class BloqueoSerializer(campos.ReglasCamposMixin, serializers.ModelSerializer):
    reglas = {'motivo': lambda v: campos.texto_libre(v, 200)}
    socio_nombre = serializers.CharField(source='socio.__str__', read_only=True)
    activo = serializers.IntegerField(default=1, min_value=0, max_value=1)
    tipo_bloqueo = serializers.ChoiceField(choices=['DISCIPLINARIO', 'MANUAL', 'OTRO', 'CUOTA_VENCIDA'], required=False)

    class Meta:
        model = Bloqueo
        fields = [
            'id_bloqueo',
            'socio',
            'socio_nombre',
            'usuario_registra',
            'motivo',
            'tipo_bloqueo',
            'fecha_inicio',
            'fecha_fin',
            'activo',
        ]
        read_only_fields = ['id_bloqueo', 'usuario_registra']


class TesoreriaMovimientoSerializer(campos.ReglasCamposMixin, serializers.ModelSerializer):
    reglas = {'monto': campos.monto, 'descripcion': lambda v: campos.texto_libre(v, 300)}
    usuario_nombre = serializers.CharField(source='usuario_registra.username', read_only=True)
    tipo = serializers.ChoiceField(choices=['INGRESO', 'EGRESO'])
    categoria = serializers.ChoiceField(choices=['CUOTA', 'MULTA', 'GASTO_OPERACIONAL', 'OTRO'])

    class Meta:
        model = TesoreriaMovimiento
        fields = [
            'id_movimiento',
            'usuario_registra',
            'usuario_nombre',
            'cuota',
            'tipo',
            'categoria',
            'descripcion',
            'monto',
            'fecha',
        ]
        read_only_fields = ['id_movimiento', 'usuario_registra']
