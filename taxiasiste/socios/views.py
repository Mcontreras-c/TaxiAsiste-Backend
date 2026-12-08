import re
from datetime import date

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone
from rest_framework.decorators import action
from rest_framework.exceptions import APIException
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.viewsets import ModelViewSet

from taxiasiste.moviles import bloqueo as movil_bloqueo
from taxiasiste.reportes.auditoria import AuditaEdicion, registrar
from taxiasiste.usuarios.bajas import BajaError, dar_de_baja_socio, reactivar_socio
from taxiasiste.usuarios.confirmacion import RequiereConfirmacion
from taxiasiste.usuarios.permissions import EsAdministrador, ManejaDinero, VeSocios
from taxiasiste.utils import campos

from . import cobranza
from .models import Bloqueo, Cuota, Socio, TesoreriaMovimiento
from .serializers import (BloqueoSerializer, ConfigCobranzaSerializer, CuotaSerializer, SocioSerializer,
                          TesoreriaMovimientoSerializer)


class CuotaConMovimiento(APIException):
    status_code = 409
    default_detail = 'No se puede eliminar la cuota: tiene un movimiento de caja asociado.'


def _detalle_cuota(cuota):
    return f'{cuota.socio} · ${cuota.monto:.0f} · período {cuota.periodo} · {cuota.estado_pago}'


def _anotar_pago(request, cuota, estado_anterior):
    registrar(request, 'CUOTA', cuota.id_cuota, 'PAGO', anterior=estado_anterior, nuevo='PAGADO',
              detalle=_detalle_cuota(cuota))


def _detalle_movimiento(mov):
    return f'movimiento {mov.pk:.0f}: {mov.tipo} {mov.categoria} ${mov.monto:.0f} ({mov.descripcion})'


def _anotar_movimiento(request, evento, detalle):
    # El historial no tiene un tipo propio para tesoreria: queda en la cuenta de quien lo hizo.
    registrar(request, 'USUARIO', request.user.pk, evento, detalle=detalle)


class SocioViewSet(AuditaEdicion, ModelViewSet):
    auditoria_tipo = 'SOCIO'
    auditoria_campos = ('rut', 'nombre', 'apellido', 'telefono', 'direccion', 'estado_socio')
    queryset = Socio.objects.select_related('usuario').all()
    serializer_class = SocioSerializer
    # Sin DELETE (405): un socio se da de baja (INACTIVO), nunca se borra.
    http_method_names = ['get', 'post', 'put', 'patch', 'head', 'options']

    def get_permissions(self):
        if self.action in ('dar_de_baja', 'reactivar'):
            return [EsAdministrador(), RequiereConfirmacion()]
        if self.action in ('update', 'partial_update'):
            return [IsAuthenticated(), EsAdministrador(), RequiereConfirmacion()]
        if self.action in ('bloquear', 'desbloquear'):
            return [IsAuthenticated(), VeSocios(), RequiereConfirmacion()]
        if self.action == 'create':
            return [EsAdministrador()]  # el alta normal es POST /usuarios/crear_conductor/
        return [IsAuthenticated(), VeSocios()]

    @action(detail=True, methods=['post'])
    def dar_de_baja(self, request, pk=None):
        """
        Socio INACTIVO con fecha de egreso hoy; su cuenta y su movil quedan
        inactivos, sale de la fila y se borra su ubicacion. El historial se conserva.
        """
        socio = self.get_object()
        try:
            dar_de_baja_socio(socio, request.user)
        except BajaError as e:
            return Response({'detail': e.detail}, status=409)
        registrar(request, 'SOCIO', socio.pk, 'BAJA', anterior='ACTIVO', nuevo='INACTIVO', detalle=str(socio))
        socio.refresh_from_db()
        return Response(SocioSerializer(socio).data)

    @action(detail=True, methods=['post'])
    def reactivar(self, request, pk=None):
        """Vuelve a dejar ACTIVO al socio, su cuenta y su movil (no lo pone de nuevo en la fila)."""
        socio = self.get_object()
        try:
            reactivar_socio(socio)
        except BajaError as e:
            return Response({'detail': e.detail}, status=409)
        registrar(request, 'SOCIO', socio.pk, 'REACTIVADO', anterior='INACTIVO', nuevo='ACTIVO', detalle=str(socio))
        socio.refresh_from_db()
        return Response(SocioSerializer(socio).data)

    @action(detail=True, methods=['get'])
    def cuotas(self, request, pk=None):
        """Historial completo de cuotas del socio."""
        socio = self.get_object()
        qs = Cuota.objects.filter(socio=socio).order_by('-periodo')
        return Response(CuotaSerializer(qs, many=True).data)

    @action(detail=True, methods=['get'])
    def bloqueos(self, request, pk=None):
        """Historial completo de bloqueos del socio."""
        socio = self.get_object()
        qs = Bloqueo.objects.filter(socio=socio).order_by('-fecha_inicio')
        return Response(BloqueoSerializer(qs, many=True).data)

    @action(detail=True, methods=['get'])
    def bloqueos_activos(self, request, pk=None):
        """Solo bloqueos vigentes (activo=1)."""
        socio = self.get_object()
        qs = Bloqueo.objects.filter(socio=socio, activo=1)
        return Response(BloqueoSerializer(qs, many=True).data)

    @action(detail=True, methods=['post'])
    def bloquear(self, request, pk=None):
        """
        Bloqueo manual del socio por cualquier motivo administrativo
        (disciplinario, u otro — no necesariamente por no pago).
        Body: { motivo: str, tipo_bloqueo?: 'DISCIPLINARIO'|'MANUAL'|'OTRO' }
        """
        from taxiasiste.utils.oracle_seq import nextval

        socio = self.get_object()
        motivo = campos.dato(request.data, 'motivo', campos.texto_libre, maximo=200) or 'Bloqueo manual'
        tipo_bloqueo = request.data.get('tipo_bloqueo') or 'DISCIPLINARIO'
        if tipo_bloqueo not in ('DISCIPLINARIO', 'MANUAL', 'OTRO'):
            return Response({'detail': 'Tipo de bloqueo inválido.'}, status=400)
        hoy = timezone.now().date()

        ya_bloqueado = Bloqueo.objects.filter(socio=socio, activo=1).exists()
        if not ya_bloqueado:
            bloqueo = Bloqueo()
            bloqueo.id_bloqueo = nextval('seq_bloqueos')
            bloqueo.socio = socio
            bloqueo.usuario_registra = request.user
            bloqueo.motivo = motivo
            bloqueo.tipo_bloqueo = tipo_bloqueo
            bloqueo.fecha_inicio = hoy
            bloqueo.activo = 1
            bloqueo.save()

        estado_anterior = socio.estado_socio
        socio.estado_socio = 'BLOQUEADO'
        socio.save(update_fields=['estado_socio'])
        registrar(request, 'SOCIO', socio.pk, 'BLOQUEADO', anterior=estado_anterior, nuevo='BLOQUEADO',
                  detalle=f'{tipo_bloqueo}: {motivo}')
        return Response({'message': f'{socio} bloqueado.', 'estado_socio': socio.estado_socio})

    @action(detail=True, methods=['post'])
    def desbloquear(self, request, pk=None):
        """
        Reactiva al socio directamente (sin exigir que pague cuotas primero).
        Util para bloqueos manuales o heredados de datos de prueba que no
        tienen ninguna cuota real asociada — pagar_atrasos no sirve ahi porque
        no hay nada que pagar.
        """
        socio = self.get_object()
        Bloqueo.objects.filter(socio=socio, activo=1).update(activo=0, fecha_fin=timezone.now().date())
        estado_anterior = socio.estado_socio
        socio.estado_socio = 'ACTIVO'
        socio.save(update_fields=['estado_socio'])
        movil_bloqueo.reconectar(socio)
        registrar(request, 'SOCIO', socio.pk, 'DESBLOQUEADO', anterior=estado_anterior, nuevo='ACTIVO', detalle=str(socio))
        return Response({'message': f'{socio} desbloqueado.', 'estado_socio': socio.estado_socio})


class CuotaViewSet(ModelViewSet):
    queryset = Cuota.objects.select_related('socio').order_by('-periodo')
    serializer_class = CuotaSerializer

    def get_permissions(self):
        lectura = self.action in ('list', 'retrieve')
        return [IsAuthenticated(), VeSocios() if lectura else ManejaDinero()]

    def perform_create(self, serializer):
        cuota = serializer.save()
        registrar(self.request, 'CUOTA', cuota.pk, 'CUOTA_CREADA', nuevo=cuota.estado_pago, detalle=_detalle_cuota(cuota))

    def perform_update(self, serializer):
        antes, estado = _detalle_cuota(serializer.instance), serializer.instance.estado_pago
        cuota = serializer.save()
        registrar(self.request, 'CUOTA', cuota.pk, 'CUOTA_EDITADA', anterior=estado, nuevo=cuota.estado_pago,
                  detalle=f'{antes} → {_detalle_cuota(cuota)}')

    def perform_destroy(self, instance):
        # El movimiento de caja apunta a la cuota: la base no deja borrarla, y el pago quedaria sin respaldo.
        if instance.movimientos.exists():
            raise CuotaConMovimiento()
        pk, estado, detalle = instance.pk, instance.estado_pago, _detalle_cuota(instance)
        instance.delete()
        registrar(self.request, 'CUOTA', pk, 'CUOTA_ELIMINADA', anterior=estado, detalle=detalle)


class BloqueoViewSet(ModelViewSet):
    queryset = Bloqueo.objects.select_related('socio', 'usuario_registra').order_by('-fecha_inicio')
    serializer_class = BloqueoSerializer

    def get_permissions(self):
        lectura = self.action in ('list', 'retrieve')
        return [IsAuthenticated(), VeSocios() if lectura else EsAdministrador()]

    def perform_create(self, serializer):
        serializer.save(usuario_registra=self.request.user)


class TesoreriaMovimientoViewSet(ModelViewSet):
    queryset = TesoreriaMovimiento.objects.select_related(
        'usuario_registra', 'cuota'
    ).order_by('-fecha')
    serializer_class = TesoreriaMovimientoSerializer

    def get_permissions(self):
        # Corregir o borrar un movimiento ya registrado queda solo para el Administrador.
        solo_admin = self.action in ('update', 'partial_update', 'destroy')
        return [IsAuthenticated(), EsAdministrador() if solo_admin else ManejaDinero()]

    def perform_create(self, serializer):
        mov = serializer.save(usuario_registra=self.request.user)
        _anotar_movimiento(self.request, 'MOVIMIENTO_CREADO', _detalle_movimiento(mov))

    def perform_update(self, serializer):
        antes = _detalle_movimiento(serializer.instance)
        mov = serializer.save()
        _anotar_movimiento(self.request, 'MOVIMIENTO_EDITADO', f'{antes} → {_detalle_movimiento(mov)}')

    def perform_destroy(self, instance):
        detalle = _detalle_movimiento(instance)
        instance.delete()
        _anotar_movimiento(self.request, 'MOVIMIENTO_ELIMINADO', detalle)

    @action(detail=False, methods=['get'])
    def balance(self, request):
        """Resumen financiero: total ingresos, egresos y balance."""
        from django.db.models import Sum
        qs = TesoreriaMovimiento.objects.all()
        ingresos = qs.filter(tipo='INGRESO').aggregate(total=Sum('monto'))['total'] or 0
        egresos  = qs.filter(tipo='EGRESO').aggregate(total=Sum('monto'))['total'] or 0
        return Response({
            'ingresos': float(ingresos),
            'egresos':  float(egresos),
            'balance':  float(ingresos - egresos),
            'fecha':    timezone.now().date().isoformat(),
        })

    @action(detail=False, methods=['get'])
    def resumen_mensual(self, request):
        """
        Resumen de caja del mes, igual al calculo manual que se hacia en papel:
        Caja mes anterior (todo lo acumulado antes del mes) + Ganancias del mes
        (ingresos) - Gastos del mes (egresos) = Total caja al cierre del mes.
        ?mes=YYYY-MM  (default: mes actual)
        """
        import calendar

        mes_str = request.query_params.get('mes') or timezone.now().strftime('%Y-%m')
        if not re.fullmatch(r'20\d{2}-(0[1-9]|1[0-2])', mes_str):
            return Response({'detail': 'Mes inválido (use AAAA-MM).'}, status=400)
        anio, mes = (int(x) for x in mes_str.split('-'))
        primer_dia = date(anio, mes, 1)
        ultimo_dia = date(anio, mes, calendar.monthrange(anio, mes)[1])

        qs = TesoreriaMovimiento.objects.all()

        anteriores = qs.filter(fecha__lt=primer_dia)
        caja_anterior = (
            (anteriores.filter(tipo='INGRESO').aggregate(t=Sum('monto'))['t'] or 0)
            - (anteriores.filter(tipo='EGRESO').aggregate(t=Sum('monto'))['t'] or 0)
        )

        del_mes = qs.filter(fecha__gte=primer_dia, fecha__lte=ultimo_dia)
        ingresos_mes = del_mes.filter(tipo='INGRESO').aggregate(t=Sum('monto'))['t'] or 0
        egresos_mes = del_mes.filter(tipo='EGRESO').aggregate(t=Sum('monto'))['t'] or 0

        return Response({
            'mes':             mes_str,
            'caja_anterior':   float(caja_anterior),
            'ingresos_mes':    float(ingresos_mes),
            'egresos_mes':     float(egresos_mes),
            'total_caja':      float(caja_anterior) + float(ingresos_mes) - float(egresos_mes),
        })

    @action(detail=False, methods=['get', 'post'])
    def configuracion(self, request):
        """
        Reglas de la cuota semanal.
        Body (POST): { monto_semanal, dia_vencimiento (0=lunes), hora_vencimiento 'HH:MM', bloqueo_automatico }
        """
        if request.method == 'GET':
            return Response(cobranza.datos_configuracion())
        formulario = ConfigCobranzaSerializer(data=request.data)
        if not formulario.is_valid():
            primero = next(iter(formulario.errors.values()))[0]
            return Response({**formulario.errors, 'detail': str(primero)}, status=400)
        config = cobranza.guardar_configuracion(formulario.validated_data, request.user)
        registrar(request, 'USUARIO', request.user.pk, 'COBRANZA_CONFIGURADA',
                  detalle=f'${config.monto_semanal:.0f} · vence {cobranza.DIAS[config.dia_vencimiento]} '
                          f'{config.hora_vencimiento:%H:%M} · bloqueo automático '
                          f'{"activado" if config.bloqueo_automatico else "desactivado"}')
        return Response(cobranza.datos_configuracion(config))

    @action(detail=False, methods=['post'])
    def pagar_movil(self, request):
        """
        Registra el pago de cuota semanal de un móvil.
        Si la cuota no existe, la crea. Si ya existe, la marca como PAGADO.
        Body: { id_socio, monto, periodo (YYYY-MM-DD — lunes de la semana) }
        """
        from taxiasiste.utils.oracle_seq import nextval

        id_socio = campos.dato(request.data, 'id_socio', campos.entero_positivo)
        monto = campos.dato(request.data, 'monto', campos.monto)
        periodo = campos.dato(request.data, 'periodo', campos.fecha_iso)  # lunes de la semana

        if not id_socio or not monto or not periodo:
            return Response({'error': 'id_socio, monto y periodo son requeridos.'}, status=400)
        periodo_str = periodo.isoformat()

        try:
            socio = Socio.objects.get(pk=id_socio)
        except Socio.DoesNotExist:
            return Response({'error': 'Socio no encontrado.'}, status=404)

        periodo_date = periodo
        vencimiento = cobranza.dia_de_vencimiento(periodo_date, cobranza.configuracion())

        hoy = cobranza.hoy()
        cuota = Cuota.objects.filter(socio=socio, periodo=periodo_date).first()

        if not cuota:
            cuota = Cuota()
            cuota.id_cuota         = nextval('seq_cuotas')
            cuota.socio            = socio
            cuota.periodo          = periodo_date
            cuota.monto            = monto
            cuota.fecha_vencimiento = vencimiento
            cuota.estado_pago      = 'PENDIENTE'
            cuota.save()

        if cuota.estado_pago == 'PAGADO':
            return Response({'error': 'Esta cuota ya está pagada.'}, status=400)

        estado_anterior = cuota.estado_pago
        cuota.estado_pago = 'PAGADO'
        cuota.fecha_pago  = hoy
        cuota.save()

        mov = TesoreriaMovimiento()
        mov.id_movimiento   = nextval('seq_tesoreria_mov')
        mov.usuario_registra = request.user
        mov.cuota            = cuota
        mov.tipo             = 'INGRESO'
        mov.categoria        = 'CUOTA'
        mov.descripcion      = f'Pago cuota {periodo_str} — {socio}'
        mov.monto            = cuota.monto
        mov.fecha            = hoy
        mov.save()
        _anotar_pago(request, cuota, estado_anterior)
        cobranza.desbloquear_si_al_dia(socio)

        return Response({
            'message':    'Pago registrado correctamente.',
            'id_cuota':   cuota.id_cuota,
            'estado_pago':'PAGADO',
        })

    @action(detail=False, methods=['post'])
    def pagar_atrasos(self, request):
        """
        Paga todas las cuotas PENDIENTE/VENCIDO de un socio moroso,
        crea un movimiento de ingreso por cada una, desactiva sus bloqueos
        y reactiva al socio.
        Body: { id_socio }
        """
        from taxiasiste.utils.oracle_seq import nextval

        id_socio = campos.dato(request.data, 'id_socio', campos.entero_positivo)
        if not id_socio:
            return Response({'error': 'id_socio es requerido.'}, status=400)

        try:
            socio = Socio.objects.get(pk=id_socio)
        except Socio.DoesNotExist:
            return Response({'error': 'Socio no encontrado.'}, status=404)

        hoy = cobranza.hoy()
        cuotas_atrasadas = list(
            Cuota.objects.filter(cobranza.filtro_vencidas(), socio=socio).order_by('periodo')
        )

        if not cuotas_atrasadas:
            return Response({'error': 'Este socio no tiene cuotas atrasadas.'}, status=400)

        total_pagado = 0
        movimientos_ids = []
        for cuota in cuotas_atrasadas:
            estado_anterior = cuota.estado_pago
            cuota.estado_pago = 'PAGADO'
            cuota.fecha_pago  = hoy
            cuota.save()

            mov = TesoreriaMovimiento()
            mov.id_movimiento    = nextval('seq_tesoreria_mov')
            mov.usuario_registra = request.user
            mov.cuota            = cuota
            mov.tipo             = 'INGRESO'
            mov.categoria        = 'CUOTA'
            mov.descripcion      = f'Pago atraso cuota {cuota.periodo.strftime("%Y-%m")} — {socio}'
            mov.monto            = cuota.monto
            mov.fecha            = hoy
            mov.save()
            _anotar_pago(request, cuota, estado_anterior)
            total_pagado += float(cuota.monto)
            movimientos_ids.append(mov.id_movimiento)

        cobranza.desbloquear_si_al_dia(socio)

        return Response({
            'message':       f'{len(cuotas_atrasadas)} cuota(s) pagada(s). Socio desbloqueado.',
            'cuotas_pagadas': len(cuotas_atrasadas),
            'total_pagado':  total_pagado,
            'estado_socio':  socio.estado_socio,
        })

    @action(detail=False, methods=['post'])
    def anular_pago(self, request):
        """
        Deshace un pago de cuota marcado por error. No borra nada: la caja queda con el ingreso
        original y un egreso de anulacion por el mismo monto. La cuota vuelve a PENDIENTE, o a
        VENCIDO (y el socio queda bloqueado) si su plazo ya paso.
        Body: { id_cuota }
        """
        id_cuota = campos.dato(request.data, 'id_cuota', campos.entero_positivo, requerido=True)
        hoy = cobranza.hoy()
        config = cobranza.configuracion()

        with transaction.atomic():
            # Bloqueo de la fila: dos toques seguidos no anulan dos veces.
            cuota = Cuota.objects.select_for_update().filter(pk=id_cuota).first()
            if cuota is None:
                return Response({'error': 'Cuota no encontrada.'}, status=404)
            if cuota.estado_pago != 'PAGADO':
                return Response({'error': 'Esa cuota no figura como pagada.'}, status=400)

            socio = cuota.socio
            por_tipo = {
                fila['tipo']: fila['total']
                for fila in cuota.movimientos.values('tipo').annotate(total=Sum('monto'))
            }
            en_caja = (por_tipo.get('INGRESO') or 0) - (por_tipo.get('EGRESO') or 0)
            if en_caja > 0:
                TesoreriaMovimiento.objects.create(
                    usuario_registra=request.user,
                    cuota=cuota,
                    tipo='EGRESO',
                    categoria='CUOTA',
                    descripcion=f'Anulación pago cuota {cuota.periodo} — {socio}',
                    monto=en_caja,
                    fecha=hoy,
                )

            vencida = cobranza.momento_limite(cuota.fecha_vencimiento, config) <= cobranza.ahora_chile()
            cuota.estado_pago = 'VENCIDO' if vencida else 'PENDIENTE'
            cuota.fecha_pago = None
            cuota.save(update_fields=['estado_pago', 'fecha_pago'])

            if vencida and socio.estado_socio != 'INACTIVO':
                cobranza.bloquear_por_cuota(socio, f'Pago anulado de la cuota del {cuota.periodo}', request.user)

            registrar(request, 'CUOTA', cuota.id_cuota, 'PAGO_ANULADO', anterior='PAGADO',
                      nuevo=cuota.estado_pago, detalle=_detalle_cuota(cuota))

        return Response({
            'message': 'Pago anulado.',
            'estado_pago': cuota.estado_pago,
            'estado_socio': socio.estado_socio,
        })

    @action(detail=False, methods=['post'])
    def registrar_pago_cuota(self, request):
        """Marca una cuota como PAGADA y crea el movimiento de ingreso."""
        id_cuota = campos.dato(request.data, 'id_cuota', campos.entero_positivo, requerido=True)
        observacion = campos.dato(request.data, 'observacion', campos.texto_libre, maximo=300)
        try:
            cuota = Cuota.objects.get(pk=id_cuota)
        except Cuota.DoesNotExist:
            return Response({'error': 'Cuota no encontrada.'}, status=404)

        if cuota.estado_pago == 'PAGADO':
            return Response({'error': 'La cuota ya está pagada.'}, status=400)

        estado_anterior = cuota.estado_pago
        cuota.estado_pago = 'PAGADO'
        cuota.fecha_pago = timezone.now().date()
        if observacion:
            cuota.observacion = observacion
        cuota.save()

        mov = TesoreriaMovimiento(
            usuario_registra=request.user,
            cuota=cuota,
            tipo='INGRESO',
            categoria='CUOTA',
            descripcion=f'Pago cuota {cuota.periodo} — {cuota.socio}',
            monto=cuota.monto,
            fecha=timezone.now().date(),
        )
        mov.save()
        _anotar_pago(request, cuota, estado_anterior)
        cobranza.desbloquear_si_al_dia(cuota.socio)

        return Response({
            'message': 'Cuota pagada registrada correctamente.',
            'movimiento': TesoreriaMovimientoSerializer(mov).data,
        })
