"""
Reporte de las cotizaciones de tarifa, para el estudio interno (no hay pantalla ni acceso web:
lo corre quien administra la base de datos).

    python manage.py reporte_cotizaciones
    python manage.py reporte_cotizaciones --desde 2026-12-01 --hasta 2026-12-31
    python manage.py reporte_cotizaciones --csv cotizaciones.csv     # detalle, para abrir en Excel

Las cifras son estimaciones del taximetro, no cobros reales.
"""
from datetime import date

from django.core.management.base import BaseCommand, CommandError

from taxiasiste.reportes import cotizaciones


def _fecha(texto):
    try:
        return date.fromisoformat(texto)
    except ValueError:
        raise CommandError(f'La fecha "{texto}" debe tener el formato AAAA-MM-DD.')


def _pesos(valor):
    return f'${valor:,.0f}'.replace(',', '.')


class Command(BaseCommand):
    help = 'Resumen de las cotizaciones de tarifa (por dia, rol, origen y conductor) y exportacion a CSV.'

    def add_arguments(self, parser):
        parser.add_argument('--desde', type=_fecha, help='Primer dia, AAAA-MM-DD (por defecto, 30 dias atras).')
        parser.add_argument('--hasta', type=_fecha, help='Ultimo dia incluido, AAAA-MM-DD (por defecto, hoy).')
        parser.add_argument('--csv', metavar='ARCHIVO', help='Guarda una fila por cotizacion en este archivo (Excel).')

    def handle(self, *args, **opciones):
        desde, hasta = opciones['desde'], opciones['hasta']
        if desde and hasta and desde > hasta:
            raise CommandError('"--desde" no puede ser posterior a "--hasta".')

        datos = cotizaciones.resumen(desde, hasta)
        out = self.stdout.write
        t = datos['total']
        out(f"\nCOTIZACIONES DE TARIFA  ·  {datos['periodo']['desde']} al {datos['periodo']['hasta']}  (hora de Chile)")
        out('=' * 78)
        if not t['cotizaciones']:
            out('No hay cotizaciones en ese periodo.')
        else:
            out(f"Cotizaciones: {t['cotizaciones']}   ·   distancia media: {t['distancia_promedio_km']} km   ·   "
                f"duración media: {t['duracion_promedio_min']} min")
            out(f"Tarifa promedio: {_pesos(t['tarifa_minima_promedio'])} a {_pesos(t['tarifa_maxima_promedio'])} "
                f"(punto medio {_pesos(t['tarifa_media_promedio'])})   ·   suma de puntos medios: {_pesos(t['valor_cotizado_total'])}")
            self._tabla('POR DÍA', datos['por_dia'], 'fecha', 'Día')
            self._tabla('POR ROL', datos['por_rol'], 'rol', 'Rol')
            self._tabla('POR ORIGEN', datos['por_origen'], 'origen_tipo', 'Origen')
            if datos['por_conductor']:
                out('\nPOR CONDUCTOR')
                out(f"  {'Patente':<9}{'Conductor':<22}{'Cotiz.':>7}{'Promedio':>12}{'Cotizado':>13}{'Reservas':>10}{'Valor reservas':>16}")
                for f in datos['por_conductor']:
                    out(f"  {f['patente']:<9}{f['conductor'][:21]:<22}{f['cotizaciones']:>7}{_pesos(f['tarifa_media_promedio']):>12}"
                        f"{_pesos(f['valor_cotizado_total']):>13}{f['reservas_completadas']:>10}{_pesos(f['reservas_valor_estimado']):>16}")
        out('\n' + datos['nota'])

        if opciones['csv']:
            # El texto ya empieza con BOM (Excel reconoce las tildes) y usa ';' (el separador de Excel en espanol).
            with open(opciones['csv'], 'w', encoding='utf-8', newline='') as archivo:
                archivo.write(cotizaciones.detalle_csv(desde, hasta))
            self.stdout.write(self.style.SUCCESS(f"\nDetalle guardado en {opciones['csv']} (ábrelo con Excel)."))

    def _tabla(self, titulo, filas, clave, encabezado):
        if not filas:
            return
        self.stdout.write(f'\n{titulo}')
        self.stdout.write(f"  {encabezado:<14}{'Cotiz.':>8}{'Promedio':>12}{'Cotizado':>13}")
        for f in filas:
            self.stdout.write(f"  {str(f[clave]):<14}{f['cotizaciones']:>8}{_pesos(f['tarifa_media_promedio']):>12}"
                              f"{_pesos(f['valor_cotizado_total']):>13}")
