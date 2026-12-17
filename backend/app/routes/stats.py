"""Stats y Logros del usuario autenticado. Solo lectura: los logros se escriben
en check_achievements (cierre de jornada / cierre de fase)."""
from flask import Blueprint, jsonify
from flask_jwt_extended import jwt_required, get_jwt_identity

from app import db
from app.models import User, UserAchievement

stats_bp = Blueprint('stats_v2', __name__)
achievements_bp = Blueprint('achievements_v2', __name__)


def _iso(dt):
    return dt.isoformat() if dt else None


@stats_bp.route('/me', methods=['GET'])
@jwt_required()
def my_stats():
    from app.achievements import HistoryData, compute_user

    user_id = int(get_jwt_identity())
    user = db.session.get(User, user_id)
    if not user or user.is_bot:
        return jsonify({'error': 'Solo usuarios reales'}), 404

    data = HistoryData()
    rows = data.rows_by_user.get(user_id, [])
    _, prog = compute_user(user_id, data)
    ranks = data.jornada_ranks()

    jornadas = []
    for r in rows:
        j = data.jornadas[r.jornada_id]
        jornadas.append({
            'jornada_id': r.jornada_id, 'number': j.number, 'season_id': r.season_id, 'fase': r.fase,
            'points': round(r.points, 2), 'hits': r.hits, 'matches': r.matches_counted,
            'duel_result': r.duel_result, 'division': r.division,
            'rank': ranks.get(r.jornada_id, {}).get(user_id),
            'participants': len(ranks.get(r.jornada_id, {})),
        })

    played = len(rows)
    total_points = round(sum(r.points for r in rows), 2)
    total_hits = sum(r.hits for r in rows)
    total_matches = sum(r.matches_counted for r in rows)
    best = max(jornadas, key=lambda x: x['points'], default=None)

    return jsonify({
        'user_id': user_id,
        'jornadas_played': played,
        'total_points': total_points,
        'avg_points': round(total_points / played, 2) if played else 0,
        'total_hits': total_hits,
        'hit_rate': round(total_hits / total_matches, 3) if total_matches else 0,
        'best_jornada': best,
        'duels': prog['duels'],
        'duel_streak_current': prog['duel_streak_current'],
        'duel_streak_best': prog['duel_streak_best'],
        'jornada_rank_counts': prog['jornada_rank_counts'],
        'fases': sorted(prog['fase_totals'].values(), key=lambda f: (f['season_id'], f['fase'])),
        'jornadas': jornadas,
    }), 200


@achievements_bp.route('/me', methods=['GET'])
@jwt_required()
def my_achievements():
    from app.achievements import (HistoryData, compute_user, rank_points, rank_status,
                                  CATALOG, ITEMS, TIER_LABELS)

    user_id = int(get_jwt_identity())
    user = db.session.get(User, user_id)
    if not user or user.is_bot:
        return jsonify({'error': 'Solo usuarios reales'}), 404

    stored = {
        ua.achievement.slug: ua
        for ua in UserAchievement.query.filter_by(user_id=user_id).all()
        if ua.achievement
    }
    _, prog = compute_user(user_id, HistoryData())
    rc = prog['jornada_rank_counts']

    # Progreso hacia cada objetivo no conseguido: (actual, objetivo)
    current = {
        'racha_duelos_3': prog['duel_streak_current'], 'racha_duelos_5': prog['duel_streak_current'],
        'racha_duelos_10': prog['duel_streak_current'],
        'aciertos_7_x5': prog['jornadas_7plus'], 'aciertos_8_x3': prog['jornadas_8plus'],
        'pleno_10': prog['jornadas_10'],
        'jornada_1_x1': rc[1], 'jornada_1_x3': rc[1], 'jornada_2_x5': rc[2], 'jornada_3_x10': rc[3],
        'fase_300': prog['best_fase_points'], 'fase_450': prog['best_fase_points'],
        'temporada_550': prog['best_season_points'], 'temporada_800': prog['best_season_points'],
    }

    items = []
    for item, label in ITEMS:
        entries = []
        for a in (a for a in CATALOG if a['item'] == item):
            ua = stored.get(a['slug'])
            entry = {
                'slug': a['slug'], 'name': a['name'], 'description': a['description'],
                'tier': a['tier'], 'tier_label': TIER_LABELS[a['tier']], 'points': a['points'],
                'is_repeatable': a['is_repeatable'], 'is_pleno': a['is_pleno'],
                'earned': ua is not None, 'count': ua.count if ua else 0,
                'earned_at': _iso(ua.earned_at) if ua else None,
                'last_earned_at': _iso(ua.last_earned_at) if ua else None,
                'progress': None,
            }
            if not ua and a['slug'] in current and a['threshold']:
                entry['progress'] = {'current': current[a['slug']], 'target': a['threshold']}
            entries.append(entry)
        members = [e for e in entries if not e['is_pleno']]
        items.append({
            'item': item, 'label': label,
            'earned': sum(1 for e in members if e['earned']), 'total': len(members),
            'achievements': entries,
        })

    earned_for_points = {slug: {'count': ua.count} for slug, ua in stored.items()}
    pts = rank_points(earned_for_points)
    trophies = [e for e in items[0]['achievements'] if e['earned']]
    return jsonify({
        'user_id': user_id,
        'rank_points': pts,
        'status': rank_status(pts),
        'trophy_count': sum(e['count'] for e in trophies),
        'items': items,
    }), 200
