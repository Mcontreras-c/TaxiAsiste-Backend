# Generado a mano: COTIZACIONES pasa de "una fila por consulta del cotizador" a "una fila por
# carrera tomada por un movil". La tabla la crea scripts/migrar_cotizaciones_postgres.sql
# (modelo managed=False: estas operaciones no tocan la base).

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('moviles', '0003_filabase_inactividad_llamado'),
        ('solicitudes', '__first__'),
        ('reportes', '0002_cotizacion'),
    ]

    operations = [
        migrations.DeleteModel(name='Cotizacion'),
        migrations.CreateModel(
            name='Cotizacion',
            fields=[
                ('id_cotizacion', models.FloatField(primary_key=True, serialize=False)),
                ('tipo', models.CharField(db_comment='AGENDADA (reserva) | DEL_DIA (solicitud)', max_length=8)),
                ('folio', models.CharField(max_length=20)),
                ('origen', models.CharField(max_length=200)),
                ('destino', models.CharField(max_length=200)),
                ('distancia_m', models.IntegerField(blank=True, null=True)),
                ('duracion_s', models.IntegerField(blank=True, null=True)),
                ('tarifa_estimada', models.IntegerField(blank=True, null=True)),
                ('estado', models.CharField(db_comment='ASIGNADA | COMPLETADA | ANULADA', default='ASIGNADA', max_length=12)),
                ('fecha_asignacion', models.DateTimeField()),
                ('fecha_termino', models.DateTimeField(blank=True, null=True)),
                ('movil', models.ForeignKey(db_column='id_movil', on_delete=models.deletion.DO_NOTHING, related_name='cotizaciones', to='moviles.movil')),
                ('reserva', models.ForeignKey(blank=True, db_column='id_reserva', null=True, on_delete=models.deletion.DO_NOTHING, related_name='cotizaciones', to='solicitudes.reserva')),
                ('solicitud', models.ForeignKey(blank=True, db_column='id_solicitud', null=True, on_delete=models.deletion.DO_NOTHING, related_name='cotizaciones', to='solicitudes.solicitud')),
            ],
            options={
                'db_table': 'COTIZACIONES',
                'db_table_comment': 'Valor estimado de cada carrera tomada por un movil en la aplicacion; estimacion, no cobro real',
                'managed': False,
            },
        ),
    ]
