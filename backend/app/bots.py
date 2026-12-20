import os
import random
import string
import logging

logger = logging.getLogger(__name__)

BOT_NAMES_V2 = [
    'Carlos_87.', 'Miguel_23.', 'Pablo_91.', 'Alejandro_14.', 'Sergio_06.',
    'David_99.', 'Antonio_77.', 'Javier_45.', 'Roberto_33.', 'Fernando_88.',
    'Ricardo_55.', 'Diego_19.', 'Manuel_62.', 'Alvaro_38.', 'Marcos_71.',
]

_OLD_BOT_NAMES = [
    'Xavi_Bot', 'Iniesta_Bot', 'Zidane_Bot', 'Ronaldo_Bot', 'Messi_Bot',
    'Cruyff_Bot', 'Pele_Bot', 'Maradona_Bot', 'Beckham_Bot', 'Rooney_Bot',
    'Henry_Bot', 'Lampard_Bot', 'Gerrard_Bot', 'Pirlo_Bot', 'Buffon_Bot',
]

MAX_UNITS = 20
MAX_PER_MATCH = 5


def _ensure_bots_exist():
    """Creates/renames all V2 bot users. Returns list of Users."""
    import os
    from app import db
    from app.models import User
    from werkzeug.security import generate_password_hash

    # Rename old bots to new names in case they already exist
    for old, new in zip(_OLD_BOT_NAMES, BOT_NAMES_V2):
        old_user = User.query.filter_by(username=old).first()
        if old_user:
            old_user.username = new
            old_user.email = f'{new.lower().rstrip(".")}@bots.pickgoal.es'
            db.session.flush()
            logger.info('Bot renombrado: %s → %s', old, new)

    bots = []
    for name in BOT_NAMES_V2:
        user = User.query.filter_by(username=name).first()
        if not user:
            user = User(
                username=name,
                email=f'{name.lower().rstrip(".")}@bots.pickgoal.es',
                password_hash=generate_password_hash(os.urandom(24).hex()),
                is_bot=True,
            )
            db.session.add(user)
            db.session.flush()
            logger.info('Bot V2 creado: %s (id=%d)', name, user.id)
        bots.append(user)
    return bots


def create_bots_for_league(league_id, n=15):
    """Create n V2 bots and add them to division_members for league_id."""
    from app import db
    from app.models import DivisionMember

    bots = _ensure_bots_exist()
    bots_to_add = bots[:n]

    existing_count = DivisionMember.query.filter_by(league_id=league_id).count()

    added = 0
    for bot in bots_to_add:
        already = DivisionMember.query.filter_by(
            league_id=league_id, user_id=bot.id
        ).first()
        if not already:
            dm = DivisionMember(
                league_id=league_id,
                user_id=bot.id,
                is_bot=True,
                division=1,
                position=existing_count + added + 1,
            )
            db.session.add(dm)
            added += 1

    db.session.commit()
    logger.info('Bots V2: %d añadidos a liga %d', added, league_id)
    return added


def _random_units(n_matches=10, total=20, max_per=5):
    """Distribute total units across n_matches (0-max_per each, sum=total)."""
    units = [0] * n_matches
    remaining = total
    indices = list(range(n_matches))
    random.shuffle(indices)

    for i, idx in enumerate(indices):
        slots_left = len(indices) - i - 1
        max_here = min(max_per, remaining)
        min_here = max(0, remaining - slots_left * max_per)
        u = random.randint(min_here, max_here)
        units[idx] = u
        remaining -= u
        if remaining == 0:
            break

    return units


def _pick_result_by_odds(jornada_match, rng):
    """Pick 1/X/2 weighted by inverse odds (lower odds → higher probability)."""
    o1 = jornada_match.odds_1 or 2.0
    ox = jornada_match.odds_x or 3.0
    o2 = jornada_match.odds_2 or 3.5

    w1 = 1 / o1
    wx = 1 / ox
    w2 = 1 / o2
    total = w1 + wx + w2

    roll = rng.random() * total
    if roll < w1:
        return '1'
    elif roll < w1 + wx:
        return 'X'
    return '2'


def generate_bot_predictions_v2(jornada_id, commit=True):
    """Generate V2 predictions for all bots for the given jornada.
    commit=False: solo flush (para incluirlo en una transacción mayor)."""
    from app import db
    from app.models import User, Jornada, JornadaMatch, PredictionV2, DivisionMember

    jornada = db.session.get(Jornada, jornada_id)
    if jornada is None or jornada.status == 'finished':
        logger.warning('generate_bot_predictions_v2: jornada %d terminada o inexistente, no se generan',
                       jornada_id)
        return

    jornada_matches = JornadaMatch.query.filter_by(jornada_id=jornada_id).all()
    if not jornada_matches:
        logger.warning('generate_bot_predictions_v2: no hay partidos en jornada %d', jornada_id)
        return

    jm_ids = [jm.id for jm in jornada_matches]

    # All V2 bots: prefer DivisionMember records, fall back to all bot users
    bot_ids_from_divisions = {
        dm.user_id for dm in DivisionMember.query.filter_by(is_bot=True).all()
    }
    bot_ids = bot_ids_from_divisions or {u.id for u in User.query.filter_by(is_bot=True).all()}

    if not bot_ids:
        return

    # Load ALL existing predictions for these bots in this jornada in one query.
    # Checking inside the per-bot/per-match loop would trigger SQLAlchemy's
    # autoflush before each query, which tries to INSERT pending rows and can
    # raise an IntegrityError if any (user_id, jornada_match_id) pair already
    # exists in the DB (e.g. from a previous partial run or division league).
    covered = {
        (p.user_id, p.jornada_match_id)
        for p in PredictionV2.query.filter(
            PredictionV2.user_id.in_(bot_ids),
            PredictionV2.jornada_match_id.in_(jm_ids),
        ).all()
    }

    saved = 0
    for bot_id in bot_ids:
        # Skip bots that already have a prediction for every match.
        if all((bot_id, jm.id) in covered for jm in jornada_matches):
            continue

        rng = random.Random(bot_id * 1000 + jornada_id)
        units = _random_units(len(jornada_matches), MAX_UNITS, MAX_PER_MATCH)

        for jm, u in zip(jornada_matches, units):
            if (bot_id, jm.id) in covered:
                continue

            result = _pick_result_by_odds(jm, rng)
            db.session.add(PredictionV2(
                user_id=bot_id,
                jornada_match_id=jm.id,
                predicted_result=result,
                units_wagered=u,
            ))
            covered.add((bot_id, jm.id))
            saved += 1

    if commit:
        db.session.commit()
    else:
        db.session.flush()
    logger.info('Bot V2 predictions: %d generadas para jornada %d', saved, jornada_id)


def transfer_division_slot(league_id, from_id, to_id):
    """
    Pasa el hueco de from_id a to_id dentro de una liga de división: todos sus
    Duelo de esa liga (player1/2 y winner_id) y todas sus entradas de
    DueloCalendar. No toca DivisionMember ni hace commit.

    Toda operación que cambie quién ocupa un hueco (alta que desplaza un bot,
    restauración de un usuario, baja de cuenta) debe pasar por aquí: si los
    duelos y el calendario se quedan con el ocupante anterior, el nuevo miembro
    no tiene duelos y pierde puntos e historial.
    Devuelve {'duelos': n, 'calendar': n} con las filas cambiadas.
    """
    from sqlalchemy import or_
    from app.models import Duelo, DueloCalendar

    if from_id == to_id:
        return {'duelos': 0, 'calendar': 0}

    n_duelos = 0
    for d in Duelo.query.filter(
        Duelo.division_league_id == league_id,
        or_(Duelo.player1_id == from_id, Duelo.player2_id == from_id),
    ).all():
        if d.player1_id == from_id:
            d.player1_id = to_id
        if d.player2_id == from_id:
            d.player2_id = to_id
        if d.winner_id == from_id:
            d.winner_id = to_id
        n_duelos += 1

    n_cal = 0
    for e in DueloCalendar.query.filter(
        DueloCalendar.league_id == league_id,
        or_(DueloCalendar.player1_id == from_id, DueloCalendar.player2_id == from_id),
    ).all():
        if e.player1_id == from_id:
            e.player1_id = to_id
        if e.player2_id == from_id:
            e.player2_id = to_id
        n_cal += 1

    logger.info(
        'transfer_division_slot liga %d: %d -> %d (%d duelos, %d entradas de calendario)',
        league_id, from_id, to_id, n_duelos, n_cal,
    )
    return {'duelos': n_duelos, 'calendar': n_cal}


def displace_bot(league_id, new_user_id=None, bot_user_id=None, commit=True):
    """
    Remove a bot from league_id when a real user joins: bot_user_id if given
    (assign_new_user_to_division elige el mejor puesto de bot de la división),
    otherwise the highest-ranked bot by cached season points.
    If new_user_id is provided, creates a DivisionMember for them inheriting
    the bot's division, position and season points, takes over the bot's
    Duelo records (so computed standings keep the inherited position and
    points) and replaces the bot in the DueloCalendar (transfer_division_slot).
    commit=False: solo flush (para incluirlo en una transacción mayor).
    Returns a dict with displacement info, or None if no bots found.
    """
    from app import db
    from app.models import User, DivisionMember

    if bot_user_id is not None:
        best_bot = DivisionMember.query.filter_by(
            league_id=league_id, user_id=bot_user_id, is_bot=True
        ).first()
    else:
        best_bot = (
            DivisionMember.query
            .filter_by(league_id=league_id, is_bot=True)
            .order_by(
                DivisionMember.season_div_points.desc(),
                DivisionMember.season_total_points.desc(),
            )
            .first()
        )

    if not best_bot:
        logger.info('displace_bot: no hay bot %s en liga %d',
                    bot_user_id if bot_user_id is not None else '(ninguno)', league_id)
        return None

    displaced_id = best_bot.user_id
    inherited_division = best_bot.division
    inherited_position = best_bot.position
    inherited_div_points = best_bot.season_div_points
    inherited_total_points = best_bot.season_total_points
    inherited_points_offset = best_bot.points_offset
    inherited_total_points_offset = best_bot.total_points_offset

    db.session.delete(best_bot)

    patched_entries = 0
    if new_user_id:
        new_user = db.session.get(User, new_user_id)
        already = DivisionMember.query.filter_by(
            league_id=league_id, user_id=new_user_id
        ).first()
        if not already:
            dm = DivisionMember(
                league_id=league_id,
                user_id=new_user_id,
                is_bot=False,
                division=inherited_division,
                position=inherited_position,
                season_div_points=inherited_div_points,
                season_total_points=inherited_total_points,
                points_offset=inherited_points_offset,
                total_points_offset=inherited_total_points_offset,
            )
            db.session.add(dm)

        if new_user:
            new_user.current_league_id = league_id
            new_user.current_division = inherited_division

        if already:
            # Ya tenía su propio hueco: heredar también el del bot le daría
            # dos duelos por jornada.
            logger.warning(
                'displace_bot: usuario %d ya era miembro de liga %d; no hereda el hueco del bot %d',
                new_user_id, league_id, displaced_id,
            )
        else:
            # Siempre, aunque current_league_id ya apuntara a esta liga (usuario
            # restaurado): duelos y calendario pasan del bot al nuevo miembro.
            patched_entries = transfer_division_slot(
                league_id, displaced_id, new_user_id
            )['calendar']

    if commit:
        db.session.commit()
    else:
        db.session.flush()
    logger.info(
        'Bot %d desplazado de liga %d; nuevo usuario: %s; calendario parcheado: %d entradas',
        displaced_id, league_id, new_user_id, patched_entries,
    )
    return {
        'displaced_bot_id': displaced_id,
        'league_id': league_id,
        'new_user_id': new_user_id,
        'calendar_entries_patched': patched_entries,
    }


# División en la que entran los usuarios nuevos (regla del 19/12/2026)
NEW_USER_DIVISION = 2


def best_bot_slot(division=NEW_USER_DIVISION):
    """
    Mejor puesto de bot de la división, en cualquiera de sus grupos:
      1. mejor posición en la clasificación de su grupo (la que se ve en la
         app: puntos de división y luego generales);
      2. empate: el grupo con menos usuarios reales;
      3. empate: el grupo de menor id de liga.
    Devuelve {'league_id', 'bot_user_id', 'pos', 'reals'} o None si la
    división no tiene bots.
    """
    from app import db
    from app.models import DivisionMember
    from app.divisions import get_division_standings

    league_ids = sorted(
        lid for (lid,) in db.session.query(DivisionMember.league_id)
        .filter(DivisionMember.division == division).distinct().all()
    )
    candidates = []
    for lid in league_ids:
        rows = get_division_standings(lid)
        reals = sum(1 for r in rows if not r['is_bot'])
        best = next((r for r in rows if r['is_bot']), None)
        if best:
            candidates.append((best['pos'], reals, lid, best['user_id']))
    if not candidates:
        return None
    pos, reals, lid, bot_id = min(candidates)
    return {'league_id': lid, 'bot_user_id': bot_id, 'pos': pos, 'reals': reals}


def assign_new_user_to_division(user_id):
    """
    Coloca a un usuario real recién registrado en el mejor puesto de bot de la
    División NEW_USER_DIVISION (grupo A, B...; ver best_bot_slot), heredando
    su hueco vía displace_bot. Primera no recibe usuarios nuevos: sus bots
    solo salen en el cierre de fase.
    Returns displace_bot's result, or None if the division has no bot left.
    """
    slot = best_bot_slot()
    if slot:
        result = displace_bot(league_id=slot['league_id'], new_user_id=user_id,
                              bot_user_id=slot['bot_user_id'])
        if result:
            logger.info('assign_new_user_to_division: usuario %d → liga %d, puesto %d (bot %d)',
                        user_id, slot['league_id'], slot['pos'], slot['bot_user_id'])
            return result

    logger.error(
        'assign_new_user_to_division: la División %d no tiene bots libres; usuario %d '
        'queda sin división (abrir un nuevo grupo y restaurarlo desde admin)',
        NEW_USER_DIVISION, user_id,
    )
    _alert_admins_no_bot_slot(user_id)
    return None


def waiting_users(since, exclude_usernames=()):
    """
    Usuarios reales sin DivisionMember registrados desde `since` (datetime UTC
    sin zona, como User.created_at), sin los nombres de exclude_usernames.
    Orden: el primero en registrarse, primero.
    """
    from app import db
    from app.models import User, DivisionMember

    return (
        User.query
        .filter(User.is_bot.is_(False), User.created_at >= since,
                ~User.id.in_(db.session.query(DivisionMember.user_id)),
                ~User.username.in_(list(exclude_usernames)))
        .order_by(User.created_at.asc(), User.id.asc())
        .all()
    )


def place_waiting_users(since, exclude_usernames=(), division=NEW_USER_DIVISION,
                        removable_bot_prediction_ids=()):
    """
    Coloca a los usuarios en espera (waiting_users) con la misma lógica que el
    registro: cada uno, en orden de alta, ocupa el mejor puesto de bot de la
    división (best_bot_slot) y hereda su hueco con displace_bot (duelos y
    calendario incluidos). NO hace commit: forma parte de la transacción de
    quien la llama.

    removable_bot_prediction_ids: pronósticos de bots creados en esta misma
    transacción (p.ej. los de create_division_group). Los del bot desplazado
    que estén ahí se borran, para no dejar pronósticos de un bot que ya no es
    miembro. Los demás pronósticos del bot no se tocan.

    Devuelve una lista con un registro por usuario, con lo necesario para
    deshacerlo: el estado anterior del bot y del usuario, y los ids de duelos,
    calendario y pronósticos afectados.
    """
    from app import db
    from sqlalchemy import or_
    from app.models import User, DivisionMember, Duelo, DueloCalendar, PredictionV2

    removable = set(removable_bot_prediction_ids)
    records = []
    for user in waiting_users(since, exclude_usernames):
        rec = {'user_id': user.id, 'username': user.username,
               'user_created_at': user.created_at.isoformat() if user.created_at else None,
               'user_before': {'current_division': user.current_division,
                               'current_league_id': user.current_league_id}}
        slot = best_bot_slot(division)
        if not slot:
            rec['placed'] = False
            records.append(rec)
            continue
        lid, bot_id = slot['league_id'], slot['bot_user_id']
        bot_dm = DivisionMember.query.filter_by(league_id=lid, user_id=bot_id, is_bot=True).one()
        bot_user = db.session.get(User, bot_id)
        rec['bot_before'] = {
            'division_member_id': bot_dm.id, 'league_id': lid, 'user_id': bot_id,
            'username': bot_user.username if bot_user else None,
            'division': bot_dm.division, 'position': bot_dm.position,
            'season_div_points': bot_dm.season_div_points,
            'season_total_points': bot_dm.season_total_points,
            'points_offset': bot_dm.points_offset,
            'total_points_offset': bot_dm.total_points_offset,
            'joined_at': bot_dm.joined_at.isoformat() if bot_dm.joined_at else None,
            'current_division': bot_user.current_division if bot_user else None,
            'current_league_id': bot_user.current_league_id if bot_user else None,
        }
        rec['duelo_ids'] = [d.id for d in Duelo.query.filter(
            Duelo.division_league_id == lid,
            or_(Duelo.player1_id == bot_id, Duelo.player2_id == bot_id)).all()]
        rec['calendar_ids'] = [e.id for e in DueloCalendar.query.filter(
            DueloCalendar.league_id == lid,
            or_(DueloCalendar.player1_id == bot_id, DueloCalendar.player2_id == bot_id)).all()]

        displace_bot(league_id=lid, new_user_id=user.id, bot_user_id=bot_id, commit=False)

        dropped = []
        if removable:
            for p in PredictionV2.query.filter(PredictionV2.user_id == bot_id,
                                               PredictionV2.id.in_(list(removable))).all():
                dropped.append({'id': p.id, 'jornada_match_id': p.jornada_match_id,
                                'predicted_result': p.predicted_result,
                                'units_wagered': p.units_wagered})
                db.session.delete(p)
        db.session.flush()
        new_dm = DivisionMember.query.filter_by(league_id=lid, user_id=user.id).one()
        rec.update({'placed': True, 'league_id': lid, 'pos': slot['pos'],
                    'reals_before': slot['reals'], 'division_member_id': new_dm.id,
                    'dropped_bot_predictions': dropped})
        logger.info('place_waiting_users: usuario %d → liga %d, puesto %d (bot %d)',
                    user.id, lid, slot['pos'], bot_id)
        records.append(rec)
    return records


def _alert_admins_no_bot_slot(user_id):
    """Push a los administradores: un usuario nuevo se ha quedado sin división."""
    try:
        from app import db
        from app.models import User
        from app.routes.notifications import send_push_notification
        user = db.session.get(User, user_id)
        name = user.username if user else f'#{user_id}'
        title = '⚠️ PickGoal — Falta un bot en División 2'
        body = (f'{name} se ha registrado y no hay ningún bot en División {NEW_USER_DIVISION} '
                'cuyo puesto ocupar: se ha quedado sin división. Abre un grupo nuevo y restáuralo desde admin.')
        sent = 0
        for admin in User.query.filter_by(is_admin=True).all():
            try:
                sent += send_push_notification(admin.id, title, body, url='/#/admin')
            except Exception:
                logger.exception('[push] aviso sin bot: fallo enviando a admin %d', admin.id)
        logger.info('[push] aviso sin bot (usuario %d): %d enviados', user_id, sent)
    except Exception:
        logger.exception('[push] aviso sin bot: error preparando el aviso (usuario %d)', user_id)


def replace_inactive_users(league_id, vuelta):
    """
    At the end of a vuelta, replace with a bot any real user in league_id who:
      1. Registered before jornada (vuelta*ROTATION_JORNADAS - 6) of that vuelta
         (i.e. they had at least 9 jornadas in the vuelta to predict)
      2. Made no PredictionV2 in any of the vuelta's 15 jornadas
    Must be called BEFORE process_rotation so the bot inherits the user's
    position and is correctly counted in ascensos/descensos.
    Returns list of dicts with info about each replaced user.
    """
    from app import db
    from app.models import User, DivisionMember, Jornada, JornadaMatch, PredictionV2
    from app.divisions import ROTATION_JORNADAS

    first_num = (vuelta - 1) * ROTATION_JORNADAS + 1
    last_num = vuelta * ROTATION_JORNADAS
    cutoff_num = last_num - 6  # 9th jornada of this vuelta

    vuelta_jornadas = (
        Jornada.query
        .filter(
            Jornada.number >= first_num,
            Jornada.number <= last_num,
            Jornada.status == 'finished',
        )
        .all()
    )
    if not vuelta_jornadas:
        logger.info('replace_inactive_users: sin jornadas terminadas en vuelta %d', vuelta)
        return []

    cutoff_jornada = next((j for j in vuelta_jornadas if j.number == cutoff_num), None)
    if not cutoff_jornada:
        logger.warning('replace_inactive_users: jornada de corte %d no encontrada', cutoff_num)
        return []

    vuelta_jornada_ids = [j.id for j in vuelta_jornadas]
    jm_ids = [
        jm.id
        for jid in vuelta_jornada_ids
        for jm in JornadaMatch.query.filter_by(jornada_id=jid).all()
    ]
    if not jm_ids:
        logger.info('replace_inactive_users: sin partidos en vuelta %d liga %d', vuelta, league_id)
        return []

    real_members = DivisionMember.query.filter_by(league_id=league_id, is_bot=False).all()
    replaced = []

    for dm in real_members:
        user = db.session.get(User, dm.user_id)
        if not user or user.is_bot:
            continue

        # Must have registered before the 9th jornada of the vuelta
        if user.created_at >= cutoff_jornada.date_start:
            continue

        # Must have no predictions at all in any of the vuelta's jornadas
        # Los pronósticos aleatorios (is_auto) no cuentan como actividad
        has_pred = PredictionV2.query.filter(
            PredictionV2.user_id == dm.user_id,
            PredictionV2.jornada_match_id.in_(jm_ids),
            PredictionV2.is_auto.is_(False),
        ).first() is not None
        if has_pred:
            continue

        # POLICY: never auto-replace a real user — log inactivity only
        logger.warning(
            'replace_inactive_users: usuario %d (%s) inactivo en vuelta %d liga %d '
            '— omitido (política: usuarios reales nunca se sustituyen automáticamente)',
            dm.user_id, user.username, vuelta, league_id,
        )

    logger.info(
        'replace_inactive_users: %d usuario(s) sustituido(s) en vuelta %d liga %d',
        len(replaced), vuelta, league_id,
    )
    return replaced


def replace_user_with_bot(user_id, *, account_deletion=False):
    """
    Replace a departing user with a new bot in all their division memberships.
    Transfers Duelo and PredictionV2 records to the bot so division standings
    remain visually unchanged. Returns list of new bot user_ids created.
    Call this BEFORE deleting the user account.

    POLICY: solo para la baja voluntaria de la cuenta (account_deletion=True).
    Ningún proceso automático puede sustituir a un usuario real.
    """
    from app import db
    from app.models import User, DivisionMember, PredictionV2
    from app.guards import allow_real_user_removal, RealUserRemovalError
    from werkzeug.security import generate_password_hash
    from sqlalchemy import or_

    if not account_deletion:
        raise RealUserRemovalError(
            f'replace_user_with_bot({user_id}) solo se permite al cerrar la cuenta'
        )

    user = db.session.get(User, user_id)
    if not user or user.is_bot:
        logger.warning('replace_user_with_bot: usuario %d no válido', user_id)
        return []

    allow_real_user_removal(db.session, user_id)

    memberships = DivisionMember.query.filter_by(user_id=user_id).all()
    created_bot_ids = []
    first_bot_id = None

    for dm in memberships:
        # Generate a unique bot name derived from the replaced user
        base = (user.username[:8]).rstrip('_').rstrip('.')
        while True:
            suffix = ''.join(random.choices(string.digits, k=2))
            bot_name = f'{base}_{suffix}.'
            if not User.query.filter_by(username=bot_name).first():
                break

        bot = User(
            username=bot_name,
            email=f'{bot_name.lower().rstrip(".")}@bots.pickgoal.es',
            password_hash=generate_password_hash(os.urandom(24).hex()),
            is_bot=True,
        )
        db.session.add(bot)
        db.session.flush()

        # Bot inherits the user's stored position and accumulated points
        new_dm = DivisionMember(
            league_id=dm.league_id,
            user_id=bot.id,
            is_bot=True,
            division=dm.division,
            position=dm.position,
            season_div_points=dm.season_div_points,
            season_total_points=dm.season_total_points,
            points_offset=dm.points_offset,
            total_points_offset=dm.total_points_offset,
        )
        db.session.add(new_dm)

        # Duelos y calendario pasan al bot para que la clasificación no cambie
        transfer_division_slot(dm.league_id, user_id, bot.id)

        db.session.delete(dm)
        created_bot_ids.append(bot.id)

        if first_bot_id is None:
            first_bot_id = bot.id

        logger.info(
            'Bot %d (%s) reemplaza a usuario %d en liga %d',
            bot.id, bot_name, user_id, dm.league_id,
        )

    # Transfer all PredictionV2 records to the first (usually only) bot
    if first_bot_id is not None:
        for pred in PredictionV2.query.filter_by(user_id=user_id).all():
            pred.user_id = first_bot_id

    db.session.commit()
    logger.info('replace_user_with_bot: usuario %d → %d bots creados', user_id, len(created_bot_ids))
    return created_bot_ids
