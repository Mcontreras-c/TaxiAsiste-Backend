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
    Valor estimado de una carrera que un movil tomo por la aplicacion (agendada o del dia).
    Una fila por carrera y movil: nace al tomarla/asignarla y pasa a COMPLETADA o ANULADA.
    Las consultas del cotizador (por ejemplo, las del paletero a la salida del hospital) NO se
    guardan. La tarifa es una ESTIMACION del taximetro, no el cobro real.
    """
    TIPOS = ('AGENDADA', 'DEL_DIA')
    ESTADOS = ('ASIGNADA', 'COMPLETADA', 'ANULADA')

    id_cotizacion = models.FloatField(primary_key=True)
    tipo = models.CharField(max_length=8, db_comment='AGENDADA (reserva) | DEL_DIA (solicitud)')
    solicitud = models.ForeignKey(
        'solicitudes.Solicitud', models.DO_NOTHING, db_column='id_solicitud',
        blank=True, null=True, related_name='cotizaciones',
    )
    reserva = models.ForeignKey(
        'solicitudes.Reserva', models.DO_NOTHING, db_column='id_reserva',
        blank=True, null=True, related_name='cotizaciones',
    )
    folio = models.CharField(max_length=20)
    movil = models.ForeignKey('moviles.Movil', models.DO_NOTHING, db_column='id_movil', related_name='cotizaciones')
    origen = models.CharField(max_length=200)
    destino = models.CharField(max_length=200)
    distancia_m = models.IntegerField(blank=True, null=True)
    duracion_s = models.IntegerField(blank=True, null=True)
    tarifa_estimada = models.IntegerField(blank=True, null=True)
    estado = models.CharField(max_length=12, default='ASIGNADA', db_comment='ASIGNADA | COMPLETADA | ANULADA')
    fecha_asignacion = models.DateTimeField()
    fecha_termino = models.DateTimeField(blank=True, null=True)

    class Meta:
        managed = False
        db_table = 'COTIZACIONES'
        db_table_comment = 'Valor estimado de cada carrera tomada por un movil en la aplicacion; estimacion, no cobro real'

    def save(self, *args, **kwargs):
        if not self.id_cotizacion:
            self.id_cotizacion = nextval('seq_cotizaciones')
        if not self.fecha_asignacion:
            self.fecha_asignacion = timezone.now()
        super().save(*args, **kwargs)
