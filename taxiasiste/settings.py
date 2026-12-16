"""
Django settings for taxiasiste project.
"""

from datetime import timedelta
from pathlib import Path

from corsheaders.defaults import default_headers
from decouple import config

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = config('SECRET_KEY')
DEBUG = config('DEBUG', default=False, cast=bool)

# Clave "TaxiAsiste - Backend" (Geocoding API + Directions API) -- ver taxiasiste/views.py
GOOGLE_MAPS_API_KEY = config('GOOGLE_MAPS_API_KEY', default='')

# Correo saliente (bienvenida + recuperacion de clave) via Gmail -- ver
# taxiasiste/usuarios/emails.py. EMAIL_HOST_PASSWORD es una "clave de app"
# de Gmail (16 caracteres), no la clave normal de la cuenta.
EMAIL_BACKEND = 'django.core.mail.backends.smtp.EmailBackend'
EMAIL_HOST = 'smtp.gmail.com'
EMAIL_PORT = 587
EMAIL_TIMEOUT = 10  # si el correo no responde, no deja colgada la accion que lo envia
EMAIL_USE_TLS = True
EMAIL_HOST_USER = config('EMAIL_HOST_USER', default='')
EMAIL_HOST_PASSWORD = config('EMAIL_HOST_PASSWORD', default='')
DEFAULT_FROM_EMAIL = config('DEFAULT_FROM_EMAIL', default='TaxiAsiste <noreply@taxiasiste.cl>')

# Link de descarga directa del APK (distribucion temporal antes de Play Store).
APK_DOWNLOAD_URL = config('APK_DOWNLOAD_URL', default='')

# Direccion del panel web, para el correo de bienvenida del personal administrativo.
# Sin valor, el correo sale sin enlace.
PANEL_WEB_URL = config('PANEL_WEB_URL', default='')

# Fila virtual (ver taxiasiste/moviles/fila_logic.py y el comando retirar_inactivos_fila).
# Un movil EN_ESPERA que lleva mas de estos minutos sin reportar ubicacion sale de la fila.
FILA_INACTIVIDAD_MIN = config('FILA_INACTIVIDAD_MIN', default=5, cast=int)
# Segundos que tiene un conductor llamado para pulsar "Voy" antes de pasar al final de la fila.
FILA_LLAMADO_SEGUNDOS = config('FILA_LLAMADO_SEGUNDOS', default=180, cast=int)
# Cupos de la salida del hospital: los moviles que ya confirmaron "Voy" y los llamados que van
# en camino ocupan un cupo; con todos ocupados el paletero no puede llamar a otro de la base.
FILA_SALIDA_CUPOS = config('FILA_SALIDA_CUPOS', default=3, cast=int)
# Entrar a la fila base solo estando en la base (ver moviles/geocerca.py). Apagado hasta probarlo en terreno.
# El punto es el centro del lugar donde esperan los moviles (Plaza Yugoslavia, Cerro Navia).
FILA_GEOCERCA_ACTIVA = config('FILA_GEOCERCA_ACTIVA', default=False, cast=bool)
FILA_BASE_LAT = config('FILA_BASE_LAT', default=-33.42546, cast=float)
FILA_BASE_LNG = config('FILA_BASE_LNG', default=-70.74574, cast=float)
FILA_BASE_RADIO_M = config('FILA_BASE_RADIO_M', default=80, cast=int)
# Minutos que se sigue mostrando a quien salio de la fila (?vigentes=1), para avisarle por que salio.
FILA_SALIDAS_RECIENTES_MIN = 60

# Dominios o IP por los que responde la API, separados por coma. Con DEBUG apagado (servidor) hay
# que indicarlos en el .env: ALLOWED_HOSTS=midominio.cl. Si faltan, solo responde en el propio equipo.
ALLOWED_HOSTS = [
    dominio.strip()
    for dominio in config('ALLOWED_HOSTS', default='*' if DEBUG else 'localhost,127.0.0.1').split(',')
    if dominio.strip()
]

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'rest_framework',
    'rest_framework_simplejwt.token_blacklist',
    'corsheaders',
    'drf_spectacular',
    'taxiasiste.usuarios',
    'taxiasiste.socios',
    'taxiasiste.solicitudes',
    'taxiasiste.moviles',
    'taxiasiste.reportes',
    'taxiasiste.agenda',
]

MIDDLEWARE = [
    'corsheaders.middleware.CorsMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'taxiasiste.utils.seguridad.RechazarNulosMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'taxiasiste.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'taxiasiste.wsgi.application'

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': config('POSTGRES_DB', default='taxiasiste_dev'),
        'USER': config('POSTGRES_USER', default='postgres'),
        'PASSWORD': config('POSTGRES_PASSWORD'),
        'HOST': config('POSTGRES_HOST', default='localhost'),
        'PORT': config('POSTGRES_PORT', default='5432'),
        # Segundos que se reutiliza una conexion a la base (0 = abrir una por peticion, como en local).
        # En el servidor se sube (por ejemplo 60) para no pagar un nuevo ingreso a la base en cada peticion.
        'CONN_MAX_AGE': config('CONN_MAX_AGE', default=0, cast=int),
        # Comprueba que la conexion reutilizada siga viva antes de usarla (la base puede reiniciarse).
        'CONN_HEALTH_CHECKS': True,
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]

LANGUAGE_CODE = 'en-us'

TIME_ZONE = 'UTC'

USE_I18N = True

USE_TZ = True

STATIC_URL = 'static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'

MEDIA_URL = 'media/'
# En el servidor los documentos subidos van fuera de la carpeta del codigo (variable MEDIA_ROOT).
MEDIA_ROOT = config('MEDIA_ROOT', default=str(BASE_DIR / 'media'))

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

REST_FRAMEWORK = {
    'DEFAULT_SCHEMA_CLASS': 'drf_spectacular.openapi.AutoSchema',
    'DEFAULT_AUTHENTICATION_CLASSES': (
        'taxiasiste.authentication.UsuarioJWTAuthentication',
    ),
    'DEFAULT_PERMISSION_CLASSES': (
        'rest_framework.permissions.IsAuthenticated',
    ),
    'DEFAULT_PARSER_CLASSES': (
        'taxiasiste.utils.seguridad.SoloObjetoJSONParser',
        'rest_framework.parsers.FormParser',
        'rest_framework.parsers.MultiPartParser',
    ),
    'EXCEPTION_HANDLER': 'taxiasiste.utils.errores.manejar_errores',
    'DEFAULT_THROTTLE_CLASSES': (
        'rest_framework.throttling.AnonRateThrottle',
        'rest_framework.throttling.UserRateThrottle',
    ),
    # Holgados para el uso normal (la web y la app consultan cada pocos segundos).
    'DEFAULT_THROTTLE_RATES': {
        'anon': config('LIMITE_ANONIMO', default='120/min'),
        'user': config('LIMITE_USUARIO', default='900/min'),
        'ingreso': config('LIMITE_INGRESO', default='60/min'),
        'recuperacion': config('LIMITE_RECUPERACION', default='10/hour'),
        'recuperacion_codigo': config('LIMITE_RECUPERACION_CODIGO', default='20/hour'),
        'mapas': config('LIMITE_MAPAS', default='120/min'),
    },
    # Proxies delante de Django (1 con nginx): sin esto el limite por IP se puede falsear
    # con la cabecera X-Forwarded-For, o todos los clientes cuentan como uno solo.
    'NUM_PROXIES': config('NUM_PROXIES', default=0, cast=int),
}

# Claves erroneas seguidas (por usuario e IP) antes de frenar el ingreso, y por cuanto tiempo.
LOGIN_MAX_INTENTOS = config('LOGIN_MAX_INTENTOS', default=5, cast=int)
LOGIN_BLOQUEO_SEGUNDOS = config('LOGIN_BLOQUEO_SEGUNDOS', default=300, cast=int)

# Recuperar la clave con el codigo que llega por correo (ver usuarios/recuperacion.py): el codigo vale
# al menos RECUPERACION_MINUTOS (y nunca mas del doble); tras RECUPERACION_MAX_INTENTOS codigos erroneos
# seguidos (por IP y correo) se frena el paso; a una cuenta no se le manda otro codigo antes de
# RECUPERACION_ENVIO_SEGUNDOS.
RECUPERACION_MINUTOS = config('RECUPERACION_MINUTOS', default=15, cast=int)
RECUPERACION_MAX_INTENTOS = config('RECUPERACION_MAX_INTENTOS', default=5, cast=int)
RECUPERACION_BLOQUEO_SEGUNDOS = config('RECUPERACION_BLOQUEO_SEGUNDOS', default=900, cast=int)
RECUPERACION_ENVIO_SEGUNDOS = config('RECUPERACION_ENVIO_SEGUNDOS', default=120, cast=int)

# Cuerpo de una peticion (sin contar archivos) y parte de un archivo que se mantiene en memoria.
DATA_UPLOAD_MAX_MEMORY_SIZE = 1024 * 1024
DATA_UPLOAD_MAX_NUMBER_FIELDS = 200
FILE_UPLOAD_MAX_MEMORY_SIZE = 2 * 1024 * 1024
X_FRAME_OPTIONS = 'DENY'

# Confirmacion con contrasena para acciones sensibles (ver usuarios/confirmacion.py)
CONFIRMACION_SEGUNDOS = 120
CONFIRMACION_MAX_INTENTOS = 5
CONFIRMACION_BLOQUEO_SEGUNDOS = 300

SIMPLE_JWT = {
    'ACCESS_TOKEN_LIFETIME': timedelta(hours=8),
    'REFRESH_TOKEN_LIFETIME': timedelta(days=1),
    # ROTATE_REFRESH_TOKENS+BLACKLIST_AFTER_ROTATION se probaron y se
    # DESCARTARON: con varios pollers concurrentes compartiendo el mismo
    # refresh token (fila, solicitudes, notificaciones, ubicacion en
    # background), si dos de ellos refrescan casi al mismo tiempo -- lo mas
    # probable justo cuando el access token de 8h vence -- el segundo usa un
    # refresh que el primero ya dejo en blacklist, y ese poller queda
    # muerto hasta el proximo login manual. Esto se vio en produccion: el
    # GPS del conductor dejaba de actualizarse "despues de un rato" tanto en
    # el mapa web como en su propio celular, y solo un logout+login lo
    # arreglaba. El refresh token ahora es reutilizable durante toda su
    # vida (1 dia) como antes -- el blacklist en si sigue activo para el
    # logout explicito (POST /api/logout/), que es una accion unica y
    # deliberada, no un hot path con carreras.
}

SPECTACULAR_SETTINGS = {
    'TITLE': 'TaxiAsiste API',
    'VERSION': '1.0.0',
    'SCHEMA_PATH_PREFIX': '/api/',
    'SECURITY': [{'jwtAuth': []}],
    'APPEND_COMPONENTS': {
        'securitySchemes': {
            'jwtAuth': {
                'type': 'http',
                'scheme': 'bearer',
                'bearerFormat': 'JWT',
            }
        }
    },
}

# Origenes (esquema + dominio, separados por coma) desde los que un navegador puede llamar a la API.
# En el servidor el panel y la API comparten origen (nginx), asi que no hace falta ninguno: se deja vacio.
CORS_ALLOWED_ORIGINS = [
    origen.strip()
    for origen in config('CORS_ALLOWED_ORIGINS', default='http://localhost:3000,http://localhost:5173').split(',')
    if origen.strip()
]
# Origenes de confianza para formularios con cookie (solo el panel /admin/, que existe unicamente con DEBUG).
CSRF_TRUSTED_ORIGINS = [o.strip() for o in config('CSRF_TRUSTED_ORIGINS', default='').split(',') if o.strip()]

# Detras de nginx con HTTPS (USAR_HTTPS=True en el servidor, una vez instalado el certificado):
# Django confia en la cabecera que nginx agrega para saber que la conexion original era segura y
# marca las cookies como solo-HTTPS. En local y por IP (sin HTTPS) se deja en False.
USAR_HTTPS = config('USAR_HTTPS', default=False, cast=bool)
if USAR_HTTPS:
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_CONTENT_TYPE_NOSNIFF = True
    SECURE_REFERRER_POLICY = 'same-origin'

# Los contadores de intentos de ingreso y los limites de peticiones se guardan en la cache. Por defecto
# vive en la memoria de cada proceso (suficiente en local, donde corre uno solo). En el servidor hay
# varios procesos de Gunicorn: con CACHE_DIR los comparten en una carpeta, y el limite de intentos
# vale lo mismo sin importar que proceso atienda la peticion.
_CACHE_DIR = config('CACHE_DIR', default='')
if _CACHE_DIR:
    CACHES = {'default': {'BACKEND': 'django.core.cache.backends.filebased.FileBasedCache', 'LOCATION': _CACHE_DIR}}

# Registro de lo que ocurre en el servidor: sale por la salida estandar, y systemd lo guarda en el
# diario (journalctl). Sin esto, con DEBUG apagado Django no escribe en ningun lado el detalle de un error 500.
# django.request solo registra los errores del servidor (5xx): sin ese limite, cada 401, 403 o 404
# normal quedaria como una advertencia en el registro.
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {'simple': {'format': '%(asctime)s %(levelname)s %(name)s: %(message)s'}},
    'handlers': {'consola': {'class': 'logging.StreamHandler', 'formatter': 'simple'}},
    'root': {'handlers': ['consola'], 'level': config('LOG_LEVEL', default='WARNING')},
    'loggers': {'django.request': {'level': 'ERROR'}},
}

# Cabeceras que el navegador puede mandar desde el panel web. X-Confirmacion lleva el permiso
# que se obtiene al confirmar la contrasena (ver usuarios/confirmacion.py): si no esta en esta
# lista, el navegador bloquea la peticion real tras la comprobacion previa (preflight) y las
# acciones sensibles (editar, dar de baja, bloquear...) fallan en el panel aunque el servidor
# las aceptaria.
CORS_ALLOW_HEADERS = (*default_headers, 'x-confirmacion')

# --- Reservas (viajes programados) ---------------------------------------
# Todo en un solo lugar para ajustar las reglas sin tocar codigo.
RESERVA_MARGEN_MIN = 15               # colchon antes y despues de cada reserva
# Se agenda para hoy o para manana, a cualquier hora. Para limitar las recogidas, poner 'HH:MM' en las dos
# (hora de Chile).
RESERVA_RECOGIDA_DESDE = ''
RESERVA_RECOGIDA_HASTA = ''
# Reparto parejo: tope de reservas de un conductor para un mismo dia. El tope se libera cuando
# faltan RESERVA_LIBERA_TOPE_H horas y la reserva sigue sin conductor, para no dejar botado al pasajero.
RESERVA_MAX_POR_DIA = 2
RESERVA_LIBERA_TOPE_H = 2
# Horario en que se atiende el registro de carreras (solicitudes y reservas), hora de Chile.
# Vacias = sin limite (el sistema funciona siempre). El horario de la central telefonica es un acuerdo del
# sindicato, no una restriccion del programa. Se puede limitar por variable de entorno.
ATENCION_DESDE = config('ATENCION_DESDE', default='')
ATENCION_HASTA = config('ATENCION_HASTA', default='')
# Duracion supuesta (recogida -> hospital) cuando no se puede calcular la de una carrera del dia.
CARRERA_DURACION_SUPUESTA_S = 20 * 60
RESERVA_ANTICIPACION_MIN = 30         # minimo de anticipacion al crear una reserva
RESERVA_SOLTAR_SIN_PENALIZACION_H = 2 # soltar con menos de esto = "soltada tarde" (incumplimiento)
RESERVA_EN_CAMINO_DESDE_MIN = 60           # "Voy en camino" se habilita desde 60 min antes de la recogida
RESERVA_ALERTA_SIN_CONDUCTOR_MIN = 30      # alerta a Central si nadie la tomo a 30 min de la hora maxima de salida
RESERVA_TOLERANCIA_CONFIRMACION_MIN = 5    # alerta si el conductor no confirmo 5 min despues de su hora maxima de salida
RESERVA_ESPERA_PASAJERO_MIN = 10           # el conductor espera 10 min antes de cerrar "pasajero no se presento"
PASAJERO_MAX_INCUMPLIMIENTOS = 3           # a la 3a vez no puede pedir moviles a domicilio
