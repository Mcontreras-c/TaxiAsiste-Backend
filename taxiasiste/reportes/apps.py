from django.apps import AppConfig


class ReportesConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'taxiasiste.reportes'

    def ready(self):
        from . import senales  # noqa: F401 -- registra las carreras tomadas en COTIZACIONES
