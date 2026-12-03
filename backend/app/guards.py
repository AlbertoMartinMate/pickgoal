"""
Protección de datos de usuarios reales.

Regla: un usuario real (is_bot=False) nunca puede quedarse sin DivisionMember
como efecto de un proceso automático. Sus logros/estadísticas cuelgan de su
pertenencia a una división, así que perderla = perder historial.

Se comprueba al hacer commit (no en cada flush), porque un movimiento legítimo
entre ligas (cierre de fase) borra la membresía vieja y crea la nueva en
flushes distintos. Si al hacer commit algún usuario real al que se le borró
una membresía no tiene ninguna, el commit se aborta con RealUserRemovalError.

La única excepción es la baja voluntaria de la cuenta (o una acción explícita
de admin), que debe llamar antes a allow_real_user_removal(session, user_id).
"""
import logging

from sqlalchemy import event
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

_REMOVED_KEY = 'pg_removed_real_dm_users'
_ALLOWED_KEY = 'pg_allowed_real_user_removal'


class RealUserRemovalError(RuntimeError):
    pass


def allow_real_user_removal(session, user_id):
    """Autoriza explícitamente que user_id se quede sin división en esta transacción."""
    session.info.setdefault(_ALLOWED_KEY, set()).add(user_id)


def _clear(session):
    session.info.pop(_REMOVED_KEY, None)
    session.info.pop(_ALLOWED_KEY, None)


@event.listens_for(Session, 'before_flush')
def _track_real_dm_deletions(session, flush_context, instances):
    from app.models import DivisionMember
    for obj in session.deleted:
        if isinstance(obj, DivisionMember) and not obj.is_bot:
            session.info.setdefault(_REMOVED_KEY, set()).add(obj.user_id)


@event.listens_for(Session, 'before_commit')
def _check_real_users_keep_division(session):
    from app.models import DivisionMember
    pending = any(isinstance(o, DivisionMember) and not o.is_bot for o in session.deleted)
    if not pending and not session.info.get(_REMOVED_KEY):
        return
    session.flush()  # dispara before_flush para los borrados aún pendientes
    removed = set(session.info.get(_REMOVED_KEY, set()))
    allowed = session.info.get(_ALLOWED_KEY, set())

    from app.models import User
    with session.no_autoflush:
        still_member = {
            uid for (uid,) in session.query(DivisionMember.user_id)
            .filter(DivisionMember.user_id.in_(removed)).distinct()
        }
        # Usuarios cuya cuenta se ha borrado en esta transacción ya no cuentan
        existing = {
            uid for (uid,) in session.query(User.id).filter(User.id.in_(removed))
        }
    orphaned = (removed & existing) - still_member - allowed
    if orphaned:
        logger.error('Bloqueado: usuarios reales %s se quedarían sin división', sorted(orphaned))
        raise RealUserRemovalError(
            f'Usuarios reales {sorted(orphaned)} se quedarían sin división; operación cancelada'
        )


@event.listens_for(Session, 'after_commit')
def _after_commit(session):
    _clear(session)


@event.listens_for(Session, 'after_rollback')
def _after_rollback(session):
    _clear(session)
