from datetime import timedelta

import requests
from django.conf import settings
from django.db import transaction
from django.db.models import Count, F, Q
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.viewsets import GenericViewSet
from rest_framework import mixins

from taxiasiste.moviles import bloqueo
from taxiasiste.moviles.models import Movil
from taxiasiste.utils import campos
from taxiasiste.views import DIRECTIONS_URL, _resolver_punto, calcular_tarifa_estimada

from . import agenda_conductor, reservas_logic
from .models import DESTINO_UNICO, Pasajero, Reserva, ReservaEvento
from .serializers_reservas import ReservaCrearSerializer, ReservaSerializer

ROLES_CENTRAL = ('Administrador', 'Central')


def _rol(request):
    return getattr(getattr(request.user, 'rol', None), 'nombre_rol', None)


class EsCentral(BasePermission):
    """Administrador o Central: crean, cancelan y ven todas las reservas."""

    def has_permission(self, request, view):
        return _rol(request) in ROLES_CENTRAL


class EsConductor(BasePermission):
    """Conductor: ve las disponibles, toma y suelta las suyas."""

    def has_permission(self, request, view):
        return _rol(request) == 'Conductor'


def _movil_del_conductor(usuario):
    """
    Movil con el que el conductor toma reservas: el primero de su socio que no
    este BLOQUEADO. No se exige que este conectado ahora mismo (INACTIVO):
    reservar es comprometerse para mas tarde, no estar trabajando ya.
    """
    socio = getattr(usuario, 'socio', None)
    if socio is None or socio.estado_socio != 'ACTIVO':
        return None
    return socio.moviles.exclude(estado_operativo__in=['BLOQUEADO']).order_by('id_movil').first()


def _sin_movil(usuario):
    """Por que no puede tomar reservas."""
    socio = getattr(usuario, 'socio', None)
    if socio is not None and (socio.estado_socio == 'BLOQUEADO'
                              or socio.moviles.filter(estado_operativo='BLOQUEADO').exists()):
        return bloqueo.mensaje_conductor(socio, 'tomar reservas')
    return 'Tu cuenta no tiene un móvil disponible para tomar reservas.'


def _es_suya(usuario, reserva):
    """Aunque este bloqueado, la reserva sigue siendo suya: puede verla, soltarla o terminarla."""
    socio = getattr(usuario, 'socio', None)
    return socio is not None and reserva.movil is not None and reserva.movil.socio_id == socio.pk


def _duracion_hacia_hospital(lat, lng, recogida):
    """
    Distancia y duracion origen -> hospital, con el trafico previsto para la
    hora de la reserva (departure_time futuro). Devuelve (distancia_m,
    duracion_s, error) con error None o 'red' / 'sin_ruta'.
    """
    try:
        resp = requests.get(
            DIRECTIONS_URL,
            params={
                'origin': f'{lat},{lng}',
                'destination': DESTINO_UNICO,
                'mode': 'driving',
                'departure_time': int(recogida.timestamp()),
                'region': 'cl',
                'key': settings.GOOGLE_MAPS_API_KEY,
            },
            timeout=8,
        )
        resp.raise_for_status()
        data = resp.json()
    except (requests.RequestException, ValueError):
        return None, None, 'red'

    if data.get('status') != 'OK' or not data.get('routes'):
        return None, None, 'sin_ruta'
    leg = data['routes'][0]['legs'][0]
    duracion = (leg.get('duration_in_traffic') or leg['duration'])['value']
    return leg['distance']['value'], duracion, None


def _choque_con(reserva, activas):
    """Primera reserva de `activas` cuya franja se cruza con la de `reserva`, o None."""
    for otra in activas:
        if otra.pk == reserva.pk:
            continue
        if reservas_logic.se_cruzan(
            (reserva.fecha_hora_recogida, reserva.duracion_estimada_s),
            (otra.fecha_hora_recogida, otra.duracion_estimada_s),
        ):
            return otra
    return None


def _hora_local(dt):
    """HH:MM en 24 h para los mensajes de error (America/Santiago)."""
    from zoneinfo import ZoneInfo

    return reservas_logic.aware(dt).astimezone(ZoneInfo('America/Santiago')).strftime('%H:%M')


MENSAJE_PASAJERO_BLOQUEADO = (
    'Este pasajero acumuló varios incumplimientos y no puede pedir móviles a domicilio. '
    'Puede tomar uno en el hospital. Un administrador puede levantar el bloqueo.'
)


def _liberar_movil(movil):
    """Devuelve el movil a DISPONIBLE si el servicio que lo ocupaba termino y no tiene otro activo."""
    if movil is None or movil.estado_operativo not in ('EN_SERVICIO', 'EN_VIAJE'):
        return
    if movil.solicitudes.filter(estado__in=['ASIGNADO', 'EN_CURSO']).exists():
        return
    movil.estado_operativo = bloqueo.estado_al_quedar_libre(movil)
    movil.save(update_fields=['estado_operativo'])


def _registrar(reserva, tipo, request, movil=None, detalle=None):
    ReservaEvento.objects.create(
        reserva=reserva, movil=movil, usuario=request.user, tipo=tipo, detalle=detalle,
    )


class ReservaViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, GenericViewSet):
    queryset = Reserva.objects.select_related(
        'pasajero', 'movil__socio', 'usuario_central',
    ).order_by('fecha_hora_recogida')
    serializer_class = ReservaSerializer

    def get_permissions(self):
        if self.action in ('list', 'retrieve', 'create', 'cancelar', 'liberar', 'registro_conductores'):
            return [IsAuthenticated(), EsCentral()]
        return [IsAuthenticated(), EsConductor()]

    # ---------------------------------------------------------------- Central

    def list(self, request):
        """
        Reservas para el panel de Central. Por defecto las vigentes
        (PROGRAMADA, ASIGNADA, EN_CAMINO); ?estado=X o ?estado=todas para otras.
        """
        estado = request.query_params.get('estado')
        qs = self.get_queryset()
        if estado == 'todas':
            pass
        elif estado:
            qs = qs.filter(estado=estado.upper())
        else:
            qs = qs.filter(estado__in=['PROGRAMADA', 'ASIGNADA', 'EN_CAMINO'])
        return Response(self.get_serializer(qs, many=True).data)

    def create(self, request):
        entrada = ReservaCrearSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        datos = entrada.validated_data
        recogida = datos['fecha_hora_recogida']
        ahora = timezone.now()

        error = reservas_logic.error_atencion(ahora)
        if error:
            return Response({'detail': error}, status=status.HTTP_400_BAD_REQUEST)
        anticipacion = timedelta(minutes=settings.RESERVA_ANTICIPACION_MIN)
        if recogida < ahora + anticipacion:
            return Response(
                {'detail': f'La reserva debe hacerse con al menos {settings.RESERVA_ANTICIPACION_MIN} minutos de anticipación.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        error = reservas_logic.error_recogida(recogida, ahora)
        if error:
            return Response({'detail': error}, status=status.HTTP_400_BAD_REQUEST)

        pasajero = None
        if datos.get('pasajero') is not None:
            pasajero = Pasajero.objects.filter(pk=datos['pasajero']).first()
            if pasajero is None:
                return Response({'detail': 'El pasajero indicado no existe.'}, status=status.HTTP_400_BAD_REQUEST)

        if pasajero is not None and pasajero.bloqueado_domicilio:
            return Response({'detail': MENSAJE_PASAJERO_BLOQUEADO}, status=status.HTTP_409_CONFLICT)

        punto, error = _resolver_punto(datos['origen'], None, None)
        if error == 'red':
            return Response({'detail': 'Servicio de ubicación no disponible. Intenta de nuevo.'},
                            status=status.HTTP_502_BAD_GATEWAY)
        if error:
            return Response({'detail': 'No se pudo ubicar la calle exacta del origen. Prueba con calle y número.'},
                            status=status.HTTP_404_NOT_FOUND)

        distancia_m, duracion_s, error = _duracion_hacia_hospital(punto['lat'], punto['lng'], recogida)
        if error == 'red':
            return Response({'detail': 'No se pudo calcular la duración del viaje. Intenta de nuevo.'},
                            status=status.HTTP_502_BAD_GATEWAY)
        if error:
            return Response({'detail': 'No se encontró una ruta desde ese origen al hospital.'},
                            status=status.HTTP_404_NOT_FOUND)

        with transaction.atomic():
            reserva = Reserva.objects.create(
                pasajero=pasajero,
                usuario_central=request.user,
                origen=datos['origen'],
                origen_lat=round(punto['lat'], 6),
                origen_lng=round(punto['lng'], 6),
                fecha_hora_recogida=recogida,
                duracion_estimada_s=duracion_s,
                distancia_estimada_m=distancia_m,
                tarifa_estimada=calcular_tarifa_estimada(distancia_m, duracion_s),
                observaciones=datos.get('observaciones') or None,
            )
            _registrar(reserva, 'CREADA', request)
        return Response(self.get_serializer(reserva).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'])
    def cancelar(self, request, pk=None):
        """La Central cancela una reserva que aun no se cumplio."""
        with transaction.atomic():
            reserva = Reserva.objects.select_for_update().get(pk=self.get_object().pk)
            if reserva.estado not in ('PROGRAMADA', 'ASIGNADA'):
                return Response(
                    {'detail': f'No se puede cancelar una reserva {reserva.estado.lower()}.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            movil = reserva.movil
            reserva.estado = 'CANCELADA'
            reserva.fecha_termino = timezone.now()
            reserva.save(update_fields=['estado', 'fecha_termino'])
            _registrar(reserva, 'CANCELADA', request, movil=movil,
                       detalle=campos.dato(request.data, 'motivo', campos.texto_libre, maximo=300))
        return Response(self.get_serializer(reserva).data)

    # -------------------------------------------------------------- Conductor

    @action(detail=False, methods=['get'])
    def disponibles(self, request):
        """
        Reservas sin conductor que aun no pasaron su hora maxima de salida. Cada
        una trae `puede_tomar` y, si no puede, `motivo_bloqueo` (se cruza con otra
        reserva suya o con la carrera que esta haciendo, o llego al tope de ese dia).
        """
        movil = _movil_del_conductor(request.user)
        ahora = timezone.now()
        candidatas = [
            r for r in self.get_queryset().filter(estado='PROGRAMADA', fecha_hora_recogida__gt=ahora)
            if reservas_logic.hora_maxima_salida(r.fecha_hora_recogida, r.duracion_estimada_s) > ahora
        ]
        activas = list(self._activas_de(movil)) if movil else []
        abiertas = agenda_conductor.carreras_abiertas(movil, ahora) if movil and candidatas else []
        ocupadas = agenda_conductor.recogidas_que_cuentan(movil, ahora) if movil else []

        sin_movil = _sin_movil(request.user) if movil is None and candidatas else None
        resultado = []
        for r in candidatas:
            item = ReservaSerializer(r, context={'ocultar_pasajero': True}).data
            motivo = None
            if movil is None:
                motivo = sin_movil
            else:
                choque = _choque_con(r, activas)
                carrera = agenda_conductor.carrera_que_choca(r, abiertas)
                if choque:
                    motivo = (f'Se cruza con tu reserva de las {_hora_local(choque.fecha_hora_recogida)} '
                              f'({choque.folio}).')
                elif carrera:
                    motivo = f'Se cruza con la carrera que estás haciendo ({carrera.folio}).'
                elif reservas_logic.tope_del_dia_alcanzado(r.fecha_hora_recogida, ocupadas, ahora):
                    motivo = agenda_conductor.mensaje_tope()
            item['puede_tomar'] = motivo is None
            item['motivo_bloqueo'] = motivo
            resultado.append(item)
        return Response(resultado)

    @action(detail=False, methods=['get'])
    def mias(self, request):
        """Reservas activas del conductor (asignadas o en camino), con datos del pasajero."""
        socio = getattr(request.user, 'socio', None)
        qs = self.get_queryset().filter(
            movil__socio=socio, estado__in=Reserva.ESTADOS_ACTIVOS) if socio else []
        return Response(ReservaSerializer(qs, many=True).data)

    @action(detail=True, methods=['post'])
    def tomar(self, request, pk=None):
        movil = _movil_del_conductor(request.user)
        if movil is None or movil.socio.estado_socio == 'BLOQUEADO':
            return Response({'detail': _sin_movil(request.user)}, status=status.HTTP_403_FORBIDDEN)

        with transaction.atomic():
            # Se bloquea el movil (serializa las tomas de un mismo conductor:
            # dos toques seguidos no pueden superar el tope ni cruzar franjas)
            # y luego la reserva (dos conductores no pueden llevarse la misma).
            Movil.objects.select_for_update().get(pk=movil.pk)
            reserva = Reserva.objects.select_for_update().get(pk=self.get_object().pk)

            if reserva.estado != 'PROGRAMADA':
                return Response({'detail': 'Esta reserva ya no está disponible.'}, status=status.HTTP_409_CONFLICT)

            ahora = timezone.now()
            if reservas_logic.hora_maxima_salida(reserva.fecha_hora_recogida, reserva.duracion_estimada_s) <= ahora:
                return Response({'detail': 'Ya no alcanzas a llegar: pasó la hora máxima de salida para esta reserva.'},
                                status=status.HTTP_409_CONFLICT)

            activas = list(self._activas_de(movil))
            choque = _choque_con(reserva, activas)
            if choque:
                return Response(
                    {'detail': (f'Se cruza con tu reserva de las {_hora_local(choque.fecha_hora_recogida)} '
                                f'({choque.folio}). Deja {settings.RESERVA_MARGEN_MIN} minutos de margen entre viajes.')},
                    status=status.HTTP_409_CONFLICT,
                )
            carrera = agenda_conductor.carrera_que_choca(reserva, agenda_conductor.carreras_abiertas(movil, ahora))
            if carrera:
                return Response(
                    {'detail': (f'Se cruza con la carrera que estás haciendo ({carrera.folio}). '
                                'Termínala antes o elige una reserva más tarde.')},
                    status=status.HTTP_409_CONFLICT,
                )
            if reservas_logic.tope_del_dia_alcanzado(
                    reserva.fecha_hora_recogida, agenda_conductor.recogidas_que_cuentan(movil, ahora), ahora):
                return Response({'detail': agenda_conductor.mensaje_tope()}, status=status.HTTP_409_CONFLICT)

            reserva.estado = 'ASIGNADA'
            reserva.movil = movil
            reserva.fecha_tomada = ahora
            reserva.save(update_fields=['estado', 'movil', 'fecha_tomada'])
            _registrar(reserva, 'TOMADA', request, movil=movil)
        return Response(self.get_serializer(reserva).data)

    @action(detail=True, methods=['post'])
    def soltar(self, request, pk=None):
        """
        El conductor devuelve una reserva. Hasta RESERVA_SOLTAR_SIN_PENALIZACION_H
        horas antes de la recogida no hay consecuencia; despues se registra
        como SOLTADA_TARDE (base del registro de incumplimientos).
        """
        with transaction.atomic():
            reserva = Reserva.objects.select_for_update().get(pk=self.get_object().pk)
            if not _es_suya(request.user, reserva):
                return Response({'detail': 'Esta reserva no es tuya.'}, status=status.HTTP_403_FORBIDDEN)
            if reserva.estado != 'ASIGNADA':
                return Response({'detail': 'Solo se puede soltar una reserva que aún no está en camino.'},
                                status=status.HTTP_409_CONFLICT)
            movil = reserva.movil

            limite = timedelta(hours=settings.RESERVA_SOLTAR_SIN_PENALIZACION_H)
            tarde = reservas_logic.aware(reserva.fecha_hora_recogida) - timezone.now() < limite

            reserva.estado = 'PROGRAMADA'
            reserva.movil = None
            reserva.fecha_tomada = None
            reserva.save(update_fields=['estado', 'movil', 'fecha_tomada'])
            _registrar(reserva, 'SOLTADA_TARDE' if tarde else 'SOLTADA', request, movil=movil)

        data = self.get_serializer(reserva).data
        data['soltada_tarde'] = tarde
        return Response(data)

    @action(detail=True, methods=['post'])
    def en_camino(self, request, pk=None):
        """
        "Voy en camino": el conductor confirma que salio hacia el pasajero. Se
        habilita desde RESERVA_EN_CAMINO_DESDE_MIN antes de la recogida. Su
        movil pasa a EN_SERVICIO (ocupado), igual que con una solicitud asignada.
        """
        with transaction.atomic():
            reserva = self._reserva_propia(request)
            if isinstance(reserva, Response):
                return reserva
            if bloqueo.esta_bloqueado(reserva.movil):
                return Response({'detail': bloqueo.mensaje_conductor(reserva.movil.socio, 'salir a una reserva')},
                                status=status.HTTP_403_FORBIDDEN)
            if reserva.estado != 'ASIGNADA':
                return Response({'detail': 'Solo puedes salir a una reserva que tienes asignada.'},
                                status=status.HTTP_409_CONFLICT)
            desde = reservas_logic.aware(reserva.fecha_hora_recogida) - timedelta(minutes=settings.RESERVA_EN_CAMINO_DESDE_MIN)
            if timezone.now() < desde:
                return Response(
                    {'detail': f'Aún es pronto: podrás salir desde las {_hora_local(desde)}.'},
                    status=status.HTTP_409_CONFLICT,
                )
            movil = reserva.movil
            reserva.estado = 'EN_CAMINO'
            reserva.save(update_fields=['estado'])
            if movil.estado_operativo in ('DISPONIBLE', 'INACTIVO'):
                movil.estado_operativo = 'EN_SERVICIO'
                movil.save(update_fields=['estado_operativo'])
            _registrar(reserva, 'EN_CAMINO', request, movil=movil)
        return Response(self.get_serializer(reserva).data)

    @action(detail=True, methods=['post'])
    def completar(self, request, pk=None):
        """El conductor termino el viaje (el pasajero ya llego al hospital)."""
        with transaction.atomic():
            reserva = self._reserva_propia(request)
            if isinstance(reserva, Response):
                return reserva
            if reserva.estado != 'EN_CAMINO':
                return Response({'detail': 'Primero marca "Voy en camino".'}, status=status.HTTP_409_CONFLICT)
            reserva.estado = 'COMPLETADA'
            reserva.fecha_termino = timezone.now()
            reserva.save(update_fields=['estado', 'fecha_termino'])
            _liberar_movil(reserva.movil)
            _registrar(reserva, 'COMPLETADA', request, movil=reserva.movil)
        return Response(self.get_serializer(reserva).data)

    @action(detail=True, methods=['post'])
    def pasajero_ausente(self, request, pk=None):
        """
        El pasajero no estaba en el punto de recogida. Se permite despues de
        esperar RESERVA_ESPERA_PASAJERO_MIN desde la hora acordada. Suma un
        incumplimiento al pasajero; al llegar a PASAJERO_MAX_INCUMPLIMIENTOS
        queda bloqueado para pedir moviles a domicilio.
        """
        with transaction.atomic():
            reserva = self._reserva_propia(request)
            if isinstance(reserva, Response):
                return reserva
            if reserva.estado != 'EN_CAMINO':
                return Response({'detail': 'Solo puedes cerrar una reserva que está en camino.'},
                                status=status.HTTP_409_CONFLICT)
            espera = timedelta(minutes=settings.RESERVA_ESPERA_PASAJERO_MIN)
            habilitada = reservas_logic.aware(reserva.fecha_hora_recogida) + espera
            if timezone.now() < habilitada:
                return Response(
                    {'detail': f'Espera al pasajero hasta las {_hora_local(habilitada)} antes de cerrar la reserva.'},
                    status=status.HTTP_409_CONFLICT,
                )

            reserva.estado = 'PASAJERO_AUSENTE'
            reserva.fecha_termino = timezone.now()
            reserva.save(update_fields=['estado', 'fecha_termino'])

            bloqueado = False
            if reserva.pasajero_id:
                pasajero = Pasajero.objects.select_for_update().get(pk=reserva.pasajero_id)
                pasajero.incumplimientos = F('incumplimientos') + 1
                pasajero.save(update_fields=['incumplimientos'])
                pasajero.refresh_from_db()
                if pasajero.incumplimientos >= settings.PASAJERO_MAX_INCUMPLIMIENTOS and not pasajero.bloqueado_domicilio:
                    pasajero.bloqueado_domicilio = 1
                    pasajero.save(update_fields=['bloqueado_domicilio'])
                bloqueado = bool(pasajero.bloqueado_domicilio)

            _liberar_movil(reserva.movil)
            _registrar(reserva, 'PASAJERO_AUSENTE', request, movil=reserva.movil)

        data = self.get_serializer(reserva).data
        data['pasajero_bloqueado'] = bloqueado
        return Response(data)

    @action(detail=True, methods=['post'])
    def liberar(self, request, pk=None):
        """
        Central le quita la reserva al conductor y la deja de nuevo disponible
        (asi la pueden tomar otros). Con {"incumplio": true} queda registrado
        como incumplimiento del conductor (no llego / no confirmo).
        """
        with transaction.atomic():
            reserva = Reserva.objects.select_for_update().get(pk=self.get_object().pk)
            if reserva.estado not in ('ASIGNADA', 'EN_CAMINO'):
                return Response({'detail': 'Solo se puede liberar una reserva que tiene conductor.'},
                                status=status.HTTP_409_CONFLICT)
            movil = reserva.movil
            incumplio = str(request.data.get('incumplio')).lower() in ('true', '1')

            reserva.estado = 'PROGRAMADA'
            reserva.movil = None
            reserva.fecha_tomada = None
            reserva.save(update_fields=['estado', 'movil', 'fecha_tomada'])
            _liberar_movil(movil)
            _registrar(reserva, 'CONDUCTOR_INCUMPLIO' if incumplio else 'LIBERADA_POR_CENTRAL', request,
                       movil=movil, detalle=campos.dato(request.data, 'motivo', campos.texto_libre, maximo=300))
        return Response(self.get_serializer(reserva).data)

    @action(detail=False, methods=['get'])
    def registro_conductores(self, request):
        """
        Registro de incumplimientos por movil: cuantas veces no llego o no
        confirmo (CONDUCTOR_INCUMPLIO) y cuantas soltó una reserva con menos de
        2 h de anticipacion (SOLTADA_TARDE). Solo se registra: sin sanciones automaticas.
        """
        filas = (
            ReservaEvento.objects
            .filter(tipo__in=['CONDUCTOR_INCUMPLIO', 'SOLTADA_TARDE'], movil__isnull=False)
            .values('movil', 'movil__patente', 'movil__socio__nombre', 'movil__socio__apellido')
            .annotate(
                no_llego=Count('id_evento', filter=Q(tipo='CONDUCTOR_INCUMPLIO')),
                soltadas_tarde=Count('id_evento', filter=Q(tipo='SOLTADA_TARDE')),
            )
            .order_by('-no_llego', '-soltadas_tarde')
        )
        return Response([{
            'movil': f['movil'],
            'patente': f['movil__patente'],
            'conductor': f"{f['movil__socio__nombre']} {f['movil__socio__apellido']}",
            'no_llego': f['no_llego'],
            'soltadas_tarde': f['soltadas_tarde'],
        } for f in filas])

    # ---------------------------------------------------------------- Interno

    def _reserva_propia(self, request):
        """Reserva (tomada con candado) que pertenece al conductor, o un Response de error."""
        reserva = Reserva.objects.select_for_update().get(pk=self.get_object().pk)
        if not _es_suya(request.user, reserva):
            return Response({'detail': 'Esta reserva no es tuya.'}, status=status.HTTP_403_FORBIDDEN)
        return reserva

    def _activas_de(self, movil):
        return (
            self.get_queryset()
            .filter(movil=movil, estado__in=Reserva.ESTADOS_ACTIVOS)
            .order_by('fecha_hora_recogida')
        )
