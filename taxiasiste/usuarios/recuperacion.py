"""
Recuperar la clave con confirmacion por correo ("olvide mi clave").

Antes la clave se cambiaba apenas alguien escribia un correo: quien conocia el correo de otra
persona podia dejarla fuera de su cuenta. Ahora pedir la recuperacion no cambia nada; manda un
codigo al correo y la clave solo cambia cuando la persona lo escribe, junto con la clave nueva
que ella misma elige (la clave nunca viaja por correo).

El codigo no se guarda en ninguna tabla: se calcula con una firma (HMAC) de la cuenta, su clave
actual, su correo y el tramo de tiempo. Por eso:
  - sirve una sola vez: al cambiar la clave la firma deja de coincidir;
  - cambiar el correo de la cuenta lo anula;
  - dura entre RECUPERACION_MINUTOS y el doble (se aceptan el tramo actual y el anterior);
  - el codigo de una cuenta no sirve en otra.
Son 8 caracteres de un alfabeto de 30 (unos 39 bits): con los limites de intentos no se adivina.
"""
import hashlib
import hmac
import time

from django.conf import settings
from django.core.cache import cache
from rest_framework.throttling import BaseThrottle

SAL = 'taxiasiste.recuperacion'
# Sin 0/O, 1/I/L ni U: se lee del correo y se escribe a mano, muchas veces desde un celular.
ALFABETO = '23456789ABCDEFGHJKMNPQRSTVWXYZ'
LARGO = 8


def _ahora():
    return time.time()


def _tramo(ahora):
    return int(ahora // (settings.RECUPERACION_MINUTOS * 60))


def _codigo_del_tramo(usuario, tramo):
    mensaje = f'{SAL}|{usuario.pk}|{usuario.password_hash}|{(usuario.email or "").lower()}|{tramo}'
    firma = hmac.new(settings.SECRET_KEY.encode(), mensaje.encode(), hashlib.sha256).digest()
    numero = int.from_bytes(firma, 'big') % len(ALFABETO) ** LARGO
    letras = []
    for _ in range(LARGO):
        numero, resto = divmod(numero, len(ALFABETO))
        letras.append(ALFABETO[resto])
    return ''.join(letras)


def generar_codigo(usuario):
    """El codigo vigente de la cuenta (el mismo durante todo el tramo, ver arriba)."""
    return _codigo_del_tramo(usuario, _tramo(_ahora()))


def formatear(codigo):
    """ABCD-EFGH: el guion es solo para leerlo mejor."""
    return f'{codigo[:LARGO // 2]}-{codigo[LARGO // 2:]}'


def normalizar_codigo(valor):
    """
    Lo que la persona escribio, listo para comparar: sin espacios ni guiones y en mayusculas.
    None si no puede ser un codigo (no es texto, o trae caracteres que el alfabeto no tiene).
    """
    if not isinstance(valor, str) or len(valor) > 20:
        return None
    limpio = ''.join(c for c in valor.upper() if c not in ' -')
    if len(limpio) != LARGO or any(c not in ALFABETO for c in limpio):
        return None
    return limpio


def codigo_valido(usuario, codigo):
    """True si `codigo` (ya normalizado) es el vigente de la cuenta o el del tramo anterior."""
    tramo = _tramo(_ahora())
    valido = False
    for candidato in (tramo, tramo - 1):  # sin cortar al primero: tarda lo mismo acierte o no
        valido |= hmac.compare_digest(_codigo_del_tramo(usuario, candidato), codigo)
    return valido


# ── Limites ──────────────────────────────────────────────────────────────────
def permitir_envio(usuario):
    """
    False si a esta cuenta ya se le mando un codigo hace poco: evita que alguien llene la casilla
    de otra persona de correos. Como el codigo es el mismo en todo el tramo, no se pierde nada.
    """
    return cache.add(f'recuperacion-envio:{usuario.pk}', 1, settings.RECUPERACION_ENVIO_SEGUNDOS)


def _clave_intentos(request, email):
    return f'recuperacion-fallos:{BaseThrottle().get_ident(request)}:{(email or "").lower()[:100]}'


def bloqueado(request, email):
    return cache.get(_clave_intentos(request, email), 0) >= settings.RECUPERACION_MAX_INTENTOS


def registrar_fallo(request, email):
    """Suma un codigo erroneo (por IP y correo) y devuelve cuantos van seguidos."""
    clave = _clave_intentos(request, email)
    fallos = cache.get(clave, 0) + 1
    cache.set(clave, fallos, settings.RECUPERACION_BLOQUEO_SEGUNDOS)
    return fallos


def limpiar_fallos(request, email):
    cache.delete(_clave_intentos(request, email))
