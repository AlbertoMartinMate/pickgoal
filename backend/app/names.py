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
