from django.core.management.base import BaseCommand

from taxiasiste.socios import cobranza


class Command(BaseCommand):
    help = (
        'Bloqueo automatico de la cuota semanal: si el plazo configurado por el Tesorero ya se '
        'cumplio, deja vencidas las cuotas sin pagar y bloquea a esos socios (una vez por semana). '
        'No hace nada si el bloqueo automatico esta apagado. Pensado para correr cada minuto.'
    )

    def handle(self, *args, **options):
        resultado = cobranza.cierre_automatico()
        if resultado:
            self.stdout.write(
                f'Cobranza: semana {resultado["periodo"]} cerrada; {resultado["cuotas_vencidas"]} cuota(s) '
                f'vencida(s), {resultado["socios_bloqueados"]} socio(s) bloqueado(s).'
            )
