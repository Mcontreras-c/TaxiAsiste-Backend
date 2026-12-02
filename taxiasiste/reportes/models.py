from django.db import models
from django.utils import timezone

from taxiasiste.utils.oracle_seq import nextval


class HistorialEvento(models.Model):
    id_evento = models.FloatField(primary_key=True)
    usuario = models.ForeignKey(
        'usuarios.Usuario',
        models.DO_NOTHING,
        db_column='id_usuario',
        blank=True,
        null=True,
        related_name='eventos',
    )
    entidad_tipo = models.CharField(
        max_length=30,
        db_comment='SOLICITUD | BLOQUEO | CUOTA | MOVIL | SOCIO | USUARIO | PASAJERO | FILA_BASE',
    )
    entidad_id = models.FloatField(db_comment='ID del registro afectado')
    evento = models.CharField(max_length=100)
    estado_anterior = models.CharField(max_length=50, blank=True, null=True)
    estado_nuevo = models.CharField(max_length=50, blank=True, null=True)
    detalle = models.CharField(max_length=500, blank=True, null=True)
    ip_origen = models.CharField(max_length=45, blank=True, null=True)
    fecha_hora = models.DateTimeField()

    class Meta:
        managed = False
        db_table = 'HISTORIAL_EVENTOS'
        db_table_comment = 'Trazabilidad genérica del sistema'

    def save(self, *args, **kwargs):
        if not self.id_evento:
            self.id_evento = nextval('seq_historial')
        if not self.fecha_hora:
            self.fecha_hora = timezone.now()
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.fecha_hora:%Y-%m-%d %H:%M} | {self.entidad_tipo}#{self.entidad_id} | {self.evento}'


class Cotizacion(models.Model):
    """
    Un calculo del cotizador de tarifas. Guarda la ruta recomendada (la primera que devuelve
    Google) con su rango de tarifa, para poder analizar despues cuanto se cotiza y por quien.
    Es una ESTIMACION del taximetro, no un cobro real.
    """
    id_cotizacion = models.FloatField(primary_key=True)
    usuario = models.ForeignKey(
        'usuarios.Usuario', models.DO_NOTHING, db_column='id_usuario',
        blank=True, null=True, related_name='cotizaciones',
    )
    movil = models.ForeignKey(
        'moviles.Movil', models.DO_NOTHING, db_column='id_movil',
        blank=True, null=True, related_name='cotizaciones',
        db_comment='Movil del conductor que cotizo; NULL si cotizo el paletero, Central u otro rol',
    )
    origen_tipo = models.CharField(max_length=10, db_comment='HOSPITAL | GPS | TEXTO')
    origen = models.CharField(max_length=200, blank=True, null=True)
    origen_lat = models.DecimalField(max_digits=10, decimal_places=6, blank=True, null=True)
    origen_lng = models.DecimalField(max_digits=10, decimal_places=6, blank=True, null=True)
    destino = models.CharField(max_length=200)
    destino_lat = models.DecimalField(max_digits=10, decimal_places=6, blank=True, null=True)
    destino_lng = models.DecimalField(max_digits=10, decimal_places=6, blank=True, null=True)
    cantidad_rutas = models.SmallIntegerField()
    distancia_m = models.IntegerField()
    duracion_s = models.IntegerField()
    tarifa_minima = models.IntegerField()
    tarifa_maxima = models.IntegerField()
    fecha_hora = models.DateTimeField()

    class Meta:
        managed = False
        db_table = 'COTIZACIONES'
        db_table_comment = 'Cada calculo del cotizador de tarifas (ruta recomendada); estimacion, no cobro real'

    def save(self, *args, **kwargs):
        if not self.id_cotizacion:
            self.id_cotizacion = nextval('seq_cotizaciones')
        if not self.fecha_hora:
            self.fecha_hora = timezone.now()
        super().save(*args, **kwargs)

    @property
    def tarifa_media(self):
        return (self.tarifa_minima + self.tarifa_maxima) / 2
