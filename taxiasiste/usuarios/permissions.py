from rest_framework.permissions import BasePermission


def rol_de(request):
    return getattr(getattr(request.user, 'rol', None), 'nombre_rol', None)


def con_rol(*roles):
    """Permiso para los roles indicados. Es el control real: lo que oculta la pantalla no protege."""
    permitidos = frozenset(roles)

    class ConRol(BasePermission):
        def has_permission(self, request, view):
            return rol_de(request) in permitidos

    ConRol.__name__ = 'ConRol' + ''.join(sorted(permitidos))
    return ConRol


# Los mismos grupos que el menu del panel web (config/permisos.ts del Frontend).
EsAdministrador = con_rol('Administrador')
EsAdminOCentral = con_rol('Administrador', 'Central')
VeSocios = con_rol('Administrador', 'Tesorero', 'Secretario')
ManejaDinero = con_rol('Administrador', 'Tesorero')
VeDashboard = con_rol('Administrador', 'Central', 'Tesorero', 'Secretario')
ManejaAgenda = con_rol('Administrador', 'Secretario')
