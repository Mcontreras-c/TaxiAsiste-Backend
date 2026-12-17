from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.viewsets import ModelViewSet

from taxiasiste.reportes.auditoria import AuditaEdicion, registrar
from taxiasiste.moviles import bloqueo
from taxiasiste.moviles.models import Movil
from taxiasiste.usuarios.permissions import EsAdminOCentral, EsAdministrador, con_rol, rol_de
from taxiasiste.utils import campos
from taxiasiste.views import _parametro_float, calcular_ruta, geocodificar_direccion

from . import agenda_conductor, reservas_logic
from .models import Pasajero, Reserva, Solicitud
from .serializers import (
    PasajeroSerializer,
    SolicitudListSerializer,
    SolicitudSerializer,
)

TRANSICIONES_VALIDAS = {
    'PENDIENTE':  ['ASIGNADO', 'CANCELADO'],
    'ASIGNADO':   ['EN_CURSO', 'CANCELADO'],
    'EN_CURSO':   ['COMPLETADO', 'CANCELADO'],
    'COMPLETADO': [],
    'CANCELADO':  [],
}


ESTADOS_SOLICITUD_VIGENTE = ('PENDIENTE', 'ASIGNADO', 'EN_CURSO')
ESTADOS_RESERVA_VIGENTE = ('PROGRAMADA', 'ASIGNADA', 'EN_CAMINO')
# Acciones que solo puede hacer un Administrador; el resto de la gestion de pasajeros
# la comparten Administrador y Central. Un conductor o un tesorero no tocan a los pasajeros.
ACCIONES_SOLO_ADMIN = {'destroy', 'administracion', 'bloquear', 'dar_de_baja', 'reactivar', 'levantar_bloqueo'}
# Lo unico que puede corregir quien no es Administrador (Central, al registrar una solicitud). El
# resto de la ficha (nombre, apellido, RUT, estado) solo lo cambia el Administrador en Clientes.
CAMPOS_EDITABLES_SIN_SER_ADMIN = {'telefono', 'direccion_frecuente'}


class PasajeroViewSet(AuditaEdicion, ModelViewSet):
    queryset = Pasajero.objects.filter(activo=1).order_by('apellido', 'nombre')
    serializer_class = PasajeroSerializer
    auditoria_tipo = 'PASAJERO'
    auditoria_campos = ('nombre', 'apellido', 'telefono', 'direccion_frecuente')

    def get_permissions(self):
        clase = EsAdministrador if self.action in ACCIONES_SOLO_ADMIN else EsAdminOCentral
        return [IsAuthenticated(), clase()]

    def perform_update(self, serializer):
        if not EsAdministrador().has_permission(self.request, self):
            # Reenviar el mismo valor no es un cambio; solo se rechaza si intenta modificarlo.
            cambia = any(
                campo not in CAMPOS_EDITABLES_SIN_SER_ADMIN and valor != getattr(serializer.instance, campo)
                for campo, valor in serializer.validated_data.items()
            )
            if cambia:
                raise PermissionDenied({'detail': 'Solo puedes cambiar el teléfono y el domicilio. El resto de los '
                                                  'datos del cliente los cambia el administrador (sección Clientes).'})
        super().perform_update(serializer)

    @staticmethod
    def _detalle(p):
        return f'{p.nombre} {p.apellido} ({campos.formatear_rut(p.rut)})'

    def _hay_viajes_vigentes(self, pasajero):
        return (Solicitud.objects.filter(pasajero=pasajero, estado__in=ESTADOS_SOLICITUD_VIGENTE).exists()
                or Reserva.objects.filter(pasajero=pasajero, estado__in=ESTADOS_RESERVA_VIGENTE).exists())

    def _dar_de_baja(self, request, pasajero):
        """Baja logica: el cliente no se borra (conserva su historial), solo deja de aparecer."""
        if self._hay_viajes_vigentes(pasajero):
            return Response(
                {'detail': 'El cliente tiene solicitudes o reservas vigentes: cancélalas antes de darlo de baja.'},
                status=status.HTTP_409_CONFLICT)
        pasajero.activo = 0
        pasajero.save(update_fields=['activo'])
        registrar(request, 'PASAJERO', pasajero.pk, 'BAJA', anterior=1, nuevo=0, detalle=self._detalle(pasajero))
        return None

    def destroy(self, request, *args, **kwargs):
        # DELETE no borra filas: es una baja logica (el historial de viajes sigue apuntando al cliente).
        pasajero = get_object_or_404(Pasajero, pk=kwargs['pk'])
        error = self._dar_de_baja(request, pasajero)
        return error or Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=False, methods=['get'])
    def administracion(self, request):
        """
        Todos los clientes (tambien los dados de baja) para la pantalla de administracion, con la
        cantidad de solicitudes y reservas de cada uno. Filtros: ?q= (RUT, nombre, apellido o telefono)
        y ?estado= activos | bloqueados | baja.
        """
        qs = Pasajero.objects.all().order_by('apellido', 'nombre')
        texto = request.query_params.get('q', '').strip()[:100]
        if texto:
            criterio = (Q(nombre__icontains=texto) | Q(apellido__icontains=texto) | Q(telefono__icontains=texto)
                        | Q(rut__icontains=texto))
            if any(c.isdigit() for c in texto):
                for variante in campos.variantes_rut(texto):
                    criterio |= Q(rut__icontains=variante)
            qs = qs.filter(criterio)
        estado = request.query_params.get('estado', '').strip()
        if estado == 'activos':
            qs = qs.filter(activo=1, bloqueado_domicilio=0)
        elif estado == 'bloqueados':
            qs = qs.filter(activo=1, bloqueado_domicilio=1)
        elif estado == 'baja':
            qs = qs.filter(activo=0)
        sol = {int(r['pasajero']): r['n'] for r in
               Solicitud.objects.filter(pasajero__isnull=False).values('pasajero').annotate(n=Count('pk'))}
        res = {int(r['pasajero']): r['n'] for r in
               Reserva.objects.filter(pasajero__isnull=False).values('pasajero').annotate(n=Count('pk'))}
        datos = PasajeroSerializer(qs, many=True).data
        for d in datos:
            d['solicitudes'] = sol.get(int(d['id_pasajero']), 0)
            d['reservas'] = res.get(int(d['id_pasajero']), 0)
        return Response(datos)

    @action(detail=True, methods=['post'])
    def bloquear(self, request, pk=None):
        """Bloquea al cliente para pedir moviles a domicilio (un administrador lo levanta despues)."""
        pasajero = get_object_or_404(Pasajero, pk=pk)
        if pasajero.bloqueado_domicilio:
            return Response(PasajeroSerializer(pasajero).data)
        motivo = campos.dato(request.data, 'motivo', campos.texto_libre, maximo=300)
        pasajero.bloqueado_domicilio = 1
        pasajero.save(update_fields=['bloqueado_domicilio'])
        registrar(request, 'PASAJERO', pasajero.pk, 'BLOQUEADO', anterior=0, nuevo=1,
                  detalle=self._detalle(pasajero) + (f' · motivo: {motivo}' if motivo else ''))
        return Response(PasajeroSerializer(pasajero).data)

    @action(detail=True, methods=['post'])
    def dar_de_baja(self, request, pk=None):
        pasajero = get_object_or_404(Pasajero, pk=pk)
        error = self._dar_de_baja(request, pasajero)
        return error or Response(PasajeroSerializer(pasajero).data)

    @action(detail=True, methods=['post'])
    def reactivar(self, request, pk=None):
        pasajero = get_object_or_404(Pasajero, pk=pk)
        if not pasajero.activo:
            pasajero.activo = 1
            pasajero.save(update_fields=['activo'])
            registrar(request, 'PASAJERO', pasajero.pk, 'REACTIVADO', anterior=0, nuevo=1,
                      detalle=self._detalle(pasajero))
        return Response(PasajeroSerializer(pasajero).data)

    @action(detail=False, methods=['get'])
    def con_incumplimientos(self, request):
        """
        Pasajeros que no se presentaron a alguna reserva, los mas reincidentes
        primero (para la vista de incumplimientos de Central). Incluye a los
        bloqueados para pedir moviles a domicilio.
        """
        qs = Pasajero.objects.filter(incumplimientos__gt=0).order_by('-bloqueado_domicilio', '-incumplimientos', 'apellido')
        return Response(PasajeroSerializer(qs, many=True).data)

    @action(detail=True, methods=['post'])
    def levantar_bloqueo(self, request, pk=None):
        """Un administrador levanta el bloqueo de un pasajero y reinicia su contador de incumplimientos."""
        pasajero = get_object_or_404(Pasajero, pk=pk)
        registrar(request, 'PASAJERO', pasajero.pk, 'BLOQUEO_LEVANTADO', anterior=pasajero.incumplimientos,
                  nuevo=0, detalle=self._detalle(pasajero))
        pasajero.incumplimientos = 0
        pasajero.bloqueado_domicilio = 0
        pasajero.save(update_fields=['incumplimientos', 'bloqueado_domicilio'])
        return Response(PasajeroSerializer(pasajero).data)

    @action(detail=False, methods=['get'])
    def buscar_rut(self, request):
        """Autocompletar por RUT en la central."""
        rut = request.query_params.get('rut', '').strip()[:20]
        if not campos.limpiar_rut(rut):
            return Response(
                {'detail': 'Parámetro rut requerido.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        criterio = Q()
        for variante in campos.variantes_rut(rut):
            criterio |= Q(rut__icontains=variante)
        qs = self.queryset.filter(criterio)
        return Response(PasajeroSerializer(qs, many=True).data)


class SolicitudViewSet(ModelViewSet):
    queryset = Solicitud.objects.select_related(
        'pasajero', 'movil', 'usuario_central'
    ).order_by('-fecha_hora')
    serializer_class = SolicitudSerializer

    def get_permissions(self):
        if self.action == 'pendientes':
            # El paletero solo cuenta cuantas hay: el serializer no le entrega datos del pasajero.
            return [IsAuthenticated(), con_rol('Administrador', 'Central', 'Conductor', 'Paletero')()]
        if self.action in ('pendientes_con_distancia', 'cambiar_estado'):
            return [IsAuthenticated(), con_rol('Administrador', 'Central', 'Conductor')()]
        if self.action == 'destroy':
            return [IsAuthenticated(), EsAdministrador()]
        return [IsAuthenticated(), EsAdminOCentral()]

    def get_serializer_class(self):
        if self.action == 'list':
            return SolicitudListSerializer
        return SolicitudSerializer

    def perform_create(self, serializer):
        """
        Un pasajero bloqueado por incumplimientos no puede pedir un movil a
        domicilio (telefono/app); en el hospital (PRESENCIAL) si.

        Geocodifica el origen al crear -- best-effort, nunca bloquea la
        creacion aunque Google falle o no encuentre la direccion (queda con
        origen_lat/lng null, y pendientes_con_distancia simplemente no puede
        calcularle distancia/ETA a esa solicitud puntual).

        Solo se registra dentro del horario de atencion (settings.ATENCION_*).
        """
        error = reservas_logic.error_atencion(timezone.now())
        if error:
            raise ValidationError({'detail': error})
        pasajero = serializer.validated_data.get('pasajero')
        if pasajero and pasajero.bloqueado_domicilio and serializer.validated_data.get('canal_entrada') != 'PRESENCIAL':
            from .views_reservas import MENSAJE_PASAJERO_BLOQUEADO
            raise ValidationError({'detail': MENSAJE_PASAJERO_BLOQUEADO})

        solicitud = serializer.save()
        lat, lng, _direccion_formateada, _error = geocodificar_direccion(solicitud.origen)
        if lat is not None:
            solicitud.origen_lat = lat
            solicitud.origen_lng = lng
            solicitud.save(update_fields=['origen_lat', 'origen_lng'])

    def _rechazo_si_bloqueado(self, request):
        """A un conductor bloqueado no se le ofrecen viajes (ni los datos de esos pasajeros)."""
        if rol_de(request) != 'Conductor':
            return None
        movil = Movil.objects.select_related('socio').filter(socio__usuario=request.user).first()
        if movil is None or not bloqueo.esta_bloqueado(movil):
            return None
        return Response({'detail': bloqueo.mensaje_conductor(movil.socio, 'tomar viajes')},
                        status=status.HTTP_403_FORBIDDEN)

    @action(detail=False, methods=['get'])
    def pendientes(self, request):
        """Lista solicitudes en estado PENDIENTE."""
        rechazo = self._rechazo_si_bloqueado(request)
        if rechazo:
            return rechazo
        qs = self.queryset.filter(estado='PENDIENTE')
        return Response(SolicitudListSerializer(qs, many=True, context=self.get_serializer_context()).data)

    @action(detail=False, methods=['get'])
    def pendientes_con_distancia(self, request):
        """
        Lista solicitudes PENDIENTE ordenadas por mayor tiempo de espera
        primero (fecha_hora ascendente), con distancia_km/duracion_min desde
        la posicion actual del conductor (lat/lng) hasta el punto de recogida
        de cada una -- para la pantalla "Solicitudes pendientes" de Mobile
        (ver SolicitudesScreen.tsx).

        Se calcula una llamada a Directions API por cada solicitud pendiente
        con origen geocodificado, solo cuando el conductor abre/refresca esta
        pantalla (no hay polling automatico) -- a proposito, para no gastar
        cuota de Google en cada actualizacion silenciosa.
        """
        rechazo = self._rechazo_si_bloqueado(request)
        if rechazo:
            return rechazo
        lat = _parametro_float(request.query_params, 'lat')
        lng = _parametro_float(request.query_params, 'lng')
        if lat is None or lng is None:
            return Response(
                {'detail': 'Se requieren lat y lng (numericos) con la posicion actual del conductor.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        qs = self.queryset.filter(estado='PENDIENTE').order_by('fecha_hora')
        resultado = []
        for solicitud in qs:
            item = SolicitudListSerializer(solicitud, context=self.get_serializer_context()).data
            item['distancia_km'] = None
            item['duracion_min'] = None
            if solicitud.origen_lat is not None and solicitud.origen_lng is not None:
                data, error = calcular_ruta(lat, lng, float(solicitud.origen_lat), float(solicitud.origen_lng))
                if not error:
                    leg = data['routes'][0]['legs'][0]
                    item['distancia_km'] = round(leg['distance']['value'] / 1000, 1)
                    item['duracion_min'] = round(leg['duration']['value'] / 60)
            resultado.append(item)

        return Response(resultado)

    @action(detail=False, methods=['get'])
    def en_curso(self, request):
        """Lista solicitudes activas (ASIGNADO o EN_CURSO)."""
        qs = self.queryset.filter(estado__in=['ASIGNADO', 'EN_CURSO'])
        return Response(SolicitudListSerializer(qs, many=True, context=self.get_serializer_context()).data)

    @staticmethod
    def _estado_con_candado(solicitud):
        """
        Relee estado y movil bloqueando la fila hasta que termine la transaccion. Lo leido al
        entrar a la peticion puede estar viejo: otro movil pudo tomar la solicitud entremedio.
        """
        return Solicitud.objects.select_for_update().values_list('estado', 'movil_id').get(pk=solicitud.pk)

    def _ya_no_se_puede_tomar(self, request, estado, movil_actual, movil_id):
        es_conductor = rol_de(request) == 'Conductor'
        if estado == 'CANCELADO':
            detalle = 'Esta solicitud fue cancelada.'
        elif estado == 'COMPLETADO':
            detalle = 'Este viaje ya terminó.'
        elif movil_actual is not None and str(movil_actual) == str(movil_id):
            detalle = 'Ya tomaste esta solicitud.' if es_conductor else 'Esta solicitud ya está asignada a ese móvil.'
        elif es_conductor:
            detalle = 'Otro móvil tomó esta solicitud antes que tú.'
        else:
            detalle = 'Esta solicitud ya fue asignada a otro móvil.'
        return Response({'detail': detalle}, status=status.HTTP_409_CONFLICT)

    def _asignar_si_alcanza(self, request, solicitud, movil_id, campos):
        """
        Asigna la carrera del dia al movil solo si le alcanza el tiempo antes de su proxima
        reserva (ir a buscar, volver al hospital y el margen). Vale igual si la toma el
        conductor o la asigna Central. Devuelve un Response de error, o None si quedo asignada.
        """
        try:
            movil = Movil.objects.filter(pk=movil_id).first()
        except (TypeError, ValueError):
            movil = None
        if movil is None:
            return Response({'detail': 'El móvil indicado no existe.'}, status=status.HTTP_400_BAD_REQUEST)
        if bloqueo.esta_bloqueado(movil):
            detalle = (bloqueo.mensaje_conductor(movil.socio, 'tomar viajes') if rol_de(request) == 'Conductor'
                       else f'El móvil {movil.patente} está bloqueado y no puede recibir viajes. Elige otro móvil.')
            return Response({'detail': detalle}, status=status.HTTP_409_CONFLICT)
        # la duracion se calcula antes de bloquear el movil: puede llamar a Google
        duracion = agenda_conductor.duracion_carrera_s(solicitud) if agenda_conductor.reservas_activas(movil) else None

        with transaction.atomic():
            # primero la solicitud (que la gane un solo movil) y despues el movil, siempre en ese orden
            estado, movil_actual = self._estado_con_candado(solicitud)
            if estado != 'PENDIENTE':
                return self._ya_no_se_puede_tomar(request, estado, movil_actual, movil_id)
            # mismo bloqueo que usa "tomar reserva": las dos cosas no se pueden cruzar a la vez
            movil = Movil.objects.select_for_update().get(pk=movil.pk)
            activas = agenda_conductor.reservas_activas(movil)
            if activas:
                duracion = duracion or agenda_conductor.duracion_carrera_s(solicitud)
                choque = agenda_conductor.reserva_que_choca(activas, duracion)
                if choque:
                    rol = getattr(getattr(request.user, 'rol', None), 'nombre_rol', None)
                    return Response(
                        {'detail': agenda_conductor.mensaje_choque(choque, duracion, movil, rol == 'Conductor')},
                        status=status.HTTP_409_CONFLICT,
                    )
            solicitud.movil = movil
            # El conductor tomo la solicitud y va en camino a buscar al pasajero -> el mapa de
            # Central ya debe dejar de mostrarlo DISPONIBLE (verde) aunque el viaje todavia no
            # arranco. Solo si estaba DISPONIBLE: no pisa un BLOQUEADO/INACTIVO puesto a mano.
            if movil.estado_operativo == 'DISPONIBLE':
                movil.estado_operativo = 'EN_SERVICIO'
                movil.save(update_fields=['estado_operativo'])
            solicitud.save(update_fields=campos)
        return None

    @action(detail=True, methods=['post'])
    def cambiar_estado(self, request, pk=None):
        """Transición de estado validada según el flujo del negocio."""
        solicitud = self.get_object()
        nuevo_estado = str(request.data.get('estado') or '').upper()
        movil_id = campos.dato(request.data, 'movil', campos.entero_positivo)
        observacion_limpia = campos.dato(request.data, 'observacion', campos.texto_libre, maximo=500)

        if rol_de(request) == 'Conductor':
            # Un conductor solo toma carreras para su movil y solo mueve las suyas.
            propios = set(Movil.objects.filter(socio__usuario=request.user).values_list('pk', flat=True))
            tomando = nuevo_estado == 'ASIGNADO'
            objetivo = movil_id if tomando else solicitud.movil_id
            if (objetivo is None and not tomando) or (objetivo is not None and objetivo not in propios):
                return Response({'detail': 'Esa solicitud no es de tu móvil.'}, status=status.HTTP_403_FORBIDDEN)

        if nuevo_estado == 'ASIGNADO' and solicitud.estado != 'PENDIENTE':
            return self._ya_no_se_puede_tomar(request, solicitud.estado, solicitud.movil_id, movil_id)

        estados_posibles = TRANSICIONES_VALIDAS.get(solicitud.estado, [])
        if nuevo_estado not in estados_posibles:
            return Response(
                {
                    'detail': (
                        f'Transición inválida: {solicitud.estado} → {nuevo_estado}. '
                        f'Estados posibles: {estados_posibles}'
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        ahora = timezone.now()
        estado_leido = solicitud.estado
        update_fields = ['estado']
        solicitud.estado = nuevo_estado

        if nuevo_estado == 'ASIGNADO':
            if not movil_id:
                return Response(
                    {'detail': 'Se requiere movil para asignar.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            solicitud.fecha_asignacion = ahora
            if observacion_limpia:
                solicitud.observaciones = observacion_limpia
                update_fields.append('observaciones')
            error = self._asignar_si_alcanza(
                request, solicitud, movil_id, update_fields + ['movil', 'fecha_asignacion'])
            return error or Response(SolicitudSerializer(solicitud, context=self.get_serializer_context()).data)

        with transaction.atomic():
            if self._estado_con_candado(solicitud)[0] != estado_leido:
                return Response(
                    {'detail': 'Esta solicitud cambió hace un momento. Actualiza la pantalla e inténtalo de nuevo.'},
                    status=status.HTTP_409_CONFLICT,
                )

            if nuevo_estado == 'EN_CURSO':
                solicitud.fecha_inicio = ahora
                update_fields.append('fecha_inicio')
                # El pasajero ya esta a bordo -> el movil pasa a EN_VIAJE, un
                # estado/color distinto de EN_SERVICIO (que ahora significa "voy
                # en camino a buscarlo", puesto en el bloque ASIGNADO de arriba).
                # Acepta DISPONIBLE tambien por si esta transicion se dispara sin
                # haber pasado por el flujo normal de ASIGNADO (ver tests).
                if solicitud.movil and solicitud.movil.estado_operativo in ('DISPONIBLE', 'EN_SERVICIO'):
                    solicitud.movil.estado_operativo = 'EN_VIAJE'
                    solicitud.movil.save(update_fields=['estado_operativo'])

            if nuevo_estado in ('COMPLETADO', 'CANCELADO'):
                solicitud.fecha_termino = ahora
                update_fields.append('fecha_termino')
                # Simetrico a los bloques de arriba: el viaje termino (o se
                # cancelo estando ya ASIGNADO o EN_CURSO) -> vuelve a DISPONIBLE,
                # pero solo si el estado actual es justo uno de los que este
                # mismo flujo puso (EN_SERVICIO o EN_VIAJE) -- evita reactivar un
                # movil que Central desconecto/bloqueo mientras tanto.
                if solicitud.movil and solicitud.movil.estado_operativo in ('EN_SERVICIO', 'EN_VIAJE'):
                    solicitud.movil.estado_operativo = bloqueo.estado_al_quedar_libre(solicitud.movil)
                    solicitud.movil.save(update_fields=['estado_operativo'])

            if observacion_limpia:
                solicitud.observaciones = observacion_limpia
                update_fields.append('observaciones')

            solicitud.save(update_fields=update_fields)
        return Response(SolicitudSerializer(solicitud, context=self.get_serializer_context()).data)

    @action(detail=False, methods=['get'])
    def resumen_central(self, request):
        """Resumen para la Central: pendientes, en curso y últimas 4 finalizadas."""
        pendientes  = self.queryset.filter(estado='PENDIENTE')
        en_curso    = self.queryset.filter(estado__in=['ASIGNADO', 'EN_CURSO'])
        finalizadas = self.queryset.filter(estado__in=['COMPLETADO', 'CANCELADO'])[:4]
        contexto = self.get_serializer_context()
        return Response({
            'pendientes':  SolicitudListSerializer(pendientes, many=True, context=contexto).data,
            'en_curso':    SolicitudListSerializer(en_curso, many=True, context=contexto).data,
            'finalizadas': SolicitudListSerializer(finalizadas, many=True, context=contexto).data,
        })
