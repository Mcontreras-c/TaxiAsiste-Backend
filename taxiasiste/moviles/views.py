from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.viewsets import ModelViewSet, ReadOnlyModelViewSet

from taxiasiste.reportes.auditoria import AuditaEdicion, registrar
from taxiasiste.usuarios.confirmacion import RequiereConfirmacion
from taxiasiste.usuarios.permissions import EsAdministrador, con_rol, rol_de

from . import bloqueo, fila_logic, geocerca
from .models import SEGUNDOS_ONLINE, FilaBase, Movil, UbicacionActual
from .permissions import EsPropietarioDelMovilOStaff
from .serializers import FilaBaseSerializer, MovilSerializer, UbicacionActualSerializer

class MovilViewSet(AuditaEdicion, ModelViewSet):
    auditoria_tipo = 'MOVIL'
    auditoria_campos = ('patente', 'marca', 'modelo', 'anio', 'color', 'estado_operativo', 'socio_id')
    queryset = Movil.objects.select_related('socio', 'ubicacion_actual').order_by('patente')
    serializer_class = MovilSerializer
    permission_classes = [IsAuthenticated, EsPropietarioDelMovilOStaff]

    def get_permissions(self):
        # Editar, bloquear o borrar un vehiculo exige confirmar la clave; las acciones
        # operativas (ubicacion, conectar, desconectar) no.
        # La ficha del vehiculo (crear, editar, bloquear, borrar) es del Administrador.
        if self.action == 'create':
            return [IsAuthenticated(), EsAdministrador()]
        if self.action in ('update', 'partial_update', 'destroy'):
            return [IsAuthenticated(), EsAdministrador(), RequiereConfirmacion()]
        return super().get_permissions()

    @action(detail=False, methods=['get'])
    def disponibles(self, request):
        """Lista móviles con estado DISPONIBLE."""
        qs = self.queryset.filter(estado_operativo='DISPONIBLE').exclude(socio__estado_socio='BLOQUEADO')
        return Response(self.get_serializer(qs, many=True).data)

    @action(detail=True, methods=['post'])
    def ubicacion(self, request, pk=None):
        """Recibe la posición GPS del conductor (REST puro; Central la ve via polling a /api/ubicaciones/)."""
        movil = self.get_object()
        serializer = UbicacionActualSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        UbicacionActual.objects.update_or_create(
            movil=movil,
            defaults={**serializer.validated_data, 'actualizado_en': timezone.now()},
        )
        return Response(self.get_serializer(movil).data, status=status.HTTP_200_OK)

    @action(detail=True, methods=['post'])
    def desconectar(self, request, pk=None):
        """El conductor cierra sesion / sale de servicio → móvil pasa a INACTIVO."""
        movil = self.get_object()
        if movil.estado_operativo != 'BLOQUEADO':  # salir de la app no levanta un bloqueo
            movil.estado_operativo = 'INACTIVO'
            movil.save(update_fields=['estado_operativo'])
        return Response(self.get_serializer(movil).data, status=status.HTTP_200_OK)

    @action(detail=True, methods=['post'])
    def conectar(self, request, pk=None):
        """El conductor inicia sesion / vuelve a servicio → móvil pasa a
        DISPONIBLE, salvo que tenga un viaje ASIGNADO o EN_CURSO: la app llama
        a esto cada vez que arranca el ConductorProvider (login, o simplemente
        reabrir la app), y si el conductor lo hace en medio de un viaje esto
        no puede pisarle el EN_SERVICIO/EN_VIAJE que puso cambiar_estado — si
        no, el mapa de Central lo vuelve a mostrar verde ("libre") con un
        viaje activo."""
        movil = self.get_object()
        solicitud_activa = (
            movil.solicitudes.filter(estado__in=['ASIGNADO', 'EN_CURSO'])
            .order_by('-fecha_hora')
            .first()
        )
        # Bloqueado no se conecta; si lleva un viaje, puede reabrir la app para terminarlo.
        if movil.estado_operativo == 'BLOQUEADO' or (solicitud_activa is None and bloqueo.esta_bloqueado(movil)):
            if movil.estado_operativo == 'DISPONIBLE':
                movil.estado_operativo = 'INACTIVO'
                movil.save(update_fields=['estado_operativo'])
            detalle = (bloqueo.mensaje_conductor(movil.socio, 'conectarte') if rol_de(request) == 'Conductor'
                       else f'El móvil {movil.patente} está bloqueado y no puede trabajar.')
            return Response({'detail': detalle}, status=status.HTTP_403_FORBIDDEN)
        if solicitud_activa is None:
            movil.estado_operativo = 'DISPONIBLE'
        elif solicitud_activa.estado == 'EN_CURSO':
            movil.estado_operativo = 'EN_VIAJE'
        else:
            movil.estado_operativo = 'EN_SERVICIO'
        movil.save(update_fields=['estado_operativo'])
        return Response(self.get_serializer(movil).data, status=status.HTTP_200_OK)


class FilaBaseViewSet(ModelViewSet):
    serializer_class = FilaBaseSerializer

    def get_permissions(self):
        if self.action in ('create', 'retirar'):
            return [IsAuthenticated(), con_rol('Administrador', 'Central', 'Paletero', 'Conductor')()]
        if self.action in ('llamar', 'anotar', 'disponibles'):
            return [IsAuthenticated(), con_rol('Administrador', 'Central', 'Paletero')()]
        if self.action in ('update', 'partial_update', 'destroy'):
            return [IsAuthenticated(), EsAdministrador()]
        return [IsAuthenticated()]  # confirmar valida ademas que el movil sea propio

    def _exigir_movil_propio(self, movil):
        """Un conductor solo mete o saca de la fila su propio movil."""
        if rol_de(self.request) != 'Conductor':
            return
        if movil.socio.usuario_id != self.request.user.id_usuario:
            raise PermissionDenied({'detail': 'Solo puedes operar tu propio móvil.'})

    def get_queryset(self):
        """
        En el listado, por defecto muestra solo los EN_ESPERA (?todos=1 para el
        historial completo). Las acciones sobre un registro puntual (retrieve,
        llamar, retirar) buscan por id_fila en TODOS los estados — si no, un
        movil en LLAMADO nunca se podria retirar porque ya no matchea el
        filtro EN_ESPERA de la lista, y la accion nunca se aplica (queda
        pegado para siempre).
        """
        qs = FilaBase.objects.select_related('movil__socio').order_by('posicion')
        if self.action == 'list':
            params = self.request.query_params
            if params.get('vigentes') == '1':
                # Lo que las pantallas necesitan: las dos filas y quienes salieron hace poco (para avisar por
                # que salieron). Sin el historial completo, que crece cada dia y se pedia cada pocos segundos.
                desde = timezone.now() - timedelta(minutes=settings.FILA_SALIDAS_RECIENTES_MIN)
                return qs.filter(Q(estado__in=['EN_ESPERA', 'LLAMADO']) | Q(estado='RETIRADO', fecha_salida__gte=desde))
            if params.get('todos', '0') != '1':
                return qs.filter(estado='EN_ESPERA')
        return qs

    def list(self, request, *args, **kwargs):
        bloqueo.retirar_de_la_fila()
        # Los llamados que se quedaron sin confirmar pasan al final (o se retiran) al
        # leer la fila, sin esperar a la siguiente pasada del comando programado
        # (que corre cada minuto): el plazo de 3 minutos queda exacto para el paletero
        # y para el conductor, que consultan la fila cada pocos segundos.
        fila_logic.procesar_llamados_vencidos()
        return super().list(request, *args, **kwargs)

    def retrieve(self, request, *args, **kwargs):
        bloqueo.retirar_de_la_fila()
        fila_logic.procesar_llamados_vencidos()
        return super().retrieve(request, *args, **kwargs)

    def perform_create(self, serializer):
        """Asigna la posición automáticamente al ingresar a la fila.

        Un móvil no puede tener dos entradas activas a la vez (evita duplicados
        por doble-tap o reintentos de red en 'Entrar a la fila').
        """
        movil = serializer.validated_data['movil']
        self._exigir_movil_propio(movil)
        if bloqueo.esta_bloqueado(movil):
            # La deuda solo se le dice al propio conductor.
            detalle = (bloqueo.mensaje_conductor(movil.socio, 'entrar a la fila') if rol_de(self.request) == 'Conductor'
                       else 'Este móvil está bloqueado y no puede entrar a la fila.')
            raise serializers.ValidationError({'detail': detalle})
        ya_activo = FilaBase.objects.filter(movil=movil, estado__in=['EN_ESPERA', 'LLAMADO']).exists()
        if ya_activo:
            raise serializers.ValidationError({'detail': 'Este móvil ya está en la fila.'})
        if rol_de(self.request) == 'Conductor':
            geocerca.exigir_estar_en_la_base(movil, self.request.data)

        ultima = (
            FilaBase.objects.filter(estado='EN_ESPERA')
            .order_by('-posicion')
            .values_list('posicion', flat=True)
            .first()
        )
        serializer.save(posicion=(ultima or 0) + 1, fecha_ingreso=timezone.now())

    @action(detail=True, methods=['post'])
    def llamar(self, request, pk=None):
        """
        Paletero hace avanzar un móvil de la base a la salida del hospital → estado LLAMADO.

        Solo se puede llamar al primero de la base (orden de llegada). La salida tiene
        FILA_SALIDA_CUPOS cupos y un llamado ya ocupa uno, aunque todavía no haya confirmado
        "Voy": se pueden llamar 2 o 3 a la vez si hay cupos libres, no más.
        """
        bloqueo.retirar_de_la_fila()
        # Los llamados que no respondieron a tiempo vuelven a la base y liberan su cupo.
        fila_logic.procesar_llamados_vencidos()
        with transaction.atomic():
            # Bloquea la fila activa: dos llamados simultáneos no pueden pasarse del tope.
            list(FilaBase.objects.select_for_update().filter(estado__in=['EN_ESPERA', 'LLAMADO']))
            entrada = self.get_object()
            if entrada.motivo_salida == 'bloqueado':
                return Response(
                    {'detail': 'Este móvil está bloqueado y salió de la fila.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if entrada.estado != 'EN_ESPERA':
                return Response(
                    {'detail': f'No se puede llamar un móvil en estado {entrada.estado}.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            # El orden de llegada se respeta siempre: solo se llama al primero de la base.
            primero = fila_logic.primero_de_la_base()
            if primero is not None and primero.pk != entrada.pk:
                return Response(
                    {'detail': f'Se llama en orden de llegada: el siguiente es {primero.movil.patente}.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            cupos = settings.FILA_SALIDA_CUPOS
            if fila_logic.ocupados_salida() >= cupos:
                return Response(
                    {'detail': f'La salida del hospital ya tiene sus {cupos} cupos ocupados. '
                               'Espera a que salga un móvil para llamar a otro.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            entrada.estado = 'LLAMADO'
            entrada.fecha_llamado = timezone.now()
            entrada.confirmado_en = None  # un llamado nuevo empieza sin confirmar (parte el plazo de "Voy")
            entrada.save(update_fields=['estado', 'fecha_llamado', 'confirmado_en'])
        return Response(self.get_serializer(entrada).data)

    @action(detail=False, methods=['get'], url_path='geocerca')
    def configuracion_geocerca(self, request):
        """Lo que la app necesita para saber si puede ofrecer 'Entrar a la fila' donde está el conductor."""
        return Response(geocerca.configuracion())

    @action(detail=False, methods=['get'])
    def disponibles(self, request):
        """Móviles que el paletero puede anotar en la paleta: sin bloqueo, sin carrera y fuera de las dos filas."""
        en_fila = FilaBase.objects.filter(estado__in=['EN_ESPERA', 'LLAMADO']).values('movil_id')
        moviles = (Movil.objects.select_related('socio')
                   .exclude(bloqueo.filtro_bloqueados())
                   .exclude(pk__in=en_fila)
                   .exclude(estado_operativo__in=['EN_SERVICIO', 'EN_VIAJE'])
                   .order_by('patente'))
        return Response([
            {'id_movil': int(m.pk), 'patente': m.patente, 'socio_nombre': f'{m.socio.nombre} {m.socio.apellido}'.strip()}
            for m in moviles
        ])

    @action(detail=False, methods=['post'])
    def anotar(self, request):
        """
        Un móvil avisó por radio que avanzó a paleta: queda directo en la salida del hospital, ya
        confirmado, sin pasar por la base. Solo se puede con la base vacía, para que nadie le salte
        el turno a quien está esperando.
        """
        try:
            id_movil = int(request.data.get('movil'))
        except (TypeError, ValueError):
            return Response({'detail': 'Indica qué móvil avanzó a paleta.'}, status=status.HTTP_400_BAD_REQUEST)

        bloqueo.retirar_de_la_fila()
        fila_logic.procesar_llamados_vencidos()
        with transaction.atomic():
            list(FilaBase.objects.select_for_update().filter(estado__in=['EN_ESPERA', 'LLAMADO']))
            movil = Movil.objects.select_for_update().filter(pk=id_movil).first()
            error = None
            if movil is None:
                error = 'Ese móvil no existe.'
            elif bloqueo.esta_bloqueado(movil):
                error = 'Este móvil está bloqueado y no puede entrar a la paleta.'
            elif movil.estado_operativo in ('EN_SERVICIO', 'EN_VIAJE'):
                error = 'Este móvil tiene una carrera en curso.'
            elif FilaBase.objects.filter(movil=movil, estado__in=['EN_ESPERA', 'LLAMADO']).exists():
                error = 'Este móvil ya está en la fila.'
            elif FilaBase.objects.filter(estado='EN_ESPERA').exists():
                error = 'Hay móviles esperando en la base. Pide al siguiente en vez de anotar uno directo.'
            elif fila_logic.ocupados_salida() >= settings.FILA_SALIDA_CUPOS:
                error = 'La paleta está llena. Despacha un móvil antes de anotar otro.'
            if error:
                return Response({'detail': error}, status=status.HTTP_400_BAD_REQUEST)

            # Las tres fechas iguales son la marca de "avanzó por radio" (ver FilaBaseSerializer.get_directo).
            ahora = timezone.now()
            entrada = FilaBase.objects.create(
                movil=movil, posicion=1, estado='LLAMADO',
                fecha_ingreso=ahora, fecha_llamado=ahora, confirmado_en=ahora,
            )
        registrar(request, 'FILA_BASE', entrada.pk, 'ANOTADO_EN_PALETA', nuevo='LLAMADO',
                  detalle=f'Móvil {movil.patente} anotado directo en la paleta')
        return Response(self.get_serializer(entrada).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'])
    def confirmar(self, request, pk=None):
        """
        El conductor llamado pulsa "Voy". Solo el dueño del móvil. Si el plazo
        (FILA_LLAMADO_SEGUNDOS) ya se agotó, la consecuencia se aplica y responde 409.
        """
        bloqueo.retirar_de_la_fila()
        entrada = self.get_object()
        socio = getattr(request.user, 'socio', None)
        if socio is None or entrada.movil.socio_id != socio.id_socio:
            return Response(
                {'detail': 'Solo el conductor de este móvil puede confirmar.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        if entrada.motivo_salida == 'bloqueado':
            return Response(
                {'detail': 'Quedaste bloqueado y saliste de la fila.'},
                status=status.HTTP_409_CONFLICT,
            )

        entrada, resultado = fila_logic.confirmar_llamado(entrada.pk)
        if resultado == 'vencido':
            mensaje = (
                'Se agotó el tiempo para confirmar y saliste de la fila.'
                if entrada.estado == 'RETIRADO'
                else 'Se agotó el tiempo para confirmar: pasaste al final de la fila.'
            )
            return Response({'detail': mensaje}, status=status.HTTP_409_CONFLICT)
        if resultado == 'no_llamado':
            return Response(
                {'detail': 'Este móvil no está llamado.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(self.get_serializer(entrada).data)

    @action(detail=True, methods=['post'])
    def retirar(self, request, pk=None):
        """Móvil sale de la base → estado RETIRADO."""
        entrada = self.get_object()
        self._exigir_movil_propio(entrada.movil)
        if entrada.estado not in ('EN_ESPERA', 'LLAMADO'):
            return Response(
                {'detail': f'No se puede retirar un móvil en estado {entrada.estado}.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        entrada.estado = 'RETIRADO'
        entrada.fecha_salida = timezone.now()
        entrada.save(update_fields=['estado', 'fecha_salida'])
        return Response(self.get_serializer(entrada).data)


class UbicacionActualViewSet(ReadOnlyModelViewSet):
    """
    Ubicacion GPS en tiempo real de los moviles, consumida por polling desde
    el frontend web (sin WebSockets). Solo lectura via API estandar (Central/
    mapa); el conductor reporta/borra su propia posicion via /mia/.
    """
    serializer_class = UbicacionActualSerializer

    def get_permissions(self):
        # El mapa de la flota: quien despacha y los conductores. 'mia' es la posicion propia.
        if self.action == 'mia':
            return [IsAuthenticated()]
        return [IsAuthenticated(), con_rol('Administrador', 'Central', 'Conductor')()]

    def get_queryset(self):
        """Solo moviles que reportaron posicion en los ultimos SEGUNDOS_ONLINE (online)."""
        limite = timezone.now() - timedelta(seconds=SEGUNDOS_ONLINE)
        queryset = (
            UbicacionActual.objects
            .select_related('movil__socio')
            .filter(actualizado_en__gte=limite)
            # Un bloqueado no esta trabajando: solo se ve mientras termina un servicio.
            .exclude(Q(movil__socio__estado_socio='BLOQUEADO')
                     & ~Q(movil__estado_operativo__in=['EN_SERVICIO', 'EN_VIAJE']))
        )

        # Un conductor con un viaje activo solo ve su propio movil: no debe
        # conocer la posicion del resto de la flota mientras trabaja. No basta
        # con ocultarlos en la app, porque este endpoint los entregaria igual.
        usuario = self.request.user
        if usuario.rol.nombre_rol == 'Conductor':
            from taxiasiste.solicitudes.models import Solicitud

            if Solicitud.objects.filter(
                movil__socio__usuario=usuario, estado__in=['ASIGNADO', 'EN_CURSO'],
            ).exists():
                queryset = queryset.filter(movil__socio__usuario=usuario)
        return queryset

    @action(detail=False, methods=['post', 'delete'], url_path='mia')
    def mia(self, request):
        """El conductor autenticado reporta (POST) o borra (DELETE) su propia ubicacion."""
        from taxiasiste.socios.models import Socio

        try:
            socio = Socio.objects.get(usuario=request.user)
            movil = Movil.objects.get(socio=socio)
        except (Socio.DoesNotExist, Movil.DoesNotExist):
            return Response({'detail': 'No tienes un movil vinculado a tu cuenta.'}, status=status.HTTP_404_NOT_FOUND)

        if request.method == 'DELETE':
            UbicacionActual.objects.filter(movil=movil).delete()
            return Response(status=status.HTTP_204_NO_CONTENT)

        serializer = UbicacionActualSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        ubicacion, _creada = UbicacionActual.objects.update_or_create(
            movil=movil,
            defaults={**serializer.validated_data, 'actualizado_en': timezone.now()},
        )
        return Response(UbicacionActualSerializer(ubicacion).data)
