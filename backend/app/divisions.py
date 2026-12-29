import logging
import math
from sqlalchemy import or_

from app.names import public_name
logger = logging.getLogger(__name__)

PROMOTION_SPOTS = 4
RELEGATION_SPOTS = 4
ROTATION_JORNADAS = 15   # ascensos/descensos cada N jornadas (1 vuelta)
TOTAL_JORNADAS = 45      # temporada completa (3 vueltas)
LEAGUE_SIZE = 16         # jugadores por liga

FASE_PRIMERA_RELEGATION = 4   # bottom N of Primera descend to Segunda
FASE_SEGUNDA_PROMOTION = 2    # top N of Segunda ascend to Primera
FASE_SEGUNDA_ELIMINATION = 2  # bottom N of Segunda removed (prefer bots)
FASE_PRIMERA_BOTS = 2         # bots added to Primera to fill freed spots


class DivisionConsistencyError(RuntimeError):
    """Un miembro de una división se quedaría sin duelo en una jornada."""


def _members_of(league_id):
    from app.models import DivisionMember
    return {dm.user_id for dm in DivisionMember.query.filter_by(league_id=league_id).all()}


def calendar_problems(league_id, vuelta, round_number):
    """
    Compara los miembros de la liga con una ronda del DueloCalendar.
    Devuelve (missing, ghosts): miembros sin entrada en la ronda y jugadores
    del calendario que ya no son miembros (huecos de bots quitados).
    """
    from app.models import DueloCalendar
    players = set()
    for e in DueloCalendar.query.filter_by(
        league_id=league_id, vuelta=vuelta, round_number=round_number
    ).all():
        players.add(e.player1_id)
        if e.player2_id is not None:
            players.add(e.player2_id)
    members = _members_of(league_id)
    return sorted(members - players), sorted(players - members)


def duelo_problems(jornada_id):
    """
    Para cada liga con duelos en la jornada devuelve {league_id: (missing, ghosts)}
    solo si hay algún problema: miembros sin duelo y jugadores de duelos que no
    son miembros.
    """
    from app.models import Duelo
    players_by_league = {}
    for d in Duelo.query.filter_by(jornada_id=jornada_id).all():
        players_by_league.setdefault(d.division_league_id, set()).update((d.player1_id, d.player2_id))
    problems = {}
    for lid, players in players_by_league.items():
        members = _members_of(lid)
        missing, ghosts = sorted(members - players), sorted(players - members)
        if missing or ghosts:
            problems[lid] = (missing, ghosts)
    return problems


def assert_duelos_consistent(jornada_id, jornada_number=None):
    """
    Antes de cerrar una jornada: si algún miembro de una división no tiene
    duelo, lanza DivisionConsistencyError (cerrarla le dejaría sin resultado ni
    puntos de división). Los jugadores de duelos que ya no son miembros solo se
    registran como aviso.
    """
    label = jornada_number if jornada_number is not None else f'id {jornada_id}'
    errors = []
    for lid, (missing, ghosts) in duelo_problems(jornada_id).items():
        if ghosts:
            logger.warning('Jornada %s liga %d: duelos con no miembros %s', label, lid, ghosts)
        if missing:
            errors.append(f'liga {lid}: miembros sin duelo {missing} (duelos con no miembros {ghosts})')
    if errors:
        msg = f'Jornada {label}: ' + '; '.join(errors)
        logger.error('[consistencia] %s', msg)
        raise DivisionConsistencyError(msg)


def get_division_standings(league_id):
    """
    Compute division standings for a league dynamically from Duelo records.
    Única fuente del orden de una liga de división (tabla, sombreado, Inicio,
    perfil, duelos, /all-divisions, posiciones guardadas, altas y cierre de
    fase): ordenada con rank_standings.
    """
    from app import db
    from app.models import DivisionMember, Duelo, User

    members = DivisionMember.query.filter_by(league_id=league_id).all()
    standings = []

    for dm in members:
        user = User.query.get(dm.user_id)
        if not user:
            continue

        all_duelos = Duelo.query.filter(
            Duelo.division_league_id == league_id,
            or_(Duelo.player1_id == dm.user_id, Duelo.player2_id == dm.user_id),
        ).all()

        g = e = p = pj = 0
        pts_div = 0
        pts_total = 0.0

        for d in all_duelos:
            is_resolved = (d.div_points_p1 or 0) + (d.div_points_p2 or 0) > 0
            if not is_resolved:
                continue

            is_bye = d.player1_id == d.player2_id

            if is_bye and d.player1_id == dm.user_id:
                pj += 1
                dp = d.div_points_p1 or 0
                if dp == 3: g += 1
                elif dp == 1: e += 1
                else: p += 1
                pts_div += dp
                pts_total += d.points_player1 or 0

            elif d.player1_id == dm.user_id:
                pj += 1
                dp = d.div_points_p1 or 0
                if dp == 3: g += 1
                elif dp == 1: e += 1
                else: p += 1
                pts_div += dp
                pts_total += d.points_player1 or 0

            elif d.player2_id == dm.user_id:
                pj += 1
                dp = d.div_points_p2 or 0
                if dp == 3: g += 1
                elif dp == 1: e += 1
                else: p += 1
                pts_div += dp
                pts_total += d.points_player2 or 0

        pts_div += dm.points_offset  # carry-over from previous fase
        pts_total += dm.total_points_offset or 0.0  # 50% de los puntos generales de la fase anterior

        standings.append({
            'user_id': dm.user_id,
            'username': public_name(user.username),
            'is_bot': dm.is_bot,
            'division': dm.division,
            'pj': pj,
            'g': g,
            'e': e,
            'p': p,
            'pts_division': pts_div,
            'pts_general': round(pts_total, 2),
            '_seniority': dm.id,
        })

    standings = rank_standings(standings, _head_to_head_points(league_id))
    n = len(standings)
    lower = {}
    for row in standings:
        row.pop('_seniority', None)
        d = row['division']
        if d not in lower:
            lower[d] = db.session.query(
                DivisionMember.query.filter(DivisionMember.division == (d or 0) + 1).exists()
            ).scalar()
        row['zone'] = division_zone(d, row['pos'], n, lower[d])

    return standings


def _head_to_head_points(league_id):
    """
    {(a, b): puntos de división que a sacó contra b} en los duelos resueltos de
    la fase actual de la liga (jornadas posteriores al último cierre de fase de
    su temporada). Se usan div_points, no winner_id: cuando un usuario sustituye
    a un bot, winner_id puede seguir apuntando al bot.
    """
    from app import db
    from app.models import Duelo, Jornada, FaseResult

    rows = (db.session.query(Duelo, Jornada.season_id, Jornada.number)
            .join(Jornada, Jornada.id == Duelo.jornada_id)
            .filter(Duelo.division_league_id == league_id).all())
    cutoff = {}
    h2h = {}
    for d, season_id, number in rows:
        if d.player1_id == d.player2_id:
            continue
        if (d.div_points_p1 or 0) + (d.div_points_p2 or 0) == 0:
            continue  # sin resolver
        if season_id not in cutoff:
            cutoff[season_id] = (db.session.query(db.func.max(FaseResult.last_jornada_number))
                                 .filter(FaseResult.season_id == season_id).scalar() or 0)
        if number <= cutoff[season_id]:
            continue  # fase anterior
        for a, b, pts in ((d.player1_id, d.player2_id, d.div_points_p1 or 0),
                          (d.player2_id, d.player1_id, d.div_points_p2 or 0)):
            h2h[(a, b)] = h2h.get((a, b), 0) + pts
    return h2h


def rank_standings(rows, h2h):
    """
    Ordena una clasificación de división y pone 'pos'. Regla (usuario, 20/12/2026):
      1. Puntos de división.
      2. Empate entre exactamente 2: gana quien sacó más puntos de división en
         sus duelos directos de la fase (h2h).
      3. Empate entre 3 o más, o entre 2 que no se han enfrentado en la fase o
         empataron: puntos generales (los de la clasificación general).
      4. Si aún empatan: antigüedad en la liga (DivisionMember.id, clave
         '_seniority' si existe).
    """
    def general_key(r):
        return (-r['pts_general'], r.get('_seniority', 0), r['user_id'])

    by_pts = {}
    for r in rows:
        by_pts.setdefault(r['pts_division'], []).append(r)
    ordered = []
    for pts in sorted(by_pts, reverse=True):
        tied = sorted(by_pts[pts], key=general_key)
        if len(tied) == 2:
            a, b = tied
            pa, pb = h2h.get((a['user_id'], b['user_id']), 0), h2h.get((b['user_id'], a['user_id']), 0)
            if pb > pa:
                tied = [b, a]
        ordered.extend(tied)
    for i, r in enumerate(ordered):
        r['pos'] = i + 1
    return ordered


def division_zone(division, pos, n, has_lower_division):
    """
    Zona (sombreado) de una posición según la regla de cierre de fase:
      - Ascenso: los FASE_SEGUNDA_PROMOTION primeros de cada grupo, en toda
        división por debajo de la 1 (la División 1 no tiene ascenso).
      - Descenso: los FASE_PRIMERA_RELEGATION últimos de cada grupo, solo si
        existe la división inferior (hoy: División 1 sí; División 2 no hasta
        que exista la División 3, y entonces aparece sola).
    """
    if has_lower_division and pos > n - FASE_PRIMERA_RELEGATION:
        return 'relegation'
    if division != 1 and pos <= FASE_SEGUNDA_PROMOTION:
        return 'promotion'
    return 'mid'


def process_rotation(season_id, close_season=False):
    """
    Promote top PROMOTION_SPOTS and relegate bottom RELEGATION_SPOTS in each
    division league of the season. Resets season counters for all members.
    If close_season=True, marks the season as finished (last rotation).
    """
    from app import db
    from app.models import Season, Duelo, DivisionMember

    season = Season.query.get(season_id)
    if not season:
        logger.warning('process_rotation: temporada %d no encontrada', season_id)
        return

    jornada_ids = [j.id for j in season.jornadas.all()]
    if not jornada_ids:
        logger.info('process_rotation: temporada %d sin jornadas', season_id)
        return

    league_ids = {
        d.division_league_id
        for jid in jornada_ids
        for d in Duelo.query.filter_by(jornada_id=jid).all()
    }

    for league_id in league_ids:
        standings = get_division_standings(league_id)
        if not standings:
            continue

        n = len(standings)
        promoted_ids = {row['user_id'] for row in standings[:min(PROMOTION_SPOTS, n)]}
        relegated_ids = {
            row['user_id']
            for row in standings[max(0, n - RELEGATION_SPOTS):]
        } - promoted_ids  # no overlap with promoted

        for dm in DivisionMember.query.filter_by(league_id=league_id).all():
            if dm.user_id in promoted_ids and dm.division > 1:
                dm.division -= 1
            elif dm.user_id in relegated_ids:
                dm.division += 1
            dm.season_div_points = 0
            dm.season_total_points = 0.0

        logger.info(
            'Liga %d: %d promovidos, %d relegados',
            league_id, len(promoted_ids), len(relegated_ids)
        )

    if close_season:
        season.status = 'finished'
        logger.info('Temporada %d cerrada', season_id)

    db.session.commit()
    logger.info('Rotación completada para temporada %d (close=%s)', season_id, close_season)

    if close_season:
        from app.achievements import check_all_achievements
        try:
            check_all_achievements()
        except Exception:
            db.session.rollback()
            logger.exception('[rotation] fallo calculando logros al cerrar la temporada %d', season_id)


def process_season_end(season_id):
    """Alias for final rotation that closes the season."""
    process_rotation(season_id, close_season=True)


def close_season(season_id):
    """
    Cierre de temporada: la marca como 'finished' y calcula los logros, que
    reparten los trofeos y los puntos de temporada (clasificación de la última
    fase cerrada).

    Exige que todas sus jornadas estén cerradas y que la última fase ya se haya
    cerrado (fase_results cubre la última jornada); si no, los trofeos saldrían
    de una clasificación antigua. Lanza ValueError si no se cumple.
    """
    from app import db
    from app.models import Season, Jornada, FaseResult
    from app.achievements import check_all_achievements

    season = db.session.get(Season, season_id)
    if not season:
        raise ValueError(f'Temporada {season_id} no encontrada')
    if season.status == 'finished':
        raise ValueError(f'La temporada {season.name} ya está cerrada')

    open_numbers = [j.number for j in Jornada.query.filter(
        Jornada.season_id == season_id, Jornada.status != 'finished').order_by(Jornada.number)]
    if open_numbers:
        raise ValueError(f'Quedan jornadas sin cerrar: {", ".join(map(str, open_numbers))}')

    last = (Jornada.query.filter_by(season_id=season_id, status='finished')
            .order_by(Jornada.number.desc()).first())
    if not last:
        raise ValueError('La temporada no tiene jornadas cerradas')
    covered = FaseResult.query.filter(FaseResult.season_id == season_id,
                                      FaseResult.last_jornada_number >= last.number).first()
    if not covered:
        raise ValueError(f'Cierra antes la última fase: la jornada {last.number} no está en ningún cierre de fase')

    season.status = 'finished'
    db.session.commit()
    logger.info('Temporada %s cerrada', season.name)

    new = check_all_achievements()
    return {'season_id': season_id, 'season': season.name, 'fase': covered.fase,
            'users_with_new_achievements': len(new),
            'new_achievements': sum(len(v) for v in new.values())}


# ---------------------------------------------------------------------------
# Fase-close logic (manual, executed once per fase from admin)
# ---------------------------------------------------------------------------

def _standings_with_tiebreaker(league_id):
    """
    Clasificación para el cierre de fase y el historial: exactamente el orden de
    get_division_standings (rank_standings), sin reordenar. Añade
    'total_points_all_time' a cada fila (dato informativo).
    """
    from app.models import User

    rows = get_division_standings(league_id)
    for row in rows:
        u = User.query.get(row['user_id'])
        row['total_points_all_time'] = u.total_points_all_time if u else 0
    return rows


def _find_bots_for_league(target_league_id, count, exclude_user_ids):
    """
    Return up to `count` bot User objects that are not a member of any league
    (no DivisionMember row) and not in exclude_user_ids (e.g. bots eliminated
    in this same fase close). Creates new bots inline if the pool is exhausted.
    """
    from app import db
    from app.models import User, DivisionMember
    from werkzeug.security import generate_password_hash
    import os, random, string

    in_any_league = {uid for (uid,) in db.session.query(DivisionMember.user_id).all()}
    excluded = in_any_league | set(exclude_user_ids or ())

    bots = User.query.filter_by(is_bot=True).filter(
        ~User.id.in_(excluded or {0})
    ).order_by(User.id).all()

    result = bots[:count]

    while len(result) < count:
        suffix = ''.join(random.choices(string.digits, k=4))
        name = f'Bot_{suffix}.'
        while User.query.filter_by(username=name).first():
            suffix = ''.join(random.choices(string.digits, k=4))
            name = f'Bot_{suffix}.'
        bot = User(
            username=name,
            email=f'{name.lower().rstrip(".")}@bots.pickgoal.es',
            password_hash=generate_password_hash(os.urandom(24).hex()),
            is_bot=True,
        )
        db.session.add(bot)
        db.session.flush()
        result.append(bot)

    return result


def _half_general(pts):
    """50% de los puntos generales, redondeado hacia abajo al céntimo."""
    return math.floor(round((pts or 0) * 100) / 2) / 100


class MultipleGroupsError(ValueError):
    """Una división tiene varias ligas y el cierre de fase aún no lo admite."""


def leagues_by_division():
    """{división: [league_id, ...]} (ids ordenados) según DivisionMember."""
    from app import db
    from app.models import DivisionMember
    out = {}
    for lid, division in (
        db.session.query(DivisionMember.league_id, db.func.min(DivisionMember.division))
        .group_by(DivisionMember.league_id).all()
    ):
        out.setdefault(division, []).append(lid)
    return {d: sorted(lids) for d, lids in sorted(out.items())}


def assert_single_league_per_division():
    """
    El cierre de fase actual (process_fase_close) solo sabe de una liga por
    división. Mientras no exista el cierre genérico para N grupos, se para con
    un error claro en lugar de fallar a mitad o ignorar un grupo.
    """
    multi = {d: lids for d, lids in leagues_by_division().items() if len(lids) > 1}
    if multi:
        detalle = '; '.join(f'División {d}: {len(lids)} grupos (ligas {", ".join(map(str, lids))})'
                            for d, lids in multi.items())
        raise MultipleGroupsError(
            'El cierre de fase todavía no admite varios grupos en una división '
            f'({detalle}). No se ha cambiado nada: hace falta el cierre de fase genérico.'
        )


def create_division_group(name, division, first_jornada_number, created_by,
                          size=LEAGUE_SIZE, description=None):
    """
    Crea un grupo nuevo (liga) en una división, lleno de bots, que empieza a
    jugar en la jornada first_jornada_number. NO hace commit: el llamante
    decide (simulación con rollback o una única transacción con commit).

    - Las jornadas anteriores son neutras: no se crean duelos ni pronósticos.
    - Exige que la jornada anterior esté cerrada y la primera en espera/activa.
    - Calendario completo de la vuelta (_generate_calendar), duelos de la
      primera jornada (assign_duelos) y pronósticos de bots solo para ella.

    Devuelve un registro con todos los ids creados o modificados (para
    poder deshacerlo a mano).
    """
    from app import db
    from app.models import (League, Jornada, DivisionMember, DueloCalendar, Duelo,
                            JornadaMatch, PredictionV2)
    from app.routes.duelos import assign_duelos, _generate_calendar
    from app.bots import generate_bot_predictions_v2

    if League.query.filter_by(name=name).first():
        raise ValueError(f'Ya existe una liga llamada {name!r}')
    first = Jornada.query.filter_by(number=first_jornada_number).one()
    prev = Jornada.query.filter_by(number=first_jornada_number - 1).first()
    if prev is not None and prev.status != 'finished':
        raise ValueError(f'La J{prev.number} no está cerrada (estado {prev.status})')
    if first.status not in ('upcoming', 'active'):
        raise ValueError(f'La J{first.number} está {first.status}; debe estar en espera o activa')

    league = League(name=name, description=description or name, created_by=created_by,
                    is_public=False, is_official=True)
    db.session.add(league)
    db.session.flush()

    bots = _find_bots_for_league(league.id, size, set())
    if len(bots) != size:
        raise ValueError(f'Solo hay {len(bots)} bots disponibles; hacen falta {size}')
    previous_bot_state = [
        {'user_id': b.id, 'current_division': b.current_division,
         'current_league_id': b.current_league_id} for b in bots
    ]
    members = []
    for bot in bots:
        dm = DivisionMember(league_id=league.id, user_id=bot.id, is_bot=True, division=division,
                            position=None, season_div_points=0, season_total_points=0.0,
                            points_offset=0, total_points_offset=0.0)
        db.session.add(dm)
        members.append(dm)
        bot.current_division = division
        bot.current_league_id = league.id
    db.session.flush()

    vuelta = (first.number - 1) // ROTATION_JORNADAS + 1
    _generate_calendar(league.id, vuelta)
    db.session.flush()
    assign_duelos(first.id, league.id, commit=False)
    assert_duelos_consistent(first.id, first.number)

    jm_ids = [jm.id for jm in JornadaMatch.query.filter_by(jornada_id=first.id)]
    bot_ids = [b.id for b in bots]
    before_pred_ids = {pid for (pid,) in db.session.query(PredictionV2.id)
                       .filter(PredictionV2.jornada_match_id.in_(jm_ids or [0]))}
    generate_bot_predictions_v2(first.id, commit=False)
    new_preds = [p for p in PredictionV2.query.filter(PredictionV2.jornada_match_id.in_(jm_ids or [0])).all()
                 if p.id not in before_pred_ids]

    return {
        'league_id': league.id,
        'league_name': name,
        'division': division,
        'first_jornada': {'id': first.id, 'number': first.number},
        'vuelta': vuelta,
        'bots': previous_bot_state,
        'division_member_ids': [m.id for m in members],
        'calendar_ids': [c.id for c in DueloCalendar.query.filter_by(league_id=league.id).all()],
        'duelo_ids': [d.id for d in Duelo.query.filter_by(division_league_id=league.id).all()],
        'prediction_ids': [p.id for p in new_preds],
        'prediction_ids_other_users': [p.id for p in new_preds if p.user_id not in bot_ids],
    }


def _snake_order(n_items, n_groups):
    """Índice de grupo de cada elemento repartido en serpentina: A, B, B, A, A, B..."""
    out = []
    for i in range(n_items):
        rnd, j = divmod(i, n_groups)
        out.append(j if rnd % 2 == 0 else n_groups - 1 - j)
    return out


def plan_fase_close_groups(primera_rows, segunda_groups, relegation=FASE_PRIMERA_RELEGATION,
                           promotion_per_group=FASE_SEGUNDA_PROMOTION, league_size=LEAGUE_SIZE):
    """
    Plan (sin tocar la BD) del cierre de fase con una Primera y N grupos de Segunda.

    Regla simétrica (decidida el 19/12/2026):
      - Bajan los `relegation` últimos de Primera, repartidos en serpentina
        entre los grupos (con 2 grupos: 13.º→A, 14.º→B, 15.º→B, 16.º→A).
      - De cada grupo suben los `promotion_per_group` usuarios REALES mejor
        clasificados (los bots nunca suben; si un grupo tiene menos reales,
        suben menos).
      - Primera se rellena con bots hasta `league_size`; en cada grupo con
        sobrante se eliminan sus bots peor clasificados (nunca reales).

    primera_rows: clasificación de Primera (dicts con user_id, pos, is_bot),
        ya ordenada con el desempate oficial.
    segunda_groups: [(league_id, rows)] en orden de grupo (A, B, ...).
    Devuelve un dict con los movimientos y el balance por liga. Lanza
    ValueError si un grupo necesitara eliminar más bots de los que tiene.
    """
    n_groups = len(segunda_groups)
    if n_groups == 0:
        raise ValueError('No hay grupos de Segunda')

    relegated_rows = primera_rows[max(0, len(primera_rows) - relegation):]
    snake = _snake_order(len(relegated_rows), n_groups)
    relegated = [
        {'user_id': r['user_id'], 'pos': r['pos'], 'is_bot': r['is_bot'],
         'to_league_id': segunda_groups[g][0]}
        for r, g in zip(relegated_rows, snake)
    ]

    promoted, eliminated, groups = {}, {}, []
    for idx, (lid, rows) in enumerate(segunda_groups):
        reals = [r for r in rows if not r['is_bot']]
        up = reals[:promotion_per_group]
        promoted[lid] = [{'user_id': r['user_id'], 'pos': r['pos']} for r in up]
        incoming = sum(1 for r in relegated if r['to_league_id'] == lid)
        size_after = len(rows) - len(up) + incoming
        surplus = max(0, size_after - league_size)
        up_ids = {r['user_id'] for r in up}
        bots_worst_first = [r for r in reversed(rows) if r['is_bot'] and r['user_id'] not in up_ids]
        if surplus > len(bots_worst_first):
            raise ValueError(
                f'Liga {lid}: sobran {surplus} y solo tiene {len(bots_worst_first)} bots que eliminar'
            )
        eliminated[lid] = [{'user_id': r['user_id'], 'pos': r['pos']} for r in bots_worst_first[:surplus]]
        groups.append({
            'league_id': lid, 'group': chr(ord('A') + idx), 'before': len(rows),
            'promoted': len(up), 'incoming': incoming, 'eliminated_bots': surplus,
            'bots_added': max(0, league_size - size_after),
            'after': max(size_after - surplus, league_size),
        })

    total_up = sum(len(v) for v in promoted.values())
    primera_after_moves = len(primera_rows) - len(relegated) + total_up
    primera_bots = max(0, league_size - primera_after_moves)
    return {
        'relegated': relegated,
        'promoted': promoted,
        'eliminated_bots': eliminated,
        'primera': {'before': len(primera_rows), 'relegated': len(relegated),
                    'promoted_in': total_up, 'bots_added': primera_bots,
                    'after': primera_after_moves + primera_bots},
        'groups': groups,
    }


def process_fase_close():
    """
    End-of-fase handler (manual, run once from admin on 23N or similar):

    1. Find Primera (division=1) and Segunda (division=2) leagues.
    2. Compute standings (get_division_standings / rank_standings).
    3. Primera: top 2 symbolic ascent (stay), positions 3-12 stay, bottom 4 relegate.
    4. Segunda: top 2 promote to Primera, positions 3-14 stay, bottom 2 eliminated
       (prefer bots/inactives first).
    5. Reset division points to 0 (points_offset=0) and carry over 50% of the
       general points (floored to the cent) via total_points_offset.
    6. Add 2 bots to Primera to fill freed spots.
    7. Delete all Duelos and DueloCalendar for both leagues (fresh start).
    8. Update User.current_division and current_league_id for moved players.

    Returns a summary dict for the admin response.
    Does NOT commit — caller is responsible.
    """
    from app import db
    from app.models import DivisionMember, User, Duelo, DueloCalendar

    assert_single_league_per_division()

    # --- 1. Locate leagues ---
    primera_lid = (
        db.session.query(DivisionMember.league_id)
        .filter(DivisionMember.division == 1)
        .group_by(DivisionMember.league_id)
        .scalar()
    )
    segunda_lid = (
        db.session.query(DivisionMember.league_id)
        .filter(DivisionMember.division == 2)
        .group_by(DivisionMember.league_id)
        .scalar()
    )
    if not primera_lid or not segunda_lid:
        raise ValueError('No se encontraron ligas de Primera (division=1) o Segunda (division=2)')

    # Fase actual (lanza ValueError si esta fase ya se cerró → evita doble halving)
    from app.history import current_fase_context, record_fase_results
    season_id, fase, last_jornada_number = current_fase_context()

    # --- 2. Standings ---
    primera_rows = _standings_with_tiebreaker(primera_lid)
    segunda_rows = _standings_with_tiebreaker(segunda_lid)

    # Snapshot de la clasificación final antes de mover a nadie ni borrar duelos
    record_fase_results(season_id, fase, last_jornada_number, [
        (primera_lid, 1, primera_rows),
        (segunda_lid, 2, segunda_rows),
    ])

    n1 = len(primera_rows)
    n2 = len(segunda_rows)

    # Carry-over: los puntos GENERALES pasan al 50%; los de división se resetean
    primera_pts = {r['user_id']: r['pts_general'] for r in primera_rows}
    segunda_pts = {r['user_id']: r['pts_general'] for r in segunda_rows}

    # --- 3. Determine Primera movements ---
    sym_ids = {r['user_id'] for r in primera_rows[:min(FASE_PRIMERA_RELEGATION - 2, n1)]}
    # Symbolic: top 2 (positions 1-2)
    sym_ids = {r['user_id'] for r in primera_rows[:2]}
    # Relegated: bottom 4 (positions 13-16 in a 16-player league)
    relegate_start = max(0, n1 - FASE_PRIMERA_RELEGATION)
    relegated_ids = {r['user_id'] for r in primera_rows[relegate_start:]}
    primera_stay_ids = {r['user_id'] for r in primera_rows} - relegated_ids

    # --- 4. Determine Segunda movements ---
    # Top 2 promote
    promoted_ids = {r['user_id'] for r in segunda_rows[:FASE_SEGUNDA_PROMOTION]}

    # Bottom 2 eliminated — prefer bots first, then worst rank (highest pos number)
    dm_segunda = {dm.user_id: dm for dm in DivisionMember.query.filter_by(league_id=segunda_lid).all()}
    elimination_sorted = sorted(
        segunda_rows,
        key=lambda x: (
            not dm_segunda[x['user_id']].is_bot,  # bots first (0=bot, 1=real)
            -x['pos'],  # higher pos = worse rank = eliminated first
        ),
    )
    # POLICY: only eliminate bots — real users are never removed automatically
    to_eliminate_ids = {
        r['user_id'] for r in elimination_sorted[:FASE_SEGUNDA_ELIMINATION]
        if dm_segunda[r['user_id']].is_bot
    }
    segunda_stay_ids = {r['user_id'] for r in segunda_rows} - promoted_ids - to_eliminate_ids

    # --- 5. Apply changes ---

    def _apply_offset(league_id, uid, pts_map):
        dm = DivisionMember.query.filter_by(league_id=league_id, user_id=uid).first()
        if dm:
            half = _half_general(pts_map.get(uid, 0))
            dm.points_offset = 0
            dm.total_points_offset = half
            dm.season_div_points = 0
            dm.season_total_points = half

    def _move_member(src_lid, dst_lid, uid, pts_map, division_num):
        dm_old = DivisionMember.query.filter_by(league_id=src_lid, user_id=uid).first()
        old_pts = pts_map.get(uid, 0)
        is_bot_flag = dm_old.is_bot if dm_old else False
        if dm_old:
            db.session.delete(dm_old)
            db.session.flush()
        dm_new = DivisionMember(
            league_id=dst_lid,
            user_id=uid,
            is_bot=is_bot_flag,
            division=division_num,
            points_offset=0,
            total_points_offset=_half_general(old_pts),
            season_div_points=0,
            season_total_points=_half_general(old_pts),
        )
        db.session.add(dm_new)
        u = db.session.get(User, uid)
        if u:
            u.current_division = division_num
            u.current_league_id = dst_lid

    # Primera players who stay (including symbolic promotions)
    for uid in primera_stay_ids:
        _apply_offset(primera_lid, uid, primera_pts)

    # Relegated: Primera → Segunda
    for uid in relegated_ids:
        _move_member(primera_lid, segunda_lid, uid, primera_pts, division_num=2)

    # Promoted: Segunda → Primera
    for uid in promoted_ids:
        _move_member(segunda_lid, primera_lid, uid, segunda_pts, division_num=1)

    # Eliminated from Segunda
    for uid in to_eliminate_ids:
        dm = DivisionMember.query.filter_by(league_id=segunda_lid, user_id=uid).first()
        if dm:
            db.session.delete(dm)
        u = db.session.get(User, uid)
        if u and not u.is_bot:
            u.current_league_id = None

    # Segunda players who stay
    for uid in segunda_stay_ids:
        _apply_offset(segunda_lid, uid, segunda_pts)

    db.session.flush()

    # --- 6. Add bots to Primera ---
    # Solo bots fuera de cualquier liga; nunca los recién eliminados de Segunda
    new_bots = _find_bots_for_league(primera_lid, FASE_PRIMERA_BOTS, to_eliminate_ids)
    bots_added = []
    for bot in new_bots:
        dm = DivisionMember(
            league_id=primera_lid,
            user_id=bot.id,
            is_bot=True,
            division=1,
            points_offset=0,
            season_div_points=0,
            season_total_points=0.0,
        )
        db.session.add(dm)
        bots_added.append({'user_id': bot.id, 'username': bot.username})

    # --- 7. Clear Duelos and DueloCalendar ---
    Duelo.query.filter(
        Duelo.division_league_id.in_([primera_lid, segunda_lid])
    ).delete(synchronize_session=False)
    DueloCalendar.query.filter(
        DueloCalendar.league_id.in_([primera_lid, segunda_lid])
    ).delete(synchronize_session=False)

    logger.info(
        'process_fase_close: liga %d (Primera) y %d (Segunda) procesadas. '
        'Relegados=%d, Promovidos=%d, Eliminados=%d, Bots añadidos=%d',
        primera_lid, segunda_lid,
        len(relegated_ids), len(promoted_ids), len(to_eliminate_ids), len(bots_added),
    )

    # --- Build summary (snapshot before commit) ---
    _id_to_row1 = {r['user_id']: r for r in primera_rows}
    _id_to_row2 = {r['user_id']: r for r in segunda_rows}

    return {
        'primera': {
            'league_id': primera_lid,
            'symbolic_promotions': [_id_to_row1[uid] for uid in sym_ids if uid in _id_to_row1],
            'stayed': [_id_to_row1[uid] for uid in primera_stay_ids - sym_ids if uid in _id_to_row1],
            'relegated': [_id_to_row1[uid] for uid in relegated_ids if uid in _id_to_row1],
            'incoming_from_segunda': [_id_to_row2[uid] for uid in promoted_ids if uid in _id_to_row2],
            'bots_added': bots_added,
        },
        'segunda': {
            'league_id': segunda_lid,
            'promoted_to_primera': [_id_to_row2[uid] for uid in promoted_ids if uid in _id_to_row2],
            'stayed': [_id_to_row2[uid] for uid in segunda_stay_ids if uid in _id_to_row2],
            'eliminated': [_id_to_row2[uid] for uid in to_eliminate_ids if uid in _id_to_row2],
            'incoming_from_primera': [_id_to_row1[uid] for uid in relegated_ids if uid in _id_to_row1],
        },
        'total_members_halved': len(primera_stay_ids) + len(relegated_ids) + len(segunda_stay_ids) + len(promoted_ids),
    }
