from django.apps import AppConfig


class UsuariosConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'taxiasiste.usuarios'

    def ready(self):
        from . import avisos_bloqueo  # noqa: F401 -- avisa por correo cuando se bloquea una cuenta
