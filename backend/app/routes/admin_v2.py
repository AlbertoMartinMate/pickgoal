"""
Admin V2 — gestión manual de jornadas semanales.
Todos los endpoints requieren JWT y usuario admin.
"""

import logging
import random
import threading
import time
from datetime import datetime, timezone
from flask import Blueprint, request, jsonify
from flask_jwt_extended import jwt_required, get_jwt_identity
from app import db
from app.models import User, Match, Jornada, JornadaMatch, Season, Competition, PredictionV2, Duelo, DivisionMember, DueloCalendar

admin_v2_bp = Blueprint('admin_v2', __name__)
logger = logging.getLogger(__name__)

# ─── Background state for bots/generate ─────────────────────────────────────
_bots_lock = threading.Lock()
_bots_running = False


def _run_bots_generate(app):
    """Background worker: genera predicciones de bots para todas las jornadas."""
    global _bots_running
    from app.bots import generate_bot_predictions_v2

    logger.info('[bots/generate] job iniciado')
    try:
        with app.app_context():
            # Solo jornadas abiertas: en una terminada los bots no jugaron, y
            # crearles pronósticos a posteriori (como pasó entre el 17/11 y el
            # 01/12/2026) solo ensucia el historial.
            jornadas = Jornada.query.filter(
                Jornada.status.in_(['upcoming', 'active'])
            ).all()
            total_added = 0
            for jornada in jornadas:
                jm_ids = [jm.id for jm in JornadaMatch.query.filter_by(jornada_id=jornada.id).all()]
                if not jm_ids:
                    continue
                before = PredictionV2.query.filter(PredictionV2.jornada_match_id.in_(jm_ids)).count()
                try:
                    generate_bot_predictions_v2(jornada.id)
                except Exception:
                    logger.exception('[bots/generate] jornada %d: fallo en generate', jornada.id)
                    db.session.rollback()
                    continue
                added = PredictionV2.query.filter(PredictionV2.jornada_match_id.in_(jm_ids)).count() - before
                if added:
                    logger.info('[bots/generate] jornada %d: %d predicciones nuevas', jornada.number, added)
                    total_added += added
            logger.info('[bots/generate] job completado: %d predicciones nuevas en total', total_added)
    except Exception:
        logger.exception('[bots/generate] fallo inesperado en job')
    finally:
        with _bots_lock:
            _bots_running = False

COMP_META = {
    'PD':  {'name': 'LaLiga',                     'weight': 8,  'max_per_jornada': 4},
    'PL':  {'name': 'Premier League',             'weight': 8,  'max_per_jornada': 4},
    'CL':  {'name': 'Champions League',           'weight': 10, 'max_per_jornada': 4, 'max_display': 5},
    'SA':  {'name': 'Serie A',                    'weight': 7,  'max_per_jornada': 4},
    'BL1': {'name': 'Bundesliga',                 'weight': 7,  'max_per_jornada': 4},
    'FL1': {'name': 'Ligue 1',                    'weight': 6,  'max_per_jornada': 4},
    'PPL': {'name': 'Primeira Liga',              'weight': 6,  'max_per_jornada': 4},
    'DED': {'name': 'Eredivisie',                 'weight': 6,  'max_per_jornada': 4},
    'SD':  {'name': 'LaLiga 2',                   'weight': 5,  'max_per_jornada': 4},
    'CDR': {'name': 'Copa del Rey',                'weight': 6,  'max_per_jornada': 4},
    'UNL': {'name': 'UEFA Nations League',        'weight': 7,  'max_per_jornada': 4},
    'EC2024': {'name': 'Eliminatorias Europa',    'weight': 7,  'max_per_jornada': 4},
    'CLI': {'name': 'Amistosos internacionales',  'weight': 4,  'max_per_jornada': 4},
    'BSA': {'name': 'Brasileirao',                'weight': 6,  'max_per_jornada': 4},
    'MLS': {'name': 'MLS',                        'weight': 5,  'max_per_jornada': 4},
}


def _require_admin():
    uid = int(get_jwt_identity())
    user = db.session.get(User, uid)
    if not user or not user.is_admin:
        return None, jsonify({'error': 'Acceso denegado'}), 403
    return user, None, None


def _get_or_create_competition(code):
    comp = Competition.query.filter_by(code=code).first()
    if not comp:
        meta = COMP_META.get(code, {'name': code, 'weight': 5, 'max_per_jornada': 4})
        comp = Competition(code=code, name=meta['name'],
                           weight=meta['weight'], max_per_jornada=meta['max_per_jornada'])
        db.session.add(comp)
        db.session.flush()
    return comp


# ─── GET /api/v2/admin/partidos-disponibles?date_from=YYYY-MM-DD&date_to=YYYY-MM-DD ─

@admin_v2_bp.route('/partidos-disponibles', methods=['GET'])
@jwt_required()
def partidos_disponibles():
    user, err, code = _require_admin()
    if err:
        return err, code

    date_from_str = request.args.get('date_from', '').strip()
    date_to_str = request.args.get('date_to', '').strip()
    if not date_from_str or not date_to_str:
        return jsonify({'error': 'Parámetros date_from y date_to requeridos (YYYY-MM-DD)'}), 400

    try:
        date_from = datetime.strptime(date_from_str, '%Y-%m-%d').date()
        date_to = datetime.strptime(date_to_str, '%Y-%m-%d').date()
    except ValueError:
        return jsonify({'error': 'Formato de fecha inválido. Usa YYYY-MM-DD'}), 400

    competitions_param = request.args.get('competitions', '').strip()
    if competitions_param:
        comp_codes = [c.strip().upper() for c in competitions_param.split(',') if c.strip()]
        unknown = [c for c in comp_codes if c not in COMP_META]
        if unknown:
            return jsonify({'error': f'Competición(es) desconocida(s): {", ".join(unknown)}'}), 400
    else:
        comp_codes = list(COMP_META.keys())

    import os
    import requests as req

    base = 'https://api.football-data.org/v4'
    headers = {'X-Auth-Token': os.environ.get('FOOTBALL_API_KEY', '')}

    result = {}
    for code in comp_codes:
        try:
            resp = req.get(
                f'{base}/competitions/{code}/matches',
                params={'dateFrom': date_from.isoformat(), 'dateTo': date_to.isoformat()},
                headers=headers,
                timeout=15,
            )
            resp.raise_for_status()
            matches = resp.json().get('matches', [])
            serialized = [_serialize_api_match(m, code) for m in matches]
            max_display = COMP_META.get(code, {}).get('max_display')
            result[code] = serialized[:max_display] if max_display else serialized
        except Exception as e:
            result[code] = []
            import logging
            logging.getLogger(__name__).warning('Error fetching %s: %s', code, e)

    total = sum(len(v) for v in result.values())
    return jsonify({'date_from': date_from.isoformat(),
                    'date_to': date_to.isoformat(), 'matches': result, 'total': total})


def _serialize_api_match(m, comp_code):
    return {
        'api_id': m['id'],
        'competition_code': comp_code,
        'home_team': m['homeTeam'].get('name') or m['homeTeam'].get('shortName') or 'TBD',
        'away_team': m['awayTeam'].get('name') or m['awayTeam'].get('shortName') or 'TBD',
        'home_logo': m['homeTeam'].get('crest'),
        'away_logo': m['awayTeam'].get('crest'),
        'match_datetime': m.get('utcDate'),
        'status': m.get('status', 'SCHEDULED'),
    }


# ─── POST /api/v2/admin/jornada/<id>/publish ────────────────────────────────

@admin_v2_bp.route('/jornada/<int:jornada_id>/publish', methods=['POST'])
@jwt_required()
def publish_jornada(jornada_id):
    user, err, code = _require_admin()
    if err:
        return err, code

    jornada = db.session.get(Jornada, jornada_id)
    if not jornada:
        return jsonify({'error': 'Jornada no encontrada'}), 404
    if jornada.status != 'draft':
        return jsonify({'error': f'La jornada ya está en estado {jornada.status}'}), 400

    match_count = JornadaMatch.query.filter_by(jornada_id=jornada_id).count()
    if match_count != 10:
        return jsonify({'error': f'La jornada debe tener exactamente 10 partidos para publicar (tiene {match_count})'}), 400

    from app.utils import calculate_odds
    from app.routes.duelos import assign_duelos
    from app.models import DivisionMember, PushSubscription
    from app.routes.notifications import send_push_notification

    step = 'init'
    try:
        now = datetime.now(timezone.utc)

        step = 'calcular_cuotas'
        jm_list = JornadaMatch.query.filter_by(jornada_id=jornada.id).all()
        logger.info('[publish] jornada %d: calculando cuotas para %d partidos', jornada.id, len(jm_list))
        for jm in jm_list:
            if jm.odds_1 is None:
                try:
                    o1, ox, o2 = calculate_odds(jm.match)
                except Exception as odds_exc:
                    logger.warning('[publish] jornada %d: calculate_odds falló para match %d (%s), uso cuotas por defecto',
                                    jornada.id, jm.match_id, odds_exc)
                    o1, ox, o2 = 2.50, 3.20, 2.80
                jm.odds_1 = o1
                jm.odds_x = ox
                jm.odds_2 = o2
                jm.calculated_at = now
        logger.info('[publish] jornada %d: cuotas calculadas OK', jornada.id)

        step = 'actualizar_status'
        jornada.status = 'upcoming'
        db.session.commit()
        logger.info('[publish] jornada %d: status -> upcoming', jornada.id)

        step = 'asignar_duelos'
        active_league_ids = {dm.league_id for dm in DivisionMember.query.all()}
        logger.info('[publish] jornada %d: %d ligas activas', jornada.id, len(active_league_ids))
        duelos_errors = []
        for lid in active_league_ids:
            try:
                assign_duelos(jornada.id, lid)
                logger.info('[publish] jornada %d: duelos asignados OK liga %d', jornada.id, lid)
            except Exception as e:
                logger.exception('[publish] jornada %d: fallo asignando duelos liga %d', jornada.id, lid)
                duelos_errors.append(f'Liga {lid}: {e}')

        step = 'enviar_push'
        user_ids = {uid for (uid,) in db.session.query(PushSubscription.user_id).distinct().all()}
        title = '⚽ PickGoal — Nueva jornada disponible'
        body = f'La jornada {jornada.number} ya está abierta. ¡Haz tus predicciones!'
        logger.info('[publish] jornada %d: enviando push a %d usuarios', jornada.id, len(user_ids))
        push_sent = 0
        for uid in user_ids:
            try:
                push_sent += send_push_notification(uid, title, body)
            except Exception:
                logger.exception('[publish] jornada %d: fallo enviando push a usuario %d', jornada.id, uid)
        logger.info('[publish] jornada %d: push enviado a %d/%d usuarios', jornada.id, push_sent, len(user_ids))

    except Exception as e:
        logger.exception('[publish] jornada %d: fallo en paso "%s"', jornada.id, step)
        return jsonify({'error': str(e), 'step': step}), 500

    return jsonify({
        'message': f'Jornada {jornada.number} publicada',
        'odds_calculated': len(jm_list),
        'duelos_leagues': len(active_league_ids),
        'push_sent': push_sent,
        'duelos_errors': duelos_errors,
    }), 200


# ─── POST /api/v2/admin/jornada/<id>/close ──────────────────────────────────

@admin_v2_bp.route('/jornada/<int:jornada_id>/close', methods=['POST'])
@jwt_required()
def close_jornada(jornada_id):
    user, err, code = _require_admin()
    if err:
        return err, code

    jornada = db.session.get(Jornada, jornada_id)
    if not jornada:
        return jsonify({'error': 'Jornada no encontrada'}), 404
    if jornada.status not in ('upcoming', 'active'):
        return jsonify({
            'error': f'La jornada está en estado {jornada.status}, no se puede cerrar'
        }), 400
    if jornada.date_end.replace(tzinfo=timezone.utc) > datetime.now(timezone.utc):
        return jsonify({'error': 'La jornada aún no ha terminado'}), 400

    from app.scheduler import _close_single_jornada
    from app.divisions import DivisionConsistencyError
    try:
        _close_single_jornada(jornada)
    except DivisionConsistencyError as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 409
    except Exception as e:
        logger.exception('[close] jornada %d: fallo', jornada.id)
        db.session.rollback()
        return jsonify({'error': str(e)}), 500

    return jsonify({'message': f'Jornada {jornada.number} cerrada'}), 200


# ─── POST /api/v2/admin/bots/generate ───────────────────────────────────────
# Alternativa manual al scheduler (poco fiable en el plan gratuito de Render):
# genera las predicciones de bots que falten en las jornadas abiertas
# (upcoming/active). Las jornadas terminadas no se tocan.

@admin_v2_bp.route('/bots/generate', methods=['POST'])
@jwt_required()
def generate_bots_all():
    global _bots_running
    user, err, code = _require_admin()
    if err:
        return err, code

    with _bots_lock:
        if _bots_running:
            return jsonify({'status': 'running', 'message': 'Ya hay una generación en curso'}), 202
        _bots_running = True

    from flask import current_app
    app = current_app._get_current_object()
    t = threading.Thread(target=_run_bots_generate, args=(app,), name='bots-generate', daemon=True)
    t.start()

    return jsonify({'status': 'started', 'message': 'Generación de predicciones iniciada en background'}), 202


@admin_v2_bp.route('/bots/generate/status', methods=['GET'])
@jwt_required()
def generate_bots_status():
    user, err, code = _require_admin()
    if err:
        return err, code
    return jsonify({'running': _bots_running}), 200


# ─── GET /api/v2/admin/bots/overview ────────────────────────────────────────

@admin_v2_bp.route('/bots/overview', methods=['GET'])
@jwt_required()
def bots_overview():
    """
    Bots por liga de división con su posición actual en la clasificación,
    más huecos de bots que quedan (= plazas para nuevos usuarios) y bots
    libres (sin liga) disponibles para abrir nuevos grupos.
    """
    user, err, code = _require_admin()
    if err:
        return err, code

    from app.models import League
    from app.divisions import get_division_standings, LEAGUE_SIZE

    league_ids = [
        lid for (lid,) in (
            db.session.query(DivisionMember.league_id)
            .group_by(DivisionMember.league_id)
            .order_by(db.func.min(DivisionMember.division), DivisionMember.league_id)
            .all()
        )
    ]
    leagues = []
    for lid in league_ids:
        standings = get_division_standings(lid)
        league = db.session.get(League, lid)
        bots = [
            {
                'user_id': r['user_id'],
                'username': r['username'],
                'pos': r['pos'],
                'pts_division': r['pts_division'],
                'pts_general': r['pts_general'],
            }
            for r in standings if r['is_bot']
        ]
        leagues.append({
            'league_id': lid,
            'name': league.name if league else f'Liga {lid}',
            'division': standings[0]['division'] if standings else None,
            'members': len(standings),
            'real_users': len(standings) - len(bots),
            'bots_count': len(bots),
            'empty_slots': max(0, LEAGUE_SIZE - len(standings)),
            'bots': bots,
        })

    in_league = db.session.query(DivisionMember.user_id)
    free_bots = User.query.filter(User.is_bot.is_(True), ~User.id.in_(in_league)).count()

    return jsonify({
        'leagues': leagues,
        'free_bots': free_bots,
        # Altas que caben antes de tener que abrir otro grupo
        'slots_for_new_users': sum(l['bots_count'] for l in leagues),
    }), 200


# ─── GET /api/v2/admin/weekly-checklist ─────────────────────────────────────

@admin_v2_bp.route('/weekly-checklist', methods=['GET'])
@jwt_required()
def weekly_checklist():
    user, err, code = _require_admin()
    if err:
        return err, code

    now = datetime.now(timezone.utc)
    now_naive = now.replace(tzinfo=None)

    current = Jornada.query.filter(Jornada.status.in_(['upcoming', 'active'])) \
        .order_by(Jornada.date_start.asc()).first()

    checklist = {
        'jornada_publicada': {
            'ok': current is not None,
            'detalle': f'Jornada {current.number} publicada' if current else 'No hay jornada publicada actualmente',
        }
    }

    if current:
        jm_list = JornadaMatch.query.filter_by(jornada_id=current.id).all()
        jm_ids = [jm.id for jm in jm_list]
        # Count only bots that are active in a league (DivisionMember), which is
        # exactly the set that generate_bot_predictions_v2 targets.  Orphan bots
        # (displaced by real users, no DivisionMember row) are excluded from both.
        bot_ids = list({
            dm.user_id for dm in DivisionMember.query.filter_by(is_bot=True).all()
        })

        bots_con_prediccion = 0
        if jm_ids and bot_ids:
            bots_con_prediccion = db.session.query(PredictionV2.user_id).filter(
                PredictionV2.jornada_match_id.in_(jm_ids),
                PredictionV2.user_id.in_(bot_ids),
            ).distinct().count()

        checklist['predicciones_bots'] = {
            'ok': bool(bot_ids) and bots_con_prediccion >= len(bot_ids),
            'detalle': f'{bots_con_prediccion}/{len(bot_ids)} bots con predicciones en jornada {current.number}',
        }

        pendientes = [jm for jm in jm_list
                      if jm.match.match_datetime.replace(tzinfo=timezone.utc) < now
                      and jm.status == 'scheduled']
        checklist['resultados_sincronizados'] = {
            'ok': len(pendientes) == 0,
            'detalle': f'{len(pendientes)} partido(s) sin resultado' if pendientes else 'Todos los resultados al día',
        }
    else:
        checklist['predicciones_bots'] = {'ok': False, 'detalle': 'Sin jornada publicada'}
        checklist['resultados_sincronizados'] = {'ok': False, 'detalle': 'Sin jornada publicada'}

    # Todos los miembros de cada división tienen duelo en la jornada en curso
    if current:
        from app.divisions import duelo_problems
        problems = duelo_problems(current.id)
        sin_duelo = sorted({uid for missing, _ in problems.values() for uid in missing})
        checklist['duelos_consistentes'] = {
            'ok': not sin_duelo,
            'detalle': (f'Todos los miembros tienen duelo en jornada {current.number}' if not sin_duelo else
                        f'{len(sin_duelo)} miembro(s) sin duelo en jornada {current.number}: '
                        f'{", ".join(map(str, sin_duelo))}'),
        }
    else:
        checklist['duelos_consistentes'] = {'ok': False, 'detalle': 'Sin jornada publicada'}

    overdue = Jornada.query.filter(
        Jornada.status.in_(['upcoming', 'active']),
        Jornada.date_end < now_naive,
    ).all()
    checklist['jornada_anterior_cerrada'] = {
        'ok': len(overdue) == 0,
        'detalle': 'No hay jornadas pendientes de cerrar' if not overdue else
                   f'Jornada(s) {", ".join(str(j.number) for j in overdue)} pendiente(s) de cerrar',
    }

    return jsonify({'checklist': checklist})


# ─── GET /api/v2/admin/jornadas ──────────────────────────────────────────────

@admin_v2_bp.route('/jornadas', methods=['GET'])
@jwt_required()
def list_jornadas():
    user, err, code = _require_admin()
    if err:
        return err, code

    jornadas = Jornada.query.order_by(Jornada.number.desc()).all()
    out = []
    for j in jornadas:
        match_count = JornadaMatch.query.filter_by(jornada_id=j.id).count()
        out.append({**j.to_dict(), 'match_count': match_count})
    return jsonify({'jornadas': out})


# ─── POST /api/v2/admin/jornada ──────────────────────────────────────────────

@admin_v2_bp.route('/jornada', methods=['POST'])
@jwt_required()
def create_jornada():
    user, err, code = _require_admin()
    if err:
        return err, code

    data = request.get_json() or {}
    number = data.get('number')
    date_start_str = data.get('date_start')
    date_end_str = data.get('date_end')
    matches_payload = data.get('matches', [])  # list of {api_id, home_team, away_team, match_datetime, competition_code}

    if not all([number, date_start_str, date_end_str]):
        return jsonify({'error': 'number, date_start y date_end son obligatorios'}), 400
    if len(matches_payload) > 10:
        return jsonify({'error': 'Máximo 10 partidos por jornada'}), 400

    try:
        date_start = datetime.fromisoformat(date_start_str.replace('Z', '+00:00'))
        date_end = datetime.fromisoformat(date_end_str.replace('Z', '+00:00'))
    except ValueError:
        return jsonify({'error': 'Formato de fecha inválido'}), 400

    if Jornada.query.filter_by(number=number).first():
        return jsonify({'error': f'Ya existe una jornada con número {number}'}), 409

    season = Season.query.filter(Season.status.in_(['active', 'upcoming'])).order_by(Season.id.desc()).first()
    if not season:
        return jsonify({'error': 'No hay temporada activa o upcoming'}), 400

    jornada = Jornada(
        season_id=season.id,
        number=number,
        date_start=date_start.replace(tzinfo=None),
        date_end=date_end.replace(tzinfo=None),
        status='draft',
    )
    try:
        db.session.add(jornada)
        db.session.flush()
        _upsert_jornada_matches(jornada.id, matches_payload)
        db.session.commit()
    except Exception as e:
        logger.exception('[create_jornada] jornada %s: fallo creando partidos', number)
        db.session.rollback()
        return jsonify({'error': str(e)}), 500

    return jsonify({'jornada': {**jornada.to_dict(), 'match_count': len(matches_payload)}}), 201


# ─── PUT /api/v2/admin/jornada/<id> ─────────────────────────────────────────

@admin_v2_bp.route('/jornada/<int:jornada_id>', methods=['PUT'])
@jwt_required()
def update_jornada(jornada_id):
    user, err, code = _require_admin()
    if err:
        return err, code

    jornada = db.session.get(Jornada, jornada_id)
    if not jornada:
        return jsonify({'error': 'Jornada no encontrada'}), 404
    if jornada.status == 'finished':
        return jsonify({'error': 'No se puede editar una jornada finalizada'}), 400

    data = request.get_json() or {}
    if 'date_start' in data:
        jornada.date_start = datetime.fromisoformat(data['date_start'].replace('Z', '+00:00')).replace(tzinfo=None)
    if 'date_end' in data:
        jornada.date_end = datetime.fromisoformat(data['date_end'].replace('Z', '+00:00')).replace(tzinfo=None)
    if 'number' in data:
        jornada.number = data['number']

    matches_payload = data.get('matches')
    if matches_payload is not None:
        if len(matches_payload) > 10:
            return jsonify({'error': 'Máximo 10 partidos por jornada'}), 400
        jm_ids = [jm.id for jm in JornadaMatch.query.filter_by(jornada_id=jornada.id).all()]
        if jm_ids:
            PredictionV2.query.filter(PredictionV2.jornada_match_id.in_(jm_ids)).delete(synchronize_session=False)
        JornadaMatch.query.filter_by(jornada_id=jornada.id).delete(synchronize_session=False)
        _upsert_jornada_matches(jornada.id, matches_payload)

    db.session.commit()
    match_count = JornadaMatch.query.filter_by(jornada_id=jornada.id).count()
    return jsonify({'jornada': {**jornada.to_dict(), 'match_count': match_count}})


# ─── DELETE /api/v2/admin/jornada/<id> (cualquier estado salvo finished) ────

@admin_v2_bp.route('/jornada/<int:jornada_id>', methods=['DELETE'])
@jwt_required()
def delete_jornada(jornada_id):
    user, err, code = _require_admin()
    if err:
        return err, code

    jornada = db.session.get(Jornada, jornada_id)
    if not jornada:
        return jsonify({'error': 'Jornada no encontrada'}), 404
    if jornada.status == 'finished':
        return jsonify({'error': 'No se puede eliminar una jornada finalizada'}), 400

    jm_ids = [jm.id for jm in JornadaMatch.query.filter_by(jornada_id=jornada.id).all()]
    if jm_ids:
        PredictionV2.query.filter(PredictionV2.jornada_match_id.in_(jm_ids)).delete(synchronize_session=False)
    Duelo.query.filter_by(jornada_id=jornada.id).delete(synchronize_session=False)
    JornadaMatch.query.filter_by(jornada_id=jornada.id).delete(synchronize_session=False)
    db.session.delete(jornada)
    db.session.commit()
    return jsonify({'message': f'Jornada {jornada.number} eliminada'})


# ─── GET /api/v2/admin/jornada/<id>/matches ─────────────────────────────────

@admin_v2_bp.route('/jornada/<int:jornada_id>/matches', methods=['GET'])
@jwt_required()
def get_jornada_matches_admin(jornada_id):
    user, err, code = _require_admin()
    if err:
        return err, code

    jornada = db.session.get(Jornada, jornada_id)
    if not jornada:
        return jsonify({'error': 'Jornada no encontrada'}), 404

    jm_list = JornadaMatch.query.filter_by(jornada_id=jornada_id).all()
    matches_data = []
    for jm in jm_list:
        m = jm.match
        matches_data.append({
            'jornada_match_id': jm.id,
            'match_id': m.id,
            'home_team': m.home_team,
            'away_team': m.away_team,
            'home_logo': m.home_logo,
            'away_logo': m.away_logo,
            'match_datetime': m.match_datetime.replace(tzinfo=timezone.utc).isoformat(),
            'status': m.status,
            'jm_status': jm.status,
            'home_score_90': m.home_score_90,
            'away_score_90': m.away_score_90,
            'result_90': m.result_90,
            'result_type': m.result_type,
            'is_manual': m.is_manual,
            'odds_1': jm.odds_1,
            'odds_x': jm.odds_x,
            'odds_2': jm.odds_2,
        })
    return jsonify({'jornada': jornada.to_dict(), 'matches': matches_data})


# ─── POST /api/v2/admin/jornada-match/<id>/resultado ────────────────────────

@admin_v2_bp.route('/jornada-match/<int:jm_id>/resultado', methods=['POST'])
@jwt_required()
def set_jornada_match_resultado(jm_id):
    user, err, code = _require_admin()
    if err:
        return err, code

    jm = db.session.get(JornadaMatch, jm_id)
    if not jm:
        return jsonify({'error': 'Partido no encontrado'}), 404
    if jm.status == 'cancelled':
        return jsonify({'error': 'El partido está cancelado'}), 400

    data = request.get_json() or {}
    home = data.get('home_score')
    away = data.get('away_score')
    result_90_override = data.get('result_90')
    result_type = data.get('result_type')

    if home is None or away is None:
        return jsonify({'error': 'Se requieren home_score y away_score'}), 400
    try:
        home, away = int(home), int(away)
    except (TypeError, ValueError):
        return jsonify({'error': 'Los marcadores deben ser números enteros'}), 400
    if result_90_override is not None and result_90_override not in ('1', 'X', '2'):
        return jsonify({'error': 'result_90 debe ser 1, X o 2'}), 400
    VALID_RESULT_TYPES = ('90m', 'ET', 'PEN')
    if result_type is not None and result_type not in VALID_RESULT_TYPES:
        return jsonify({'error': f'result_type debe ser uno de: {", ".join(VALID_RESULT_TYPES)}'}), 400

    from app.utils import recalculate_v2_for_match, compute_match_result

    match = jm.match
    match.home_score_90 = home
    match.away_score_90 = away
    match.home_score_final = home
    match.away_score_final = away
    effective_result_type = result_type or '90m'
    if result_90_override is not None:
        match.result_90 = result_90_override
    else:
        match.result_90 = compute_match_result(match.phase, home, away, home, away)
    match.result_type = effective_result_type
    match.last_updated = datetime.utcnow()
    match.is_manual = True
    match.status = 'finished'
    jm.status = 'finished'

    try:
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        logger.exception(
            '[set_resultado] IntegrityError jm_id=%d match_id=%d home=%s away=%s result_type=%s result_90=%s',
            jm_id, match.id, home, away, effective_result_type, match.result_90,
        )
        return jsonify({'error': f'Error guardando resultado: {exc}'}), 500

    recalculate_v2_for_match(match)

    from app.scheduler import close_completed_jornadas, _recalculate_all_points
    jornada = jm.jornada
    if jornada.status == 'finished':
        # Correction on an already closed jornada: refresh duelos and division positions too
        _recalculate_all_points(jornada)
    else:
        close_completed_jornadas(match.id)

    return jsonify({'message': 'Resultado guardado y puntos recalculados'}), 200


# ─── POST /api/v2/admin/jornada-match/<id>/cancel ───────────────────────────

@admin_v2_bp.route('/jornada-match/<int:jm_id>/cancel', methods=['POST'])
@jwt_required()
def cancel_jornada_match(jm_id):
    user, err, code = _require_admin()
    if err:
        return err, code

    jm = db.session.get(JornadaMatch, jm_id)
    if not jm:
        return jsonify({'error': 'Partido no encontrado'}), 404
    if jm.status == 'cancelled':
        return jsonify({'error': 'El partido ya está cancelado'}), 400

    jm.status = 'cancelled'
    db.session.commit()

    from app.utils import calculate_jornada_points

    user_ids = {p.user_id for p in PredictionV2.query.filter_by(jornada_match_id=jm_id).all()}
    for uid in user_ids:
        calculate_jornada_points(uid, jm.jornada_id, commit=False)
    db.session.commit()

    # Cancelling the last pending match also completes the jornada
    from app.scheduler import close_completed_jornadas
    close_completed_jornadas(jm.match_id)

    return jsonify({'message': f'Partido cancelado. {len(user_ids)} usuario(s) afectado(s).'}), 200


# ─── POST /api/v2/admin/jornada/<id>/match/manual ───────────────────────────

@admin_v2_bp.route('/jornada/<int:jornada_id>/match/manual', methods=['POST'])
@jwt_required()
def add_manual_match(jornada_id):
    user, err, code = _require_admin()
    if err:
        return err, code

    jornada = db.session.get(Jornada, jornada_id)
    if not jornada:
        return jsonify({'error': 'Jornada no encontrada'}), 404
    if jornada.status == 'finished':
        return jsonify({'error': 'No se puede añadir partidos a una jornada finalizada'}), 400

    data = request.get_json() or {}
    home_team = (data.get('home_team') or '').strip()
    away_team = (data.get('away_team') or '').strip()
    dt_str = data.get('match_datetime', '')
    comp_code = data.get('competition_code', 'CLI')
    no_draw = bool(data.get('no_draw', False))

    odds_1 = data.get('odds_1')
    odds_x = data.get('odds_x')
    odds_2 = data.get('odds_2')

    if not home_team or not away_team:
        return jsonify({'error': 'home_team y away_team son obligatorios'}), 400

    try:
        dt = datetime.fromisoformat(dt_str.replace('Z', '+00:00')).replace(tzinfo=None)
    except (ValueError, AttributeError):
        return jsonify({'error': 'match_datetime inválido (usa ISO 8601)'}), 400

    for label, val in [('odds_1', odds_1), ('odds_2', odds_2)]:
        if val is not None:
            try:
                float(val)
            except (TypeError, ValueError):
                return jsonify({'error': f'{label} debe ser un número'}), 400
    if odds_x is not None and not no_draw:
        try:
            float(odds_x)
        except (TypeError, ValueError):
            return jsonify({'error': 'odds_x debe ser un número'}), 400

    phase = 'no_draw' if no_draw else 'group'

    try:
        # Lookup competition inside no_autoflush to prevent premature autoflush
        # triggering on a dirty session and causing PendingRollbackError (gkpj).
        with db.session.no_autoflush:
            comp = Competition.query.filter_by(code=comp_code).first()
            if not comp:
                meta = COMP_META.get(comp_code, {'name': comp_code, 'weight': 5, 'max_per_jornada': 4})
                comp = Competition(code=comp_code, name=meta['name'],
                                   weight=meta['weight'], max_per_jornada=meta['max_per_jornada'])
                db.session.add(comp)
                db.session.flush()  # only when new, to get comp.id

        # Temporary api_id within 32-bit signed range (millisecond timestamps overflow it).
        # Replaced by -match.id after the first flush, which is guaranteed unique.
        temp_api_id = -(int(time.time()) + random.randint(0, 100_000))
        match = Match(
            api_id=temp_api_id,
            phase=phase,
            home_team=home_team,
            away_team=away_team,
            match_datetime=dt,
            status='scheduled',
            result_type='12' if no_draw else '1X2',
            last_updated=datetime.utcnow(),
            competition_id=comp.id,
            is_manual=True,
        )
        db.session.add(match)
        db.session.flush()          # assigns match.id
        match.api_id = -match.id   # stable unique negative ID; included in commit below

        # Always a brand-new match, so JornadaMatch can never already exist
        jm = JornadaMatch(jornada_id=jornada_id, match_id=match.id)
        db.session.add(jm)

        if odds_1 is not None:
            jm.odds_1 = float(odds_1)
        if odds_2 is not None:
            jm.odds_2 = float(odds_2)
        if odds_x is not None and not no_draw:
            jm.odds_x = float(odds_x)

        db.session.commit()
        logger.info('[add_manual_match] partido %d añadido a jornada %d', match.id, jornada_id)
    except Exception as exc:
        db.session.rollback()
        logger.exception(
            '[add_manual_match] fallo DB: jornada=%d home=%s away=%s comp=%s',
            jornada_id, home_team, away_team, comp_code,
        )
        return jsonify({'error': f'Error guardando partido: {exc}'}), 500

    return jsonify({
        'message': 'Partido manual añadido',
        'match_id': match.id,
        'jornada_match_id': jm.id,
    }), 201


# ─── DELETE /api/v2/admin/jornada-match/<id> ────────────────────────────────

@admin_v2_bp.route('/jornada-match/<int:jm_id>', methods=['DELETE'])
@jwt_required()
def delete_manual_match(jm_id):
    user, err, code = _require_admin()
    if err:
        return err, code

    jm = db.session.get(JornadaMatch, jm_id)
    if not jm:
        return jsonify({'error': 'Partido no encontrado'}), 404

    match = db.session.get(Match, jm.match_id)
    if not match or not match.is_manual:
        return jsonify({'error': 'Solo se pueden eliminar partidos manuales'}), 400

    try:
        PredictionV2.query.filter_by(jornada_match_id=jm_id).delete(synchronize_session=False)
        db.session.delete(jm)
        db.session.flush()

        other_jm = JornadaMatch.query.filter_by(match_id=match.id).first()
        if not other_jm:
            db.session.delete(match)

        db.session.commit()
        logger.info('[delete_manual_match] jornada_match %d eliminado', jm_id)
    except Exception as exc:
        db.session.rollback()
        logger.exception('[delete_manual_match] fallo DB: jm_id=%d', jm_id)
        return jsonify({'error': f'Error eliminando partido: {exc}'}), 500

    return jsonify({'message': 'Partido manual eliminado'}), 200


# ─── Helper ──────────────────────────────────────────────────────────────────

def _upsert_jornada_matches(jornada_id, matches_payload):
    for mp in matches_payload:
        api_id = mp['api_id']
        comp_code = mp.get('competition_code', 'PD')
        comp = _get_or_create_competition(comp_code)

        match = Match.query.filter_by(api_id=api_id).first()
        if not match:
            dt_str = mp.get('match_datetime', '')
            try:
                dt = datetime.fromisoformat(dt_str.replace('Z', '+00:00')).replace(tzinfo=None)
            except (ValueError, AttributeError):
                dt = datetime.now(timezone.utc).replace(tzinfo=None)

            match = Match(
                api_id=api_id,
                phase='group',
                home_team=mp.get('home_team', 'TBD'),
                away_team=mp.get('away_team', 'TBD'),
                home_logo=mp.get('home_logo'),
                away_logo=mp.get('away_logo'),
                match_datetime=dt,
                status='scheduled',
                competition_id=comp.id,
                is_manual=False,
                result_type='1X2',
            )
            db.session.add(match)
            db.session.flush()
        else:
            if comp.id and match.competition_id != comp.id:
                match.competition_id = comp.id
            match.home_logo = match.home_logo or mp.get('home_logo')
            match.away_logo = match.away_logo or mp.get('away_logo')

        if not JornadaMatch.query.filter_by(jornada_id=jornada_id, match_id=match.id).first():
            db.session.add(JornadaMatch(
                jornada_id=jornada_id,
                match_id=match.id,
            ))


# ─── POST /api/v2/admin/close_fase ──────────────────────────────────────────

@admin_v2_bp.route('/close_fase', methods=['POST'])
@jwt_required()
def close_fase():
    """
    Manual fase-close (run once, e.g. 23N).

    1. Validates no jornada is in play ('active'). 'upcoming' is allowed: its
       duelos are regenerated with the new league composition after the close.
    2. Computes standings for Primera (Liga div=1) and Segunda (Liga div=2).
    3. Applies 50% carry-over (points_offset), promotes/relegates, adds bots.
    4. Clears all Duelos and DueloCalendar for both leagues, then reassigns
       duelos for any 'upcoming' jornada.
    5. Commits immediately and returns the summary (there is no confirm step).

    Idempotency: current_fase_context() refuses to close the same fase twice.
    """
    user, err, code = _require_admin()
    if err:
        return err, code

    # Guard: el cierre actual solo admite una liga por división (grupo B, etc.)
    from app.divisions import assert_single_league_per_division, MultipleGroupsError
    try:
        assert_single_league_per_division()
    except MultipleGroupsError as e:
        return jsonify({'error': str(e)}), 409

    # Guard: no jornada in play. 'upcoming' is allowed (duelos reassigned below).
    from app.models import Jornada
    active_jornadas = Jornada.query.filter(Jornada.status == 'active').all()
    if active_jornadas:
        numbers = [str(j.number) for j in active_jornadas]
        return jsonify({
            'error': f'Hay jornadas en juego: {", ".join(numbers)}. Espera a que terminen antes de ejecutar el cierre de fase.',
        }), 409

    from app.divisions import process_fase_close

    try:
        summary = process_fase_close()
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        logger.exception('[close_fase] fallo')
        return jsonify({'error': str(e)}), 500

    # Trofeos de fase (fase_results recién escrito). Un fallo no deshace el cierre.
    from app.achievements import check_all_achievements
    try:
        check_all_achievements()
    except Exception:
        db.session.rollback()
        logger.exception('[close_fase] fallo calculando logros')

    # The close deleted every Duelo/DueloCalendar of both leagues, including
    # those of already-published jornadas: reassign them with the new members.
    from app.routes.duelos import assign_duelos
    league_ids = [summary['primera']['league_id'], summary['segunda']['league_id']]
    reassigned = []
    for j in Jornada.query.filter_by(status='upcoming').order_by(Jornada.number).all():
        for lid in league_ids:
            try:
                assign_duelos(j.id, lid)
                reassigned.append({'jornada': j.number, 'league_id': lid})
            except Exception:
                db.session.rollback()
                logger.exception('[close_fase] fallo reasignando duelos jornada %s liga %s', j.number, lid)
    summary['duelos_reassigned'] = reassigned

    logger.info('[close_fase] completado. Resumen: %s', summary)
    return jsonify({'message': 'Cierre de fase ejecutado correctamente', 'summary': summary}), 200


# ─── POST /api/v2/admin/close_season ────────────────────────────────────────

@admin_v2_bp.route('/close_season', methods=['POST'])
@jwt_required()
def close_season_endpoint():
    """
    Cierre de temporada (tras cerrar su última fase): status 'finished' y
    cálculo de logros (trofeos y puntos de temporada). Body opcional:
    {"season_id": N}; por defecto, la última temporada no cerrada.
    """
    user, err, code = _require_admin()
    if err:
        return err, code

    from app.divisions import close_season
    data = request.get_json(silent=True) or {}
    season_id = data.get('season_id')
    if not season_id:
        season = Season.query.filter(Season.status != 'finished').order_by(Season.id.desc()).first()
        if not season:
            return jsonify({'error': 'No hay temporadas abiertas'}), 400
        season_id = season.id
    try:
        summary = close_season(season_id)
    except ValueError as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 409
    except Exception as e:
        db.session.rollback()
        logger.exception('[close_season] fallo')
        return jsonify({'error': str(e)}), 500
    return jsonify({'message': f'Temporada {summary["season"]} cerrada', 'summary': summary}), 200


# ─── POST /api/v2/admin/fix-orphan-duelos ────────────────────────────────────

@admin_v2_bp.route('/fix-orphan-duelos', methods=['POST'])
@jwt_required()
def fix_orphan_duelos():
    """
    Parche puntual: asigna entradas de DueloCalendar a usuarios reales que
    se registraron antes del fix de displace_bot y no tienen rival en la
    vuelta actual.
    """
    user, err, code = _require_admin()
    if err:
        return err, code

    from app.divisions import ROTATION_JORNADAS

    data = request.get_json() or {}
    league_id = data.get('league_id', 4)

    last_jornada = (
        Jornada.query
        .filter(Jornada.status.in_(['upcoming', 'active']))
        .order_by(Jornada.number.desc())
        .first()
    )
    if not last_jornada:
        return jsonify({'error': 'No hay jornada upcoming/active'}), 400

    vuelta = (last_jornada.number - 1) // ROTATION_JORNADAS + 1

    real_members = DivisionMember.query.filter_by(league_id=league_id, is_bot=False).all()
    real_ids = {m.user_id for m in real_members}

    cal_entries = DueloCalendar.query.filter_by(league_id=league_id, vuelta=vuelta).all()
    ids_in_calendar = set()
    for e in cal_entries:
        ids_in_calendar.add(e.player1_id)
        if e.player2_id is not None:
            ids_in_calendar.add(e.player2_id)

    orphan_users = list(real_ids - ids_in_calendar)

    all_members_ids = {m.user_id for m in DivisionMember.query.filter_by(league_id=league_id).all()}
    # IDs (bots ya borrados) que siguen en el calendario sin ser miembros
    missing_ids = sorted(ids_in_calendar - all_members_ids)

    fixed = []
    for uid, old_id in zip(orphan_users, missing_ids):
        entry_ids = []
        for e in cal_entries:
            if e.player1_id == old_id:
                e.player1_id = uid
                entry_ids.append(e.id)
            if e.player2_id == old_id:
                e.player2_id = uid
                entry_ids.append(e.id)
        fixed.append({'user_id': uid, 'replaced_id': old_id, 'entry_ids': entry_ids})

    # Sincroniza los duelos ya creados de la jornada actual con el calendario:
    # borra los que apuntan a bots ya eliminados y crea los que falten.
    duelos_removed = duelos_created = 0
    jornada_duelos = Duelo.query.filter_by(
        jornada_id=last_jornada.id, division_league_id=league_id
    ).all()
    if jornada_duelos:
        for d in jornada_duelos:
            if d.player1_id not in all_members_ids or d.player2_id not in all_members_ids:
                db.session.delete(d)
                duelos_removed += 1
        db.session.flush()

        with_duelo = set()
        for d in Duelo.query.filter_by(jornada_id=last_jornada.id, division_league_id=league_id).all():
            with_duelo.update((d.player1_id, d.player2_id))

        round_in_vuelta = (last_jornada.number - 1) % ROTATION_JORNADAS + 1
        for e in cal_entries:
            if e.round_number != round_in_vuelta:
                continue
            p2 = e.player2_id if e.player2_id is not None else e.player1_id
            if e.player1_id in with_duelo or p2 in with_duelo:
                continue
            db.session.add(Duelo(
                jornada_id=last_jornada.id,
                division_league_id=league_id,
                player1_id=e.player1_id,
                player2_id=p2,
            ))
            with_duelo.update((e.player1_id, p2))
            duelos_created += 1

    db.session.commit()

    return jsonify({
        'vuelta': vuelta,
        'jornada': last_jornada.number,
        'league_id': league_id,
        'fixed': fixed,
        'duelos_removed': duelos_removed,
        'duelos_created': duelos_created,
        'still_missing': list(set(orphan_users) - {f['user_id'] for f in fixed}),
    }), 200


@admin_v2_bp.route('/divisions/displaced-users', methods=['GET'])
@jwt_required()
def list_displaced_users():
    """
    Lista usuarios reales (is_bot=False) sin DivisionMember — fueron desplazados
    por algún proceso automático y necesitan ser restaurados.
    """
    user, err, code = _require_admin()
    if err:
        return err, code

    # Sin DivisionMember (aunque current_league_id siga apuntando a una liga)
    # o con current_league_id vacío.
    has_dm = db.session.query(DivisionMember.user_id).filter(DivisionMember.user_id == User.id).exists()
    homeless = (
        User.query
        .filter(User.is_bot.is_(False))
        .filter(db.or_(~has_dm, User.current_league_id.is_(None)))
        .order_by(User.id)
        .all()
    )
    result = []
    for u in homeless:
        dm_count = DivisionMember.query.filter_by(user_id=u.id).count()
        result.append({
            'user_id': u.id,
            'username': u.username,
            'email': u.email,
            'created_at': u.created_at.isoformat() if u.created_at else None,
            'has_division_member': dm_count > 0,
        })
    return jsonify({'displaced_users': result, 'total': len(result)}), 200


@admin_v2_bp.route('/divisions/restore-user', methods=['POST'])
@jwt_required()
def restore_displaced_user():
    """
    Restaura un usuario real desplazado a una liga de división.
    Body: { user_id, league_id, division }
    Elimina cualquier bot que ocupe su slot (si se indica bot_to_remove_id).
    """
    user, err, code = _require_admin()
    if err:
        return err, code

    data = request.get_json() or {}
    target_user_id = data.get('user_id')
    league_id = data.get('league_id')
    division = data.get('division')
    bot_to_remove_id = data.get('bot_to_remove_id')

    if not target_user_id or not league_id or not division:
        return jsonify({'error': 'Faltan campos: user_id, league_id, division'}), 400

    target_user = db.session.get(User, target_user_id)
    if not target_user or target_user.is_bot:
        return jsonify({'error': 'Usuario no válido o es bot'}), 400

    # Remove specified bot from the league, capture its points first
    removed_bot = None
    inherited_points = {}
    if bot_to_remove_id:
        bot_dm = DivisionMember.query.filter_by(league_id=league_id, user_id=bot_to_remove_id).first()
        bot_user = db.session.get(User, bot_to_remove_id)
        if bot_dm and bot_user and bot_user.is_bot:
            inherited_points = {
                'points_offset': bot_dm.points_offset,
                'total_points_offset': bot_dm.total_points_offset,
                'season_div_points': bot_dm.season_div_points,
                'season_total_points': bot_dm.season_total_points,
            }
            db.session.delete(bot_dm)
            removed_bot = {'user_id': bot_to_remove_id, 'username': bot_user.username}
        else:
            return jsonify({'error': f'Bot {bot_to_remove_id} no encontrado en liga {league_id}'}), 400

    # Restore user's DivisionMember (if not already there)
    existing_dm = DivisionMember.query.filter_by(league_id=league_id, user_id=target_user_id).first()
    if existing_dm:
        # DM exists but current_league_id may be wrong — just fix the User record
        target_user.current_league_id = existing_dm.league_id
        target_user.current_division = existing_dm.division
        db.session.commit()
        return jsonify({
            'restored': {'user_id': target_user_id, 'username': target_user.username},
            'action': 'fixed_league_id',
            'league_id': existing_dm.league_id,
            'division': existing_dm.division,
        }), 200

    db.session.flush()

    from app.divisions import LEAGUE_SIZE
    members_now = DivisionMember.query.filter_by(league_id=league_id).count()
    if members_now >= LEAGUE_SIZE:
        db.session.rollback()
        return jsonify({
            'error': f'La liga {league_id} ya tiene {members_now} jugadores (máximo {LEAGUE_SIZE}). '
                     'Indica un bot a quitar (bot_to_remove_id) o elige otra liga.'
        }), 409

    dm = DivisionMember(
        league_id=league_id,
        user_id=target_user_id,
        is_bot=False,
        division=division,
        points_offset=inherited_points.get('points_offset', 0),
        total_points_offset=inherited_points.get('total_points_offset', 0),
        season_div_points=inherited_points.get('season_div_points', 0),
        season_total_points=inherited_points.get('season_total_points', 0),
    )
    db.session.add(dm)

    target_user.current_league_id = league_id
    target_user.current_division = division

    # Hereda también los duelos y el calendario del bot: sin esto el usuario
    # restaurado no tiene duelos y pierde puntos de división e historial.
    transferred = None
    if removed_bot:
        from app.bots import transfer_division_slot
        transferred = transfer_division_slot(league_id, bot_to_remove_id, target_user_id)

    db.session.commit()
    logger.info(
        'restore_displaced_user: usuario %d (%s) restaurado a liga %d div %d',
        target_user_id, target_user.username, league_id, division,
    )
    return jsonify({
        'restored': {'user_id': target_user_id, 'username': target_user.username},
        'removed_bot': removed_bot,
        'inherited_points': inherited_points,
        'transferred': transferred,
        'league_id': league_id,
        'division': division,
    }), 200


@admin_v2_bp.route('/users/search', methods=['GET'])
@jwt_required()
def search_users():
    """Busca usuarios por username o email (parcial, case-insensitive). Solo admin."""
    user, err, code = _require_admin()
    if err:
        return err, code

    q = request.args.get('q', '').strip()
    if not q or len(q) < 2:
        return jsonify({'error': 'Parámetro q requerido (mínimo 2 caracteres)'}), 400

    matches = User.query.filter(
        (User.username.ilike(f'%{q}%')) | (User.email.ilike(f'%{q}%'))
    ).order_by(User.id).limit(30).all()

    return jsonify({'users': [
        {
            'user_id': u.id,
            'username': u.username,
            'email': u.email,
            'is_bot': u.is_bot,
            'current_league_id': u.current_league_id,
            'current_division': u.current_division,
            'has_dm': DivisionMember.query.filter_by(user_id=u.id).count() > 0,
        }
        for u in matches
    ]}), 200
