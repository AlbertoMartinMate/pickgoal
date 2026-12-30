from datetime import datetime, timedelta, timezone
from flask import Blueprint, request, jsonify
from flask_jwt_extended import jwt_required, get_jwt_identity
from app import db
from app.models import Jornada, JornadaMatch, PredictionV2, Duelo, User

jornadas_bp = Blueprint('jornadas_v2', __name__)

MAX_UNITS = 20
MAX_UNITS_PER_MATCH = 5


def _get_active_jornada():
    """Earliest jornada open for predictions. 'upcoming' and 'active' are
    equivalent for the user — the real per-match lock is `match.is_locked()`."""
    return (
        Jornada.query
        .filter(Jornada.status.in_(['active', 'upcoming']))
        .order_by(Jornada.date_start.asc())
        .first()
    )


def _first_match_datetime(jornada):
    from app.models import Match
    from sqlalchemy import asc
    jm = (
        JornadaMatch.query
        .filter_by(jornada_id=jornada.id)
        .join(JornadaMatch.match)
        .order_by(asc(Match.match_datetime))
        .first()
    )
    return jm.match.match_datetime.replace(tzinfo=timezone.utc) if jm else None


def _match_order_key(jm, now):
    """Orden en Pronósticos: primero los no empezados y al final los empezados o
    terminados; dentro de cada bloque por hora de inicio, competición (los que no
    tienen, al final) e id. Un partido bloqueado que aún no ha empezado no baja."""
    match = jm.match
    kickoff = match.match_datetime.replace(tzinfo=timezone.utc)
    started = match.status != 'scheduled' or now >= kickoff
    comp = match.competition
    return (started, kickoff, comp is None, comp.name if comp else '', match.id)


def _build_jornada_payload(jornada, user_id):
    """Builds the full payload for a single jornada (matches + odds + predictions)."""
    from app.models import Match
    from sqlalchemy.orm import joinedload
    jornada_matches = (
        JornadaMatch.query
        .filter_by(jornada_id=jornada.id)
        .options(joinedload(JornadaMatch.match).joinedload(Match.competition))
        .all()
    )
    now = datetime.now(timezone.utc)
    jornada_matches.sort(key=lambda jm: _match_order_key(jm, now))
    user_preds = {
        p.jornada_match_id: p
        for p in PredictionV2.query.filter_by(user_id=user_id).filter(
            PredictionV2.jornada_match_id.in_([jm.id for jm in jornada_matches])
        ).all()
    }
    units_used = sum(p.units_wagered for p in user_preds.values())

    matches_data = []
    for jm in jornada_matches:
        match = jm.match
        dt_utc = match.match_datetime.replace(tzinfo=timezone.utc)
        pred = user_preds.get(jm.id)
        matches_data.append({
            'jornada_match_id': jm.id,
            'match_id': match.id,
            'home_team': match.home_team,
            'away_team': match.away_team,
            'home_logo': match.home_logo,
            'away_logo': match.away_logo,
            'match_datetime': dt_utc.isoformat(),
            'phase': match.phase,
            'status': match.status,
            'jm_status': jm.status,
            'result_90': match.result_90,
            'home_score_90': match.home_score_90,
            'away_score_90': match.away_score_90,
            'odds_1': jm.odds_1,
            'odds_x': jm.odds_x,
            'odds_2': jm.odds_2,
            'predict_locked': match.is_locked() or jm.status == 'cancelled',
            'opens_until': (dt_utc - timedelta(minutes=30)).isoformat(),
            'prediction': pred.to_dict() if pred else None,
        })

    first_dt = _first_match_datetime(jornada)
    locked = first_dt is not None and datetime.now(timezone.utc) >= first_dt

    return {
        'jornada': {
            **jornada.to_dict(),
            'locked': locked,
            'first_match_datetime': first_dt.isoformat() if first_dt else None,
        },
        'matches': matches_data,
        'units_used': units_used,
        'units_disponibles': MAX_UNITS - units_used,
    }


@jornadas_bp.route('/info', methods=['GET'])
def public_jornada_info():
    """Public endpoint — returns current active/upcoming jornada number (no auth required)."""
    jornada = (
        Jornada.query
        .filter(Jornada.status.in_(['active', 'upcoming']))
        .order_by(Jornada.date_start.asc())
        .first()
    )
    if not jornada:
        return jsonify({'jornada_number': None, 'status': None}), 200
    return jsonify({'jornada_number': jornada.number, 'status': jornada.status}), 200


@jornadas_bp.route('/list', methods=['GET'])
@jwt_required()
def list_jornadas():
    user_id = int(get_jwt_identity())
    active = (
        Jornada.query
        .filter(Jornada.status.in_(['upcoming', 'active']))
        .order_by(Jornada.date_start.asc())
        .all()
    )
    finished = (
        Jornada.query
        .filter_by(status='finished')
        .order_by(Jornada.date_start.desc())
        .limit(10)
        .all()
    )
    jornadas = active + finished
    return jsonify({'jornadas': [_build_jornada_payload(j, user_id) for j in jornadas]}), 200


@jornadas_bp.route('/current', methods=['GET'])
@jwt_required()
def get_current_jornada():
    user_id = int(get_jwt_identity())
    jornada = _get_active_jornada()
    if not jornada:
        return jsonify({'jornada': None, 'next_jornada': None}), 200
    return jsonify(_build_jornada_payload(jornada, user_id)), 200


@jornadas_bp.route('/predict', methods=['POST'])
@jwt_required()
def save_prediction():
    user_id = int(get_jwt_identity())
    data = request.get_json()

    jornada_match_id = data.get('jornada_match_id')
    predicted_result = data.get('predicted_result')
    units = data.get('units', 1)

    if not isinstance(jornada_match_id, int):
        return jsonify({'error': 'jornada_match_id inválido'}), 400

    jm = JornadaMatch.query.get(jornada_match_id)
    if not jm or jm.jornada.status not in ('active', 'upcoming'):
        return jsonify({'error': f'Partido {jornada_match_id} no pertenece a una jornada abierta'}), 400

    if jm.status == 'cancelled':
        return jsonify({'error': 'Este partido ha sido cancelado'}), 400

    jornada = jm.jornada

    if jm.match.is_locked():
        return jsonify({'error': 'Este partido ya está bloqueado'}), 403

    from app.utils import KNOCKOUT_PHASES
    is_knockout = jm.match.phase in KNOCKOUT_PHASES
    valid_results = ('1', '2') if is_knockout else ('1', 'X', '2')
    if predicted_result not in valid_results:
        return jsonify({'error': 'Resultado inválido' + (' (fase knockout: solo 1 o 2)' if is_knockout else '')}), 400

    if not isinstance(units, int) or units < 0 or units > MAX_UNITS_PER_MATCH:
        return jsonify({'error': f'Unidades inválidas (0-{MAX_UNITS_PER_MATCH})'}), 400

    jm_ids = [m.id for m in JornadaMatch.query.filter_by(jornada_id=jornada.id).all()]
    other_units = sum(
        p.units_wagered
        for p in PredictionV2.query.filter_by(user_id=user_id)
            .filter(PredictionV2.jornada_match_id.in_(jm_ids)).all()
        if p.jornada_match_id != jornada_match_id
    )
    if other_units + units > MAX_UNITS:
        return jsonify({'error': f'Total de unidades supera el máximo de {MAX_UNITS}'}), 400

    existing = PredictionV2.query.filter_by(user_id=user_id, jornada_match_id=jornada_match_id).first()
    if existing:
        existing.predicted_result = predicted_result
        existing.units_wagered = units
        pred = existing
    else:
        pred = PredictionV2(
            user_id=user_id,
            jornada_match_id=jornada_match_id,
            predicted_result=predicted_result,
            units_wagered=units,
        )
        db.session.add(pred)

    db.session.commit()
    return jsonify({'prediction': pred.to_dict()}), 200


@jornadas_bp.route('/my-stats', methods=['GET'])
@jwt_required()
def my_prediction_stats():
    from app.models import Match
    user_id = int(get_jwt_identity())

    preds = (PredictionV2.query
             .filter_by(user_id=user_id)
             .join(JornadaMatch, PredictionV2.jornada_match_id == JornadaMatch.id)
             .join(Match, JornadaMatch.match_id == Match.id)
             .order_by(PredictionV2.created_at.desc())
             .all())

    total = len(preds)
    correct = 0
    result_list = []

    for pred in preds:
        jm = pred.jornada_match
        match = jm.match
        result_known = match.result_90 is not None
        is_correct = result_known and pred.predicted_result == match.result_90
        if is_correct:
            correct += 1

        score = (f"{match.home_score_90}–{match.away_score_90}"
                 if match.home_score_90 is not None else None)

        result_list.append({
            'id': pred.id,
            'home_team': match.home_team,
            'away_team': match.away_team,
            'home_logo': match.home_logo,
            'away_logo': match.away_logo,
            'predicted_result': pred.predicted_result,
            'actual_result': match.result_90,
            'score': score,
            'points_earned': round(pred.points_earned or 0, 2),
            'units_wagered': pred.units_wagered,
            'is_correct': is_correct,
            'result_known': result_known,
            'created_at': pred.created_at.isoformat(),
        })

    return jsonify({
        'total_predictions': total,
        'correct_results': correct,
        'predictions': result_list,
    }), 200


@jornadas_bp.route('/history', methods=['GET'])
@jwt_required()
def get_jornada_history():
    user_id = int(get_jwt_identity())

    finished_jornadas = Jornada.query.filter_by(status='finished').order_by(Jornada.number.desc()).all()

    history = []
    for jornada in finished_jornadas:
        jm_ids = [jm.id for jm in JornadaMatch.query.filter_by(jornada_id=jornada.id).all()]
        preds = PredictionV2.query.filter_by(user_id=user_id).filter(
            PredictionV2.jornada_match_id.in_(jm_ids)
        ).all()

        units_used = sum(p.units_wagered for p in preds)
        points_earned = sum(p.points_earned or 0 for p in preds)
        unplayed_units = MAX_UNITS - units_used

        history.append({
            **jornada.to_dict(),
            'units_used': units_used,
            'points_from_bets': round(points_earned, 2),
            'points_from_unused_units': unplayed_units,
            'total_points': round(points_earned + unplayed_units, 2),
            'predictions_count': len(preds),
        })

    return jsonify({'history': history}), 200
