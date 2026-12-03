import uuid

from django.contrib.auth.hashers import check_password
from django.utils import timezone
from drf_spectacular.utils import OpenApiExample, extend_schema
from rest_framework import serializers, status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.tokens import RefreshToken

from taxiasiste.usuarios.emails import ROLES_APP_MOVIL
from taxiasiste.usuarios.models import Usuario
from taxiasiste.utils.seguridad import (
    LimiteIngreso, ingreso_bloqueado, limpiar_fallos_ingreso, registrar_fallo_ingreso,
)


class LoginSerializer(serializers.Serializer):
    username = serializers.CharField()
    password = serializers.CharField()
    cliente = serializers.CharField(required=False, help_text="La app movil envia 'app'; el panel web, 'web'.")


# El paletero trabaja solo con la app: no tiene pantallas en el panel web.
ROLES_SIN_PANEL_WEB = ('Paletero',)


def _credenciales_incorrectas():
    """
    Unica respuesta para todo ingreso rechazado (usuario inexistente, clave erronea, cuenta no
    activa o rol que no corresponde a esa aplicacion): a quien prueba credenciales no se le dice
    si la cuenta existe, si la clave era correcta ni que rol tiene.
    """
    return Response({'detail': 'Credenciales incorrectas.'}, status=status.HTTP_401_UNAUTHORIZED)


def _rol_permitido(rol, cliente):
    if cliente == 'app':
        return rol in ROLES_APP_MOVIL
    if cliente == 'web':
        return rol not in ROLES_SIN_PANEL_WEB
    return True


class LoginView(APIView):
    """Login contra la tabla USUARIOS. Devuelve access + refresh JWT."""
    permission_classes = [AllowAny]
    throttle_classes = [LimiteIngreso]

    @extend_schema(
        request=LoginSerializer,
        examples=[
            OpenApiExample(
                'Ejemplo',
                value={'username': 'admin', 'password': 'Admin2026!'},
                request_only=True,
            )
        ],
    )
    def post(self, request):
        username = request.data.get('username', '')
        password = request.data.get('password', '')
        username = username.strip() if isinstance(username, str) else ''

        if not username or not password or not isinstance(password, str):
            return Response(
                {'detail': 'username y password son requeridos.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Largos imposibles: no se gasta CPU comparando una clave gigante.
        if len(username) > 50 or len(password) > 128 or '\x00' in username + password:
            return _credenciales_incorrectas()

        # Igual para usuarios que existen y que no, para no revelar cuales existen.
        if ingreso_bloqueado(request, username):
            return Response(
                {'detail': 'Demasiados intentos. Espera unos minutos.'},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

        usuario = Usuario.objects.select_related('rol').filter(username=username).first()
        if usuario is None or not check_password(password, usuario.password_hash):
            registrar_fallo_ingreso(request, username)
            return _credenciales_incorrectas()
        limpiar_fallos_ingreso(request, username)

        # Se rechaza antes de crear la sesion: asi tampoco se le cierra la que tenga abierta.
        if usuario.estado != 'ACTIVO' or not _rol_permitido(usuario.rol.nombre_rol, request.data.get('cliente')):
            return _credenciales_incorrectas()

        # Sesion unica: este login invalida cualquier token emitido antes para
        # esta cuenta (otro dispositivo/pestaña con la sesion vieja quedara
        # con un 'sid' que ya no coincide y su token sera rechazado).
        sesion_id = uuid.uuid4().hex
        usuario.ultimo_acceso = timezone.now()
        usuario.sesion_actual = sesion_id
        usuario.save(update_fields=['ultimo_acceso', 'sesion_actual'])

        refresh = RefreshToken()
        refresh['user_id'] = usuario.id_usuario
        refresh['username'] = usuario.username
        refresh['rol'] = usuario.rol.nombre_rol
        refresh['sid'] = sesion_id

        return Response({
            'access': str(refresh.access_token),
            'refresh': str(refresh),
            'usuario': {
                'id_usuario': usuario.id_usuario,
                'username': usuario.username,
                'email': usuario.email,
                'rol': usuario.rol.nombre_rol,
                'estado': usuario.estado,
            },
        })


class LogoutSerializer(serializers.Serializer):
    refresh = serializers.CharField()


class LogoutView(APIView):
    """
    Invalida el refresh token del lado del servidor (blacklist) al cerrar
    sesion. Sin esto, un logout solo borraba el token en el dispositivo —
    el refresh seguia siendo valido en el backend hasta que expiraba solo
    (hasta 1 dia), asi que un token filtrado/robado de un dispositivo con
    sesion cerrada igual podia seguir usandose para pedir access tokens
    nuevos.
    """
    permission_classes = [AllowAny]

    @extend_schema(request=LogoutSerializer)
    def post(self, request):
        refresh = request.data.get('refresh')
        if not refresh:
            return Response({'detail': 'refresh es requerido.'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            RefreshToken(refresh).blacklist()
        except TokenError:
            # Ya vencido, ya en blacklist, o malformado -- el resultado que
            # le interesa al cliente (que ese token no sirva mas) ya se
            # cumple igual, asi que no hace falta que el logout falle.
            pass

        return Response(status=status.HTTP_205_RESET_CONTENT)
