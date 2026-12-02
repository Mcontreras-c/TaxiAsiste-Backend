# Generado a mano: la tabla COTIZACIONES la crea scripts/migrar_cotizaciones_postgres.sql
# (el modelo es managed=False, igual que el resto del esquema de negocio).

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('moviles', '0003_filabase_inactividad_llamado'),
        ('reportes', '0001_initial'),
        ('usuarios', '0002_usuario_sesion_actual'),
    ]

    operations = [
        migrations.CreateModel(
            name='Cotizacion',
            fields=[
                ('id_cotizacion', models.FloatField(primary_key=True, serialize=False)),
                ('origen_tipo', models.CharField(db_comment='HOSPITAL | GPS | TEXTO', max_length=10)),
                ('origen', models.CharField(blank=True, max_length=200, null=True)),
                ('origen_lat', models.DecimalField(blank=True, decimal_places=6, max_digits=10, null=True)),
                ('origen_lng', models.DecimalField(blank=True, decimal_places=6, max_digits=10, null=True)),
                ('destino', models.CharField(max_length=200)),
                ('destino_lat', models.DecimalField(blank=True, decimal_places=6, max_digits=10, null=True)),
                ('destino_lng', models.DecimalField(blank=True, decimal_places=6, max_digits=10, null=True)),
                ('cantidad_rutas', models.SmallIntegerField()),
                ('distancia_m', models.IntegerField()),
                ('duracion_s', models.IntegerField()),
                ('tarifa_minima', models.IntegerField()),
                ('tarifa_maxima', models.IntegerField()),
                ('fecha_hora', models.DateTimeField()),
                ('movil', models.ForeignKey(blank=True, db_column='id_movil', db_comment='Movil del conductor que cotizo; NULL si cotizo el paletero, Central u otro rol', null=True, on_delete=models.deletion.DO_NOTHING, related_name='cotizaciones', to='moviles.movil')),
                ('usuario', models.ForeignKey(blank=True, db_column='id_usuario', null=True, on_delete=models.deletion.DO_NOTHING, related_name='cotizaciones', to='usuarios.usuario')),
            ],
            options={
                'db_table': 'COTIZACIONES',
                'db_table_comment': 'Cada calculo del cotizador de tarifas (ruta recomendada); estimacion, no cobro real',
                'managed': False,
            },
        ),
    ]
