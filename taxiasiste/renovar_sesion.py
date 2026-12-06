from django.core.exceptions import ImproperlyConfigured
from rest_framework.exceptions import AuthenticationFailed
from rest_framework_simplejwt.serializers import TokenRefreshSerializer
from rest_framework_simplejwt.settings import api_settings
from rest_framework_simplejwt.views import TokenRefreshView


class UsuarioTokenRefreshSerializer(TokenRefreshSerializer):
    """
    Renueva el acceso solo si la cuenta existe y sigue activa.

    simplejwt 5.5 hace esa comprobacion, pero busca la cuenta en auth.User y aqui las cuentas son
    Usuario: el error 500 que daba dejaba a todos sin poder renovar la sesion. Misma regla, contra Usuario.
    (No va en authentication.py: importar las vistas de simplejwt alli crea una importacion circular.)
    """

    def validate(self, attrs):
        from taxiasiste.usuarios.models import Usuario

        if api_settings.ROTATE_REFRESH_TOKENS:
            # La rotacion se probo y se descarto a proposito (ver settings.SIMPLE_JWT): mejor fallar
            # a la vista que ignorarla en silencio.
            raise ImproperlyConfigured('ROTATE_REFRESH_TOKENS no es compatible con UsuarioTokenRefreshSerializer.')

        refresh = self.token_class(attrs['refresh'])
        usuario = Usuario.objects.filter(id_usuario=refresh.payload.get(api_settings.USER_ID_CLAIM)).first()
        if usuario is None or usuario.estado != 'ACTIVO':
            raise AuthenticationFailed(self.error_messages['no_active_account'], 'no_active_account')
        return {'access': str(refresh.access_token)}


class UsuarioTokenRefreshView(TokenRefreshView):
    serializer_class = UsuarioTokenRefreshSerializer
