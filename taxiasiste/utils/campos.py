"""
Reglas de campos del sistema, en un solo lugar.

La inyeccion SQL no se evita filtrando caracteres: la evita el ORM, que siempre manda los valores
como parametros. Estas reglas cuidan que cada dato tenga la forma que corresponde (y que no
entren etiquetas HTML ni caracteres de control), sin rechazar nombres legitimos como O'Higgins.
"""
import re
from datetime import date
from decimal import Decimal

from rest_framework import serializers

CONTROL_RE = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]')
SIGNOS_TEXTO = " \n\r\t.,:()-_°º#/¿?¡!'’$%&+"
SIGNOS_CLAVE = '!@#$%&*()_-+=.,?:'
EMAIL_RE = re.compile(r'^[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}$')
SIGNOS_NOMBRE = " '’.-"
SIGNOS_DIRECCION = " .,#-°º/'()&:+"
USERNAME_RE = re.compile(r'^[A-Za-z0-9._-]{3,30}$')
TELEFONO_CL_RE = re.compile(r'^(?:56)?(9\d{8})$')
TELEFONO_PASAJERO_RE = re.compile(r'^(?:56)?([29]\d{8})$')
PATENTE_RE = re.compile(r'^([A-Z]{2}\d{4}|[A-Z]{4}\d{2})$')

PASSWORD_MIN_LEN = 8
PASSWORD_MAX_LEN = 72
MONTO_MAXIMO = 100_000_000


def _error(mensaje):
    raise serializers.ValidationError(mensaje)


def _limpio(valor, maximo, multilinea=False):
    """Texto sin espacios sobrantes ni caracteres de control. None si viene vacio."""
    if valor is None:
        return None
    if not isinstance(valor, str):
        _error('Debe ser un texto.')
    if CONTROL_RE.search(valor) or (not multilinea and ('\n' in valor or '\r' in valor)):
        _error('Contiene caracteres no permitidos.')
    valor = valor.strip()
    if len(valor) > maximo:
        _error(f'Máximo {maximo} caracteres.')
    return valor or None


def texto_libre(valor, maximo=500):
    """Observaciones, motivos y descripciones: letras, numeros y puntuacion de uso comun."""
    valor = _limpio(valor, maximo, multilinea=True)
    if valor and not all(c.isalnum() or c in SIGNOS_TEXTO for c in valor):
        _error('Contiene signos no permitidos.')
    return valor


def nombre_persona(valor, maximo=60):
    valor = _limpio(valor, maximo)
    if valor is None:
        return None
    if not all(c.isalpha() or c in SIGNOS_NOMBRE for c in valor):
        _error('Usa solo letras.')
    if not valor[0].isalpha():
        _error('Debe comenzar con una letra.')
    if sum(c.isalpha() for c in valor) < 2:
        _error('Debe tener al menos 2 letras.')
    return ' '.join(valor.split())


def direccion(valor, maximo=200):
    valor = _limpio(valor, maximo)
    if valor is None:
        return None
    if not all(c.isalnum() or c in SIGNOS_DIRECCION for c in valor):
        _error('La dirección tiene caracteres no permitidos.')
    if not any(c.isalnum() for c in valor):
        _error('Ingresa una dirección válida.')
    return ' '.join(valor.split())


def alfanumerico(valor, maximo=50):
    """Marca y modelo de vehiculo."""
    valor = _limpio(valor, maximo)
    if valor and not all(c.isalnum() or c in ' -./' for c in valor):
        _error('Usa solo letras y números.')
    return valor


def solo_letras(valor, maximo=30):
    """Color de vehiculo."""
    valor = _limpio(valor, maximo)
    if valor and not all(c.isalpha() or c in ' -/' for c in valor):
        _error('Usa solo letras.')
    return valor


def telefono_chile(valor):
    """Celular chileno: devuelve '+569XXXXXXXX'. Vacio (o solo el prefijo +569) devuelve None."""
    valor = _limpio(valor, 30)
    if valor is None:
        return None
    if not re.fullmatch(r'\+?[\d\s()-]+', valor):
        _error('Teléfono inválido: usa solo números.')
    digitos = re.sub(r'\D', '', valor)
    if digitos in ('569', '56'):
        return None
    encontrado = TELEFONO_CL_RE.match(digitos)
    if not encontrado:
        _error('Teléfono inválido: debe ser un celular de Chile (+569 y 8 dígitos).')
    return f'+56{encontrado.group(1)}'


def telefono_pasajero(valor):
    """
    Telefono de un pasajero: celular '+569XXXXXXXX' o fijo de Santiago '+562XXXXXXXX'.
    Vacio (o solo el prefijo +56, +569 o +562) devuelve None. Los socios y usuarios siguen con
    `telefono_chile` (solo celular), porque a ellos se les escribe por WhatsApp.
    """
    valor = _limpio(valor, 30)
    if valor is None:
        return None
    if not re.fullmatch(r'\+?[\d\s()-]+', valor):
        _error('Teléfono inválido: usa solo números.')
    digitos = re.sub(r'\D', '', valor)
    if digitos in ('56', '569', '562'):
        return None
    encontrado = TELEFONO_PASAJERO_RE.match(digitos)
    if not encontrado:
        _error('Teléfono inválido: debe ser un celular (+569 y 8 dígitos) o un fijo de Santiago (+562 y 8 dígitos).')
    return f'+56{encontrado.group(1)}'


def limpiar_rut(valor):
    """RUT sin puntos, guion ni espacios, con la K en mayuscula (la forma en que se guarda)."""
    return re.sub(r'[.\s-]', '', valor or '').upper()


def formatear_rut(valor):
    """'123456785' -> '12345678-5'. Solo para mostrar."""
    limpio = limpiar_rut(valor)
    return f'{limpio[:-1]}-{limpio[-1]}' if len(limpio) > 1 else limpio


def variantes_rut(valor):
    """Como puede estar guardado un RUT: sin guion (actual) o con guion (registros antiguos)."""
    return [limpiar_rut(valor), formatear_rut(valor)]


def digito_verificador(cuerpo):
    suma, factor = 0, 2
    for c in reversed(cuerpo):
        suma += int(c) * factor
        factor = 2 if factor == 7 else factor + 1
    resto = 11 - suma % 11
    return {11: '0', 10: 'K'}.get(resto, str(resto))


def rut(valor):
    """Valida el digito verificador (modulo 11) y devuelve el RUT sin guion."""
    limpio = limpiar_rut(_limpio(valor, 14))
    if not re.fullmatch(r'[1-9]\d{6,7}[\dK]', limpio):
        _error('RUT inválido.')
    if digito_verificador(limpio[:-1]) != limpio[-1]:
        _error('RUT inválido: el dígito verificador no coincide.')
    return limpio


def patente(valor):
    limpio = re.sub(r'[\s-]', '', _limpio(valor, 10) or '').upper()
    if not PATENTE_RE.match(limpio):
        _error('Patente inválida (ej. ABCD12 o AB1234).')
    return limpio


def username(valor):
    valor = _limpio(valor, 30)
    if valor is None or not USERNAME_RE.match(valor):
        _error('Usuario inválido: 3 a 30 letras, números, punto, guion o guion bajo.')
    return valor


def email(valor):
    valor = _limpio(valor, 100)
    if valor is None or not EMAIL_RE.match(valor):
        _error('Correo inválido.')
    return valor


def password_nueva(valor):
    if not isinstance(valor, str):
        _error('Contraseña inválida.')
    if len(valor) < PASSWORD_MIN_LEN:
        _error(f'La nueva contraseña debe tener al menos {PASSWORD_MIN_LEN} caracteres.')
    if len(valor) > PASSWORD_MAX_LEN:
        _error(f'La contraseña admite hasta {PASSWORD_MAX_LEN} caracteres.')
    if not all(c.isalnum() or c in SIGNOS_CLAVE for c in valor):
        _error('La contraseña admite letras, números y signos como ! @ # $ * . _ - (sin espacios ni comillas).')
    if not re.search(r'[^\W\d_]', valor) or not re.search(r'\d', valor):
        _error('La contraseña debe tener letras y números.')
    return valor


def monto(valor):
    """Pesos chilenos: entero positivo. Acepta '5000' o '5000.00'."""
    texto = str(valor).strip() if isinstance(valor, (str, int, float, Decimal)) and not isinstance(valor, bool) else ''
    if not re.fullmatch(r'\d{1,9}(\.0{1,2})?', texto):
        _error('Monto inválido: ingresa un número entero, sin puntos ni signos.')
    numero = int(float(texto))
    if not 0 < numero <= MONTO_MAXIMO:
        _error('El monto debe ser mayor que cero y razonable.')
    return numero


def entero_positivo(valor):
    texto = str(valor).strip() if isinstance(valor, (str, int)) and not isinstance(valor, bool) else ''
    if not re.fullmatch(r'[1-9]\d{0,9}', texto):
        _error('Identificador inválido.')
    return int(texto)


def fecha_iso(valor):
    try:
        resultado = date.fromisoformat(valor)
    except (TypeError, ValueError):
        _error('Fecha inválida (use AAAA-MM-DD).')
    if not 2000 <= resultado.year <= 2100:
        _error('Fecha fuera de rango.')
    return resultado


def dato(origen, nombre, regla, requerido=False, **opciones):
    """
    Lee un valor de request.data o request.query_params y le aplica su regla. El error sale como
    400 con el nombre del campo.
    """
    valor = origen.get(nombre)
    try:
        if valor is not None and valor != '':
            valor = regla(valor, **opciones)
        else:
            valor = None
        if requerido and valor is None:
            _error('Este campo es obligatorio.')
    except serializers.ValidationError as error:
        raise serializers.ValidationError({nombre: error.detail, 'detail': error.detail[0]}) from None
    return valor


class ReglasCamposMixin:
    """
    Para ModelSerializer: aplica `reglas = {campo: funcion}` a lo que se esta creando o cambiando.
    Un valor que no cambia se respeta tal como esta guardado, para que un registro antiguo no
    impida editar los demas campos.
    """

    reglas = {}

    def _sin_cambio(self, campo, valor):
        if self.instance is None:
            return False
        actual = getattr(self.instance, campo, None)
        if campo == 'rut':
            return limpiar_rut(valor) == limpiar_rut(actual)
        return valor == actual

    def validate(self, attrs):
        attrs = super().validate(attrs)
        errores = {}
        for campo, regla in self.reglas.items():
            if campo not in attrs:
                continue
            valor = attrs[campo]
            if self._sin_cambio(campo, valor):
                attrs[campo] = getattr(self.instance, campo)
                continue
            if valor is None or valor == '':
                continue  # si es obligatorio ya lo exigio el campo
            try:
                attrs[campo] = regla(valor)
            except serializers.ValidationError as error:
                errores[campo] = error.detail
        if errores:
            raise serializers.ValidationError(errores)
        return attrs
