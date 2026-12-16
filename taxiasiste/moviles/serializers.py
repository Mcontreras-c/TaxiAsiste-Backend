import decimal

from django.utils import timezone
from rest_framework import serializers

from taxiasiste.usuarios.permissions import rol_de
from taxiasiste.utils import campos

from . import fila_logic
from .models import FilaBase, Movil, UbicacionActual


class RoundingDecimalField(serializers.DecimalField):
    """
    DecimalField que redondea ANTES de validar la precision. El DecimalField
    normal de DRF valida max_decimal_places sobre el valor crudo y recien
    despues aplica 'rounding' al cuantizar — por eso el kwarg 'rounding' solo,
    nunca alcanza a evitar el error 'Ensure that there are no more than N
    decimal places' cuando el GPS entrega mas decimales de los que la columna
    la base admite (comun en telefonos reales, que dan 7+ decimales).

    coerce_to_string=False por defecto: DRF serializa DecimalField como
    string por default (para no perder precision en JSON), pero
    react-native-maps rechaza un string en latitude/longitude con
    UnexpectedNativeTypeException — necesita un number de verdad. Leaflet
    (web) toleraba el string por su tipado laxo; react-native-maps no.
    """

    def __init__(self, *args, **kwargs):
        kwargs.setdefault('coerce_to_string', False)
        super().__init__(*args, **kwargs)

    def validate_precision(self, value):
        quantizer = decimal.Decimal('1') / (decimal.Decimal(10) ** self.decimal_places)
        value = value.quantize(quantizer, rounding=decimal.ROUND_HALF_UP)
        return super().validate_precision(value)


ROLES_SIN_DATOS_PERSONALES = ('Conductor', 'Paletero')
# El telefono del socio, a quien despacha o administra socios; la posicion del vehiculo, solo a quien despacha.
ROLES_CON_TELEFONO = ('Administrador', 'Central', 'Tesorero', 'Secretario')
ROLES_CON_UBICACION = ('Administrador', 'Central')


def _proteger_socio(serializer, socio, datos):
    """
    Lo personal de un socio, solo a quien lo necesita (lo propio se entrega siempre):
    - RUT: no lo ven Conductor ni Paletero.
    - Telefono: Administrador, Central, Tesorero y Secretario.
    - Posicion: Administrador y Central. La flota del mapa del conductor sale de /ubicaciones/.
    Sin saber quien mira (falta context={'request': ...}) no se entrega nada de eso.
    """
    request = serializer.context.get('request')
    if request is not None and socio.usuario_id == request.user.id_usuario:
        return datos
    rol = rol_de(request) if request is not None else None
    if (rol is None or rol in ROLES_SIN_DATOS_PERSONALES) and 'socio_nombre' in datos:
        datos['socio_nombre'] = f'{socio.nombre} {socio.apellido}'
    if rol not in ROLES_CON_TELEFONO and 'socio_telefono' in datos:
        datos['socio_telefono'] = None
    if rol not in ROLES_CON_UBICACION:
        for campo in ('lat', 'lng'):
            if campo in datos:
                datos[campo] = None
    return datos


class MovilSerializer(campos.ReglasCamposMixin, serializers.ModelSerializer):
    reglas = {'marca': campos.alfanumerico, 'modelo': campos.alfanumerico, 'color': campos.solo_letras}
    estado_operativo = serializers.ChoiceField(
        choices=['DISPONIBLE', 'EN_SERVICIO', 'EN_VIAJE', 'BLOQUEADO', 'INACTIVO'], required=False)
    anio = serializers.IntegerField(
        required=False, allow_null=True, min_value=1980, max_value=timezone.localdate().year + 1)
    socio_nombre   = serializers.CharField(source='socio.__str__', read_only=True)
    socio_telefono = serializers.CharField(source='socio.telefono', read_only=True)
    lat            = serializers.DecimalField(source='ubicacion_actual.lat', max_digits=10, decimal_places=6, read_only=True, default=None, coerce_to_string=False)
    lng            = serializers.DecimalField(source='ubicacion_actual.lng', max_digits=10, decimal_places=6, read_only=True, default=None, coerce_to_string=False)
    # La columna tiene DEFAULT CURRENT_DATE a nivel de Postgres, pero el
    # modelo es managed=False y Django no lo sabe -- sin esto, DRF exige
    # fecha_registro en el body y "Nuevo socio" (con vehiculo) o "Agregar
    # vehiculo" fallan siempre con un 400 generico ("Error al guardar el
    # vehiculo.") que no dice por que. Mismo bug que ya se corrigio en
    # SocioSerializer.fecha_ingreso.
    fecha_registro = serializers.DateField(required=False, default=timezone.localdate)

    class Meta:
        model = Movil
        fields = [
            'id_movil',
            'socio',
            'socio_nombre',
            'socio_telefono',
            'patente',
            'marca',
            'modelo',
            'anio',
            'color',
            'estado_operativo',
            'fecha_registro',
            'lat',
            'lng',
        ]
        read_only_fields = ['id_movil']

    def validate_patente(self, valor):
        if self.instance is not None and valor == self.instance.patente:
            return valor
        limpia = campos.patente(valor)
        otros = Movil.objects.filter(patente=limpia)
        if self.instance is not None:
            otros = otros.exclude(pk=self.instance.pk)
        if otros.exists():
            raise serializers.ValidationError('Ya existe un vehículo con esa patente.')
        return limpia

    def to_representation(self, instance):
        data = super().to_representation(instance)
        # ubicacion_actual puede no existir aun (movil sin GPS reportado todavia)
        try:
            instance.ubicacion_actual
        except UbicacionActual.DoesNotExist:
            data['lat'] = None
            data['lng'] = None
        return _proteger_socio(self, instance.socio, data)


class FilaBaseSerializer(serializers.ModelSerializer):
    patente = serializers.CharField(source='movil.patente', read_only=True)
    socio_nombre = serializers.CharField(source='movil.socio.__str__', read_only=True)
    # Llamado con "Voy": el servidor calcula el tiempo que queda, asi la cuenta regresiva
    # de la app coincide con la del servidor aunque el reloj del telefono este desfasado.
    confirmado = serializers.SerializerMethodField()
    llamado_vence_en = serializers.SerializerMethodField()
    segundos_restantes = serializers.SerializerMethodField()
    # Anotado por el paletero porque aviso por radio que avanzo: nunca paso por la base.
    directo = serializers.SerializerMethodField()

    class Meta:
        model = FilaBase
        fields = [
            'id_fila',
            'movil',
            'patente',
            'socio_nombre',
            'posicion',
            'fecha_ingreso',
            'fecha_llamado',
            'fecha_salida',
            'estado',
            'confirmado',
            'confirmado_en',
            'no_respuestas',
            'motivo_salida',
            'llamado_vence_en',
            'segundos_restantes',
            'directo',
        ]
        read_only_fields = [
            'id_fila', 'posicion', 'fecha_ingreso', 'confirmado_en', 'no_respuestas', 'motivo_salida',
            'estado', 'fecha_llamado', 'fecha_salida',  # solo cambian con las acciones de la fila
        ]

    def _lugares(self):
        """Lugar real de cada entrada activa, calculado una sola vez por respuesta."""
        if '_lugares_fila' not in self.context:
            self.context['_lugares_fila'] = fila_logic.lugares()
        return self.context['_lugares_fila']

    def to_representation(self, instance):
        datos = super().to_representation(instance)
        # 'posicion' se guarda al entrar a la fila y no se corrige cuando alguien sale: se muestra
        # el lugar real (sin huecos) de la fila base o de la salida del hospital.
        lugar = self._lugares().get(instance.pk)
        if lugar is not None:
            datos['posicion'] = lugar
        return _proteger_socio(self, instance.movil.socio, datos)

    def get_confirmado(self, obj):
        return obj.confirmado_en is not None

    def get_directo(self, obj):
        return obj.confirmado_en is not None and obj.fecha_ingreso == obj.fecha_llamado == obj.confirmado_en

    def get_llamado_vence_en(self, obj):
        vence = fila_logic.vence_llamado(obj)
        return vence.isoformat() if vence else None

    def get_segundos_restantes(self, obj):
        return fila_logic.segundos_restantes(obj)


class UbicacionActualSerializer(serializers.ModelSerializer):
    # El GPS de un telefono real suele entregar mas de 6 decimales; en vez de
    # rechazar la request, se redondea al mismo formato que la columna de la base
    # (NUMBER(10,6)) — 'rounding' hace que DecimalField cuantice en lugar de
    # lanzar 'Ensure that there are no more than N decimal places'.
    lat = RoundingDecimalField(max_digits=10, decimal_places=6)
    lng = RoundingDecimalField(max_digits=10, decimal_places=6)
    heading = RoundingDecimalField(max_digits=5, decimal_places=1, required=False, allow_null=True)
    velocidad_kmh = RoundingDecimalField(max_digits=5, decimal_places=1, required=False, allow_null=True)

    def validate_lat(self, valor):
        if not -90 <= valor <= 90:
            raise serializers.ValidationError('Latitud fuera de rango.')
        return valor

    def validate_lng(self, valor):
        if not -180 <= valor <= 180:
            raise serializers.ValidationError('Longitud fuera de rango.')
        return valor

    patente = serializers.CharField(source='movil.patente', read_only=True)
    socio_nombre = serializers.CharField(source='movil.socio.__str__', read_only=True)

    class Meta:
        model = UbicacionActual
        fields = [
            'id_ubicacion',
            'movil',
            'patente',
            'socio_nombre',
            'lat',
            'lng',
            'heading',
            'velocidad_kmh',
            'actualizado_en',
        ]
        read_only_fields = ['id_ubicacion', 'movil', 'actualizado_en']

    def to_representation(self, instance):
        data = super().to_representation(instance)
        request = self.context.get('request')
        usuario = getattr(request, 'user', None)
        rol = getattr(getattr(usuario, 'rol', None), 'nombre_rol', None)
        if rol in ROLES_SIN_DATOS_PERSONALES:
            # Un conductor ve a los demas solo por nombre: ni patente ni RUT
            # (el __str__ del socio incluye el RUT entre parentesis). Su propio
            # movil se entrega completo.
            propio = instance.movil.socio.usuario_id == usuario.id_usuario
            if not propio:
                socio = instance.movil.socio
                data['patente'] = ''
                data['socio_nombre'] = f'{socio.nombre} {socio.apellido}'
        return data
