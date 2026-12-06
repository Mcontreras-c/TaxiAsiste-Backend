from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.utils import timezone
from rest_framework.decorators import action
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.viewsets import ModelViewSet, ReadOnlyModelViewSet

from .confirmacion import RequiereConfirmacion, bloqueado, emitir_token, verificar_password
from taxiasiste.reportes.auditoria import AuditaEdicion, registrar
from taxiasiste.utils import campos, segundo_plano
from taxiasiste.utils.seguridad import LimiteCodigoRecuperacion, LimiteRecuperacion

from .bajas import BajaError, dar_de_baja_usuario, reactivar_usuario
from . import recuperacion
from .emails import (
    enviar_aviso_cambio_correo, enviar_aviso_clave_restablecida, enviar_codigo_recuperacion,
    enviar_credenciales_iniciales, enviar_credenciales_reenviadas,
)
from .models import Rol, Usuario
from .passwords import generar_clave
from .permissions import EsAdministrador
from .serializers import PerfilEditarSerializer, PerfilSerializer, RolSerializer, UsuarioSerializer
from .serializers_personas import ConductorNuevoSerializer
from .sesiones import cerrar_sesiones


def _enviar_codigo_recuperacion(id_usuario):
    usuario = Usuario.objects.get(pk=id_usuario)
    codigo = recuperacion.formatear(recuperacion.generar_codigo(usuario))
    enviar_codigo_recuperacion(usuario, codigo, settings.RECUPERACION_MINUTOS)


def _avisar_clave_restablecida(id_usuario):
    enviar_aviso_clave_restablecida(Usuario.objects.get(pk=id_usuario))


def _correo_escrito(valor):
    return valor.strip() if isinstance(valor, str) and len(valor) <= 100 else ''


def _anotar_recuperacion(request, usuario, evento, motivo):
    """
    Deja en el historial los pasos de "olvide mi clave". Se anota igual exista o no la cuenta (asi
    no hay diferencia de tiempo que delate cuales existen) y nunca se guarda el correo ni el codigo escritos.
    """
    cuenta = usuario.username if usuario else 'cuenta que no existe'
    registrar(request, 'USUARIO', usuario.pk if usuario else 0, evento, detalle=f'{cuenta} · {motivo}')


class RolViewSet(ReadOnlyModelViewSet):
    queryset = Rol.objects.filter(activo=1)
    serializer_class = RolSerializer
    permission_classes = [EsAdministrador]


class UsuarioViewSet(AuditaEdicion, ModelViewSet):
    auditoria_tipo = 'USUARIO'
    auditoria_campos = ('username', 'email', 'nombre', 'apellido', 'estado')

    # select_related('socio'): reverse OneToOne (Socio.usuario) -- evita una
    # query aparte por fila cuando UsuarioSerializer.get_nombre_completo
    # busca el socio vinculado de cada usuario en el listado.
    queryset = Usuario.objects.select_related('rol', 'socio').all()
    serializer_class = UsuarioSerializer
    # Sin DELETE (405): una cuenta se da de baja (INACTIVO), nunca se borra, para
    # no perder el historial. Ver dar_de_baja / reactivar.
    http_method_names = ['get', 'post', 'put', 'patch', 'head', 'options']

    # Acciones que, ademas de ser de Administrador, exigen haber confirmado la clave hace poco.
    ACCIONES_CONFIRMADAS = ('update', 'partial_update', 'resetear_password', 'reenviar_credenciales',
                            'dar_de_baja', 'reactivar')

    def get_permissions(self):
        if self.action in ('olvide_password', 'restablecer_password'):
            return [AllowAny()]
        if self.action in self.ACCIONES_CONFIRMADAS:
            return [EsAdministrador(), RequiereConfirmacion()]
        if self.action in ('list', 'retrieve', 'create', 'destroy', 'crear_conductor', 'historial'):
            return [EsAdministrador()]
        return [IsAuthenticated()]

    def get_throttles(self):
        if self.action == 'olvide_password':
            return [LimiteRecuperacion()]
        if self.action == 'restablecer_password':
            return [LimiteCodigoRecuperacion()]
        return super().get_throttles()

    @action(detail=False, methods=['post'])
    def confirmar_identidad(self, request):
        """
        Vuelve a pedir la clave para las acciones sensibles. Devuelve un permiso
        firmado de vida corta (header X-Confirmacion). 5 claves incorrectas
        seguidas bloquean el paso unos minutos.
        """
        if bloqueado(request.user):
            registrar(request, 'USUARIO', request.user.pk, 'CONFIRMACION_BLOQUEADA',
                      detalle='Intento de confirmar con la cuenta bloqueada por demasiados fallos')
            return Response({'detail': 'Demasiados intentos. Espera unos minutos.'}, status=429)
        password = request.data.get('password')
        if not verificar_password(request.user, password if isinstance(password, str) else ''):
            registrar(request, 'USUARIO', request.user.pk, 'CONFIRMACION_FALLIDA', detalle='Contraseña incorrecta')
            return Response({'detail': 'Contraseña incorrecta.'}, status=400)
        return Response({'token': emitir_token(request.user), 'expira_en': settings.CONFIRMACION_SEGUNDOS})

    @action(detail=False, methods=['post'])
    def crear_conductor(self, request):
        """Alta completa de un conductor (socio + vehiculo + cuenta) en una sola operacion."""
        entrada = ConductorNuevoSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        usuario, socio, movil, clave = entrada.save()
        correo_enviado = enviar_credenciales_iniciales(usuario, clave)
        registrar(request, 'USUARIO', usuario.pk, 'CONDUCTOR_CREADO',
                  detalle=f'{socio.nombre} {socio.apellido} ({campos.formatear_rut(socio.rut)}), vehículo {movil.patente}; '
                          f'credenciales {"enviadas" if correo_enviado else "NO enviadas"} a {usuario.email}')
        from taxiasiste.moviles.serializers import MovilSerializer
        from taxiasiste.socios.serializers import SocioSerializer
        return Response({
            'usuario': UsuarioSerializer(usuario).data,
            'socio': SocioSerializer(socio).data,
            'movil': MovilSerializer(movil, context={'request': request}).data,
            'correo_enviado': correo_enviado,
        }, status=201)

    def perform_create(self, serializer):
        usuario = serializer.save()
        registrar(self.request, 'USUARIO', usuario.pk, 'CREADO',
                  detalle=f'{usuario.username} ({usuario.rol.nombre_rol}), credenciales a {usuario.email}')

    @action(detail=True, methods=['get'])
    def historial(self, request, pk=None):
        """Quien hizo que sobre esta persona: su cuenta, su ficha, sus vehiculos y sus cuotas. Solo Administrador."""
        from django.db.models import Q
        from taxiasiste.reportes.models import HistorialEvento
        from taxiasiste.reportes.serializers import HistorialEventoSerializer

        usuario = self.get_object()
        criterio = Q(entidad_tipo='USUARIO', entidad_id=usuario.pk)
        socio = PerfilSerializer.socio_de(usuario)
        if socio:
            criterio |= Q(entidad_tipo='SOCIO', entidad_id=socio.pk)
            criterio |= Q(entidad_tipo='MOVIL', entidad_id__in=list(socio.moviles.values_list('pk', flat=True)))
            criterio |= Q(entidad_tipo='CUOTA', entidad_id__in=list(socio.cuotas.values_list('pk', flat=True)))
        eventos = HistorialEvento.objects.select_related('usuario').filter(criterio).order_by('-fecha_hora')[:200]
        return Response(HistorialEventoSerializer(eventos, many=True).data)

    @action(detail=True, methods=['post'])
    def dar_de_baja(self, request, pk=None):
        """Deja la cuenta INACTIVA (no borra). Si es la de un conductor, da de baja al socio completo."""
        usuario = self.get_object()
        try:
            dar_de_baja_usuario(usuario, request.user)
        except BajaError as e:
            return Response({'detail': e.detail}, status=409)
        registrar(request, 'USUARIO', usuario.pk, 'BAJA', anterior='ACTIVO', nuevo='INACTIVO', detalle=usuario.username)
        usuario.refresh_from_db()
        return Response(UsuarioSerializer(usuario).data)

    @action(detail=True, methods=['post'])
    def reactivar(self, request, pk=None):
        """Vuelve a dejar ACTIVA una cuenta dada de baja."""
        usuario = self.get_object()
        try:
            reactivar_usuario(usuario)
        except BajaError as e:
            return Response({'detail': e.detail}, status=409)
        registrar(request, 'USUARIO', usuario.pk, 'REACTIVADO', anterior='INACTIVO', nuevo='ACTIVO', detalle=usuario.username)
        usuario.refresh_from_db()
        return Response(UsuarioSerializer(usuario).data)

    @action(detail=False, methods=['get'])
    def me(self, request):
        """Devuelve el perfil del usuario autenticado."""
        serializer = UsuarioSerializer(request.user)
        return Response(serializer.data)

    @action(detail=False, methods=['get', 'patch'], url_path='mi_perfil')
    def mi_perfil(self, request):
        """
        Perfil de la propia cuenta. GET lo muestra; PATCH deja cambiar SOLO el
        correo y el telefono (nombre, RUT, usuario, rol y estado los maneja un
        administrador). Cambiar el correo exige la clave actual y avisa al
        correo anterior. Un Conductor guarda su telefono en su ficha de socio.
        """
        usuario = request.user
        if request.method == 'GET':
            return Response(PerfilSerializer(usuario).data)

        entrada = PerfilEditarSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        datos = entrada.validated_data

        correo_anterior = usuario.email
        correo_nuevo = datos.get('email')
        cambia_correo = correo_nuevo is not None and correo_nuevo.lower() != (correo_anterior or '').lower()

        if cambia_correo:
            if not check_password(datos.get('password_actual', ''), usuario.password_hash):
                return Response({'detail': 'Para cambiar el correo debes ingresar tu contraseña actual.'}, status=400)
            if Usuario.objects.filter(email__iexact=correo_nuevo).exclude(pk=usuario.pk).exists():
                return Response({'detail': 'Ese correo ya está en uso por otra cuenta.'}, status=400)
            usuario.email = correo_nuevo
            usuario.save(update_fields=['email'])

        if 'telefono' in datos:
            socio = PerfilSerializer.socio_de(usuario)
            if socio:
                socio.telefono = datos['telefono']
                socio.save(update_fields=['telefono'])
            else:
                usuario.telefono = datos['telefono']
                usuario.save(update_fields=['telefono'])

        if cambia_correo and correo_anterior:
            enviar_aviso_cambio_correo(usuario, correo_anterior, correo_nuevo)

        return Response(PerfilSerializer(usuario).data)

    @action(detail=False, methods=['post'])
    def cambiar_password(self, request):
        """
        El usuario autenticado cambia su propia contraseña (pide la actual). Cierra la sesion
        en todos los dispositivos, incluido este: hay que ingresar con la clave nueva.
        """
        actual = request.data.get('password_actual', '')
        nueva = request.data.get('password_nueva', '')

        if not actual or not nueva or not isinstance(actual, str):
            return Response({'detail': 'password_actual y password_nueva son requeridos.'}, status=400)
        campos.dato(request.data, 'password_nueva', campos.password_nueva)

        usuario = request.user
        if not check_password(actual, usuario.password_hash):
            return Response({'detail': 'La contraseña actual no es correcta.'}, status=400)

        usuario.password_hash = make_password(nueva)
        usuario.save(update_fields=['password_hash'])
        cerrar_sesiones(usuario)
        return Response({'detail': 'Contraseña actualizada. Vuelve a ingresar con la nueva.'})

    @action(detail=True, methods=['post'])
    def resetear_password(self, request, pk=None):
        """Un Administrador resetea la contraseña de cualquier usuario, sin pedir la actual."""
        nueva = campos.dato(request.data, 'password_nueva', campos.password_nueva, requerido=True)

        usuario = self.get_object()
        usuario.password_hash = make_password(nueva)
        usuario.save(update_fields=['password_hash'])
        cerrar_sesiones(usuario)
        registrar(request, 'USUARIO', usuario.pk, 'CLAVE_RESETEADA', detalle=usuario.username)
        return Response({'detail': f'Contraseña de {usuario.username} actualizada correctamente.'})

    @action(detail=True, methods=['post'])
    def reenviar_credenciales(self, request, pk=None):
        """
        Un Administrador genera una clave nueva para una cuenta existente y se
        la manda por correo (con el link de la app o del panel segun el rol).
        La clave nunca se devuelve ni se muestra: solo viaja por el correo.
        """
        usuario = self.get_object()
        if not usuario.email:
            return Response({'detail': 'Este usuario no tiene correo registrado.'}, status=400)

        clave = generar_clave()
        clave_anterior = usuario.password_hash
        usuario.password_hash = make_password(clave)
        usuario.save(update_fields=['password_hash'])

        if not enviar_credenciales_reenviadas(usuario, clave):
            # Si el correo no salio, se restaura la clave anterior: sino la
            # persona quedaria con una clave que nadie conoce.
            usuario.password_hash = clave_anterior
            usuario.save(update_fields=['password_hash'])
            return Response(
                {'detail': 'No se pudo enviar el correo. La clave no se modificó.'},
                status=502,
            )
        cerrar_sesiones(usuario)  # solo con el correo ya enviado: si no salio, nada cambia
        registrar(request, 'USUARIO', usuario.pk, 'CREDENCIALES_REENVIADAS', detalle=f'Enviadas a {usuario.email}')
        return Response({'detail': f'Credenciales enviadas a {usuario.email}.'})

    @action(detail=False, methods=['post'])
    def olvide_password(self, request):
        """
        Paso 1 de "olvide mi contrasena" (publico): manda un codigo al correo. NO cambia la clave: eso
        pasa en restablecer_password, cuando la persona escribe el codigo. Siempre responde lo mismo,
        exista o no el correo, para no filtrar que correos estan registrados.
        """
        email = _correo_escrito(request.data.get('email'))
        mensaje_generico = ('Si la casilla de correo existe, te llegará un correo con un código '
                            'para crear una contraseña nueva.')
        if not email:
            return Response({'detail': mensaje_generico})

        usuario = Usuario.objects.filter(email__iexact=email, estado='ACTIVO').first()
        if usuario is None:
            motivo = 'sin cuenta activa con ese correo'
        elif recuperacion.permitir_envio(usuario):
            # En segundo plano: la respuesta tarda lo mismo exista o no el correo.
            segundo_plano.encolar(_enviar_codigo_recuperacion, usuario.pk)
            motivo = 'código enviado'
        else:
            motivo = 'ya se había enviado un código hace poco'
        _anotar_recuperacion(request, usuario, 'RECUPERACION_SOLICITADA', motivo)
        return Response({'detail': mensaje_generico})

    @action(detail=False, methods=['post'])
    def restablecer_password(self, request):
        """
        Paso 2 (publico): con el correo, el codigo que llego a el y la clave nueva que elige la persona.
        Cierra las sesiones abiertas de la cuenta. El codigo sirve una sola vez.
        """
        email = _correo_escrito(request.data.get('email'))
        if recuperacion.bloqueado(request, email):
            return Response({'detail': 'Demasiados intentos. Espera unos minutos.'}, status=429)

        nueva = campos.dato(request.data, 'password_nueva', campos.password_nueva, requerido=True)
        codigo = recuperacion.normalizar_codigo(request.data.get('codigo'))
        usuario = Usuario.objects.filter(email__iexact=email, estado='ACTIVO').first() if email else None

        if usuario is None or codigo is None or not recuperacion.codigo_valido(usuario, codigo):
            fallos = recuperacion.registrar_fallo(request, email)
            _anotar_recuperacion(request, usuario, 'RECUPERACION_FALLIDA', 'código incorrecto o vencido')
            if fallos == settings.RECUPERACION_MAX_INTENTOS:
                # Una sola vez, al llegar al tope: los intentos ya frenados no se registran.
                _anotar_recuperacion(request, usuario, 'RECUPERACION_PAUSADA', f'{fallos} intentos seguidos')
            return Response({'detail': 'El código es incorrecto o ya venció.'}, status=400)

        usuario.password_hash = make_password(nueva)
        usuario.save(update_fields=['password_hash'])
        cerrar_sesiones(usuario)
        recuperacion.limpiar_fallos(request, email)
        _anotar_recuperacion(request, usuario, 'CLAVE_RECUPERADA', 'clave cambiada con el código del correo')
        segundo_plano.encolar(_avisar_clave_restablecida, usuario.pk)
        return Response({'detail': 'Contraseña actualizada. Ya puedes ingresar con la nueva.'})

    @action(detail=False, methods=['get'])
    def perfil_conductor(self, request):
        """Datos del conductor: socio, móvil, solicitudes del día y cuotas."""
        from taxiasiste.socios.models import Socio, Cuota
        from taxiasiste.socios.serializers import SocioSerializer, CuotaSerializer
        from taxiasiste.moviles.models import Movil
        from taxiasiste.moviles.serializers import MovilSerializer
        from taxiasiste.solicitudes.models import Solicitud
        from taxiasiste.solicitudes.serializers import SolicitudListSerializer

        try:
            socio = Socio.objects.get(usuario=request.user)
        except Socio.DoesNotExist:
            return Response({'error': 'No tienes un socio vinculado a tu usuario.'}, status=404)

        movil = Movil.objects.filter(socio=socio).first()

        from django.db.models import Q

        hoy = timezone.now().date()
        solicitudes_hoy = []
        if movil:
            # Incluye lo del dia (por fecha del pedido) y ademas cualquier viaje
            # activo del movil sin importar cuando se creo la solicitud original.
            solicitudes_hoy = Solicitud.objects.filter(
                Q(fecha_hora__date=hoy) | Q(estado__in=['ASIGNADO', 'EN_CURSO']),
                movil=movil,
            ).order_by('-fecha_hora')

        cuotas = Cuota.objects.filter(socio=socio).order_by('-periodo')

        return Response({
            'socio':          SocioSerializer(socio).data,
            'movil':          MovilSerializer(movil, context={'request': request}).data if movil else None,
            'solicitudes_hoy': SolicitudListSerializer(solicitudes_hoy, many=True, context={'request': request}).data,
            'cuotas':         CuotaSerializer(cuotas, many=True).data,
            'fecha':          hoy.isoformat(),
        })
