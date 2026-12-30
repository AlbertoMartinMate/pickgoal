"""Orden común de los partidos de una jornada (Pronósticos e Inicio)."""
from datetime import timezone

from sqlalchemy.orm import joinedload


def match_started(match, now):
    """Ha llegado su hora o su estado ya no es 'scheduled'. Un partido bloqueado
    (30 min antes) todavía no ha empezado."""
    return match.status != 'scheduled' or now >= match.match_datetime.replace(tzinfo=timezone.utc)


def match_order_key(match, now):
    """Primero los no empezados y al final los empezados o terminados; dentro de
    cada bloque por hora de inicio, competición (sin competición, al final) e id."""
    comp = match.competition
    return (match_started(match, now), match.match_datetime,
            comp is None, comp.name if comp else '', match.id)


def ordered_jornada_matches(jornada_id, now):
    """JornadaMatch de la jornada en ese orden, con partido y competición ya cargados."""
    from app.models import JornadaMatch, Match

    jms = (
        JornadaMatch.query
        .filter_by(jornada_id=jornada_id)
        .options(joinedload(JornadaMatch.match).joinedload(Match.competition))
        .all()
    )
    return sorted(jms, key=lambda jm: match_order_key(jm.match, now))
