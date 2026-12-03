from rest_framework import serializers

from taxiasiste.utils import campos

# Dominios de ejemplo/prueba: no reciben correo real, asi que una cuenta creada con
# uno de ellos quedaria sin forma de entregar las credenciales.
DOMINIOS_NO_REALES = {
    'example.com', 'example.org', 'example.net', 'example.cl', 'ejemplo.cl', 'ejemplo.com',
    'test.com', 'test.cl', 'prueba.cl', 'correo.test', 'mail.com.invalid',
}


def es_correo_real(email):
    dominio = (email or '').rsplit('@', 1)[-1].lower()
    return bool(dominio) and dominio not in DOMINIOS_NO_REALES and not dominio.endswith(('.test', '.invalid', '.example', '.local'))


def validar_correo_real(email, excluir_pk=None):
    """Correo con dominio real y que no use otra cuenta (sin distinguir mayusculas)."""
    from .models import Usuario

    email = campos.email(email)
    if not es_correo_real(email):
        raise serializers.ValidationError('Ingresa un correo real: ahí se envían las credenciales.')
    usados = Usuario.objects.filter(email__iexact=email)
    if excluir_pk is not None:
        usados = usados.exclude(pk=excluir_pk)
    if usados.exists():
        raise serializers.ValidationError('Ese correo ya está en uso por otra cuenta.')
    return email.lower()


def normalizar_rut(valor):
    """'12.345.678-5' -> '123456785' (asi se guarda). Valida el digito verificador."""
    return campos.rut(valor or '')


def normalizar_patente(valor):
    return campos.patente(valor or '')
