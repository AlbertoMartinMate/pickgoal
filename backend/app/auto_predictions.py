"""
Pronóstico aleatorio para usuarios reales que no han pronosticado un partido
cuando éste se bloquea (30 min antes del inicio).

- Resultado al azar entre las opciones del partido (1/X/2; 1/2 en eliminatorias).
- 2 unidades, o las que le queden de las 20 de la jornada (si no le queda
  ninguna, no se crea y se aplica la penalización normal de -1).
- Se marca is_auto=True: cuenta para puntos, duelos, clasificación y stats,
  pero NO como actividad en la detección de inactivos.
- Los bots no se tocan (tienen su propio generador).
"""
import logging
import random
from collections import defaultdict
from datetime import datetime, timezone, timedelta

logger = logging.getLogger(__name__)

AUTO_UNITS = 2
MAX_UNITS = 20
LOCK_MINUTES = 30  # igual que Match.is_locked()

# Solo partidos que empiezan a partir de este momento: evita repartir
# pronósticos retroactivos en partidos ya jugados al desplegar la función.
AUTO_PREDICTIONS_FROM = datetime(2026, 12, 4, 0, 0, tzinfo=timezone.utc)

# Clave del advisory lock de Postgres (evita duplicados si corren dos schedulers,
# p.ej. Render + un run.py local contra la misma DB; league_id es NULL, así que la
# unique constraint no protege).
_ADVISORY_LOCK_KEY = 7310001


def auto_units_for(units_used):
    """Unidades a apostar automáticamente dado lo ya usado en la jornada."""
    return max(0, min(AUTO_UNITS, MAX_UNITS - units_used))


def result_options(phase):
    from app.utils import KNOCKOUT_PHASES
    return ['1', '2'] if phase in KNOCKOUT_PHASES else ['1', 'X', '2']


def assign_auto_predictions(rng=None):
    """
    Crea los pronósticos automáticos pendientes. Idempotente: se puede llamar
    tantas veces como se quiera. Devuelve el número de pronósticos creados.
    """
    from sqlalchemy import text
    from app import db
    from app.models import Jornada, JornadaMatch, PredictionV2, DivisionMember, User
    from app.utils import calculate_v2_points

    rng = rng or random.Random()

    if db.engine.dialect.name == 'postgresql':
        db.session.execute(text('SELECT pg_advisory_xact_lock(:k)'), {'k': _ADVISORY_LOCK_KEY})

    real_users = {
        u.id: u for u in (
            User.query
            .join(DivisionMember, DivisionMember.user_id == User.id)
            .filter(User.is_bot.is_(False), DivisionMember.is_bot.is_(False))
            .distinct()
            .all()
        )
    }
    if not real_users:
        db.session.commit()
        return 0

    created = 0
    for jornada in Jornada.query.filter(Jornada.status.in_(['active', 'upcoming'])).all():
        jm_list = JornadaMatch.query.filter_by(jornada_id=jornada.id).all()
        locked = [
            jm for jm in jm_list
            if jm.status != 'cancelled'
            and jm.match.match_datetime.replace(tzinfo=timezone.utc) >= AUTO_PREDICTIONS_FROM
            and jm.match.is_locked()
        ]
        if not locked:
            continue

        cancelled_ids = {jm.id for jm in jm_list if jm.status == 'cancelled'}
        preds = PredictionV2.query.filter(
            PredictionV2.jornada_match_id.in_([jm.id for jm in jm_list]),
            PredictionV2.user_id.in_(list(real_users)),
        ).all()
        have = {(p.user_id, p.jornada_match_id) for p in preds}
        used = defaultdict(int)
        for p in preds:
            if p.jornada_match_id not in cancelled_ids:
                used[p.user_id] += p.units_wagered

        # Orden cronológico: si quedan pocas unidades, se gastan en el primer partido
        for jm in sorted(locked, key=lambda j: (j.match.match_datetime, j.id)):
            match = jm.match
            lock_time = match.match_datetime.replace(tzinfo=timezone.utc) - timedelta(minutes=LOCK_MINUTES)
            options = result_options(match.phase)
            for uid in sorted(real_users):
                if (uid, jm.id) in have:
                    continue
                created_at = real_users[uid].created_at
                # No repartir en partidos bloqueados antes de que el usuario existiera
                if created_at and created_at.replace(tzinfo=timezone.utc) > lock_time:
                    continue
                units = auto_units_for(used[uid])
                if units == 0:
                    continue
                pred = PredictionV2(
                    user_id=uid,
                    jornada_match_id=jm.id,
                    predicted_result=rng.choice(options),
                    units_wagered=units,
                    is_auto=True,
                )
                pred.jornada_match = jm
                if match.status == 'finished' and match.result_90 is not None:
                    pred.points_earned = calculate_v2_points(pred, match)
                db.session.add(pred)
                have.add((uid, jm.id))
                used[uid] += units
                created += 1

    db.session.commit()
    if created:
        logger.info('auto_predictions: %d pronósticos aleatorios creados', created)
    return created
