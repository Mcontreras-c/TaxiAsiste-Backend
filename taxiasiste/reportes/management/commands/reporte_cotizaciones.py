"""
Reporte del valor estimado de las carreras tomadas en la aplicacion, para el estudio interno
(no hay pantalla ni acceso web: lo corre quien administra la base de datos).

    python manage.py reporte_cotizaciones
    python manage.py reporte_cotizaciones --desde 2026-12-01 --hasta 2026-12-31
    python manage.py reporte_cotizaciones --csv carreras.csv      # una fila por carrera, para Excel
    python manage.py reporte_cotizaciones --recalcular            # reintenta las que quedaron sin valor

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
    help = 'Valor estimado de las carreras tomadas (por dia, tipo y conductor) y exportacion a CSV.'

    def add_arguments(self, parser):
        parser.add_argument('--desde', type=_fecha, help='Primer dia, AAAA-MM-DD (por defecto, 30 dias atras).')
        parser.add_argument('--hasta', type=_fecha, help='Ultimo dia incluido, AAAA-MM-DD (por defecto, hoy).')
        parser.add_argument('--csv', metavar='ARCHIVO', help='Guarda una fila por carrera en este archivo (Excel).')
        parser.add_argument('--recalcular', action='store_true', help='Reintenta valorizar las carreras sin tarifa.')

    def handle(self, *args, **opciones):
        desde, hasta = opciones['desde'], opciones['hasta']
        if desde and hasta and desde > hasta:
            raise CommandError('"--desde" no puede ser posterior a "--hasta".')
        out = self.stdout.write
        if opciones['recalcular']:
            out(f'Carreras valorizadas ahora: {cotizaciones.recalcular_faltantes()}')

        datos = cotizaciones.resumen(desde, hasta)
        c = datos['completadas']
        out(f"\nCARRERAS DE LA APLICACIÓN  ·  {datos['periodo']['desde']} al {datos['periodo']['hasta']}  (hora de Chile)")
        out('=' * 78)
        if not c['carreras'] and not datos['en_curso'] and not datos['anuladas']:
            out('No hay carreras registradas en ese periodo.')
        else:
            out(f"Completadas: {c['carreras']} (agendadas {c['agendadas']}, del día {c['del_dia']})   ·   "
                f"valor estimado: {_pesos(c['valor'])}   ·   promedio: {_pesos(c['promedio'])}")
            out(f"En curso: {datos['en_curso']}   ·   anuladas: {datos['anuladas']}   ·   completadas sin valor: {c['sin_valor']}")
            self._tabla('POR DÍA (completadas)', datos['por_dia'], 'fecha', 'Día')
            self._tabla('POR TIPO (completadas)', datos['por_tipo'], 'tipo', 'Tipo')
            if datos['por_conductor']:
                out('\nPOR CONDUCTOR (completadas)')
                out(f"  {'Patente':<9}{'Conductor':<22}{'Carreras':>9}{'Agend.':>8}{'Del día':>9}{'Valor':>12}{'Promedio':>11}")
                for f in datos['por_conductor']:
                    out(f"  {f['patente']:<9}{f['conductor'][:21]:<22}{f['carreras']:>9}{f['agendadas']:>8}{f['del_dia']:>9}"
                        f"{_pesos(f['valor']):>12}{_pesos(f['promedio']):>11}")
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
        self.stdout.write(f"  {encabezado:<14}{'Carreras':>9}{'Valor':>13}{'Promedio':>12}")
        for f in filas:
            self.stdout.write(f"  {str(f[clave]):<14}{f['carreras']:>9}{_pesos(f['valor']):>13}{_pesos(f['promedio']):>12}")
