"""Nombre público de un usuario.

Algunos usuarios se registraron con su correo como nombre (p. ej.
'flowzeta34@gmail.com'). En todo lo que ven los demás se muestra solo lo
anterior a la '@'. El nombre guardado y el login no cambian: /auth/me, login y
las rutas de admin siguen devolviendo el nombre completo.
"""

FALLBACK = 'Usuario'


def public_name(name):
    if not name or '@' not in name:
        return name
    shown = name.split('@', 1)[0].strip()
    return shown or FALLBACK


def has_visible_part(name):
    """False si el nombre es '@algo' (no queda nada que mostrar)."""
    return not name or '@' not in name or bool(name.split('@', 1)[0].strip())


def public_name_owner(name, existing_names):
    """El nombre existente que se mostraría igual que `name` sin distinguir
    mayúsculas (Flowzeta34 = flowzeta34), o None."""
    shown = (public_name(name) or '').casefold()
    for other in existing_names:
        if (public_name(other) or '').casefold() == shown:
            return other
    return None
