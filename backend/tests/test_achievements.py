from datetime import date, datetime, timedelta

import pytest

from app import db


@pytest.fixture
def history(app, make_user):
    """Temporada con 12 jornadas finalizadas, 3 reales y 1 bot, sin filas de stats."""
    from app.models import Season, Jornada

    season = Season(name='26/27', start_date=date(2026, 8, 1), end_date=date(2027, 6, 1))
    db.session.add(season)
    db.session.flush()
    base = datetime(2026, 9, 1)
    jornadas = []
    for n in range(1, 13):
        j = Jornada(season_id=season.id, number=n, status='finished',
                    date_start=base + timedelta(days=7 * n), date_end=base + timedelta(days=7 * n + 3))
        db.session.add(j)
        jornadas.append(j)
    db.session.flush()
    users = dict(ana=make_user('ana'), beto=make_user('beto'), carla=make_user('carla'),
                 bot=make_user('bot_1.', is_bot=True))
    db.session.commit()
    return dict(season=season, jornadas=jornadas, **users)


def add_stats(h, user, n, points=20.0, hits=5, duel=None, fase=1):
    from app.models import UserJornadaStats
    j = h['jornadas'][n - 1]
    db.session.add(UserJornadaStats(user_id=user.id, jornada_id=j.id, season_id=h['season'].id, fase=fase,
                                    points=points, hits=hits, matches_counted=10, duel_result=duel,
                                    is_bot=user.is_bot))


def earned_slugs(user):
    from app.models import UserAchievement
    return {ua.achievement.slug: ua.count for ua in UserAchievement.query.filter_by(user_id=user.id).all()}


def test_streak_counts_wins_bye_is_neutral_and_missing_result_breaks(history):
    from app.achievements import check_achievements
    ana, beto = history['ana'], history['beto']
    # ana: W W B W W  -> racha 4 (el bye no rompe)
    for n, d in enumerate(['W', 'W', 'B', 'W', 'W'], 1):
        add_stats(history, ana, n, duel=d)
    # beto: W W (sin resultado) W W -> racha máx 2
    for n, d in enumerate(['W', 'W', None, 'W', 'W'], 1):
        add_stats(history, beto, n, duel=d)
    db.session.commit()

    check_achievements(ana.id)
    check_achievements(beto.id)
    assert 'racha_duelos_3' in earned_slugs(ana)
    assert 'racha_duelos_5' not in earned_slugs(ana)
    assert 'racha_duelos_3' not in earned_slugs(beto)


def test_idempotent_and_never_removes(history):
    from app.achievements import check_achievements
    from app.models import UserAchievement, UserJornadaStats
    ana = history['ana']
    for n in (1, 2, 3):
        add_stats(history, ana, n, duel='W', hits=8)
    db.session.commit()

    first = check_achievements(ana.id)
    assert 'racha_duelos_3' in first and 'aciertos_8_x3' in first
    assert check_achievements(ana.id) == []
    n_rows = UserAchievement.query.filter_by(user_id=ana.id).count()

    # Si el historial cambia y ya no lo justificaría, el logro se queda
    UserJornadaStats.query.filter_by(user_id=ana.id).delete()
    db.session.commit()
    assert check_achievements(ana.id) == []
    assert UserAchievement.query.filter_by(user_id=ana.id).count() == n_rows


def test_bots_get_nothing_and_do_not_count_in_jornada_ranking(history):
    from app.achievements import check_achievements, check_all_achievements
    ana, beto, bot = history['ana'], history['beto'], history['bot']
    add_stats(history, bot, 1, points=90.0, hits=10, duel='W')
    add_stats(history, ana, 1, points=40.0)
    add_stats(history, beto, 1, points=30.0)
    db.session.commit()

    assert check_achievements(bot.id) == []
    check_all_achievements()
    assert earned_slugs(bot) == {}
    # ana es 1ª entre reales y récord de jornada, aunque el bot puntuó más
    assert {'jornada_1_x1', 'record_jornada', 'record_top3'} <= set(earned_slugs(ana))
    assert 'record_jornada' not in earned_slugs(beto)


def test_jornada_ties_share_position(history):
    from app.achievements import HistoryData
    ana, beto, carla = history['ana'], history['beto'], history['carla']
    add_stats(history, ana, 1, points=30.0)
    add_stats(history, beto, 1, points=30.0)
    add_stats(history, carla, 1, points=10.0)
    db.session.commit()
    ranks = HistoryData().jornada_ranks()[history['jornadas'][0].id]
    assert ranks == {ana.id: 1, beto.id: 1, carla.id: 3}


def test_fase_trophies_accumulate_with_counter(history):
    from app.achievements import check_achievements, rank_points
    from app.models import FaseResult
    ana, bot = history['ana'], history['bot']
    add_stats(history, ana, 1)
    for fase, last in ((1, 4), (2, 8)):
        db.session.add(FaseResult(season_id=history['season'].id, fase=fase, last_jornada_number=last,
                                  division=1, user_id=ana.id, position=1, fase_points=200.0))
        db.session.add(FaseResult(season_id=history['season'].id, fase=fase, last_jornada_number=last,
                                  division=2, user_id=bot.id, is_bot=True, position=1, fase_points=300.0))
    db.session.commit()

    check_achievements(ana.id)
    got = earned_slugs(ana)
    assert got['campeon_fase_d1'] == 2
    assert 'campeon_fase_d2' not in got
    assert rank_points({s: {'count': c} for s, c in got.items()}) >= 60


def add_fase_result(h, user, fase, last, points, division=1, position=5):
    from app.models import FaseResult
    db.session.add(FaseResult(season_id=h['season'].id, fase=fase, last_jornada_number=last,
                              division=division, user_id=user.id, is_bot=user.is_bot,
                              position=position, fase_points=points))


def test_fase_points_only_at_fase_close_and_strictly_greater(history):
    from app.achievements import check_achievements
    ana, beto = history['ana'], history['beto']
    for n in range(1, 11):
        add_stats(history, ana, n, points=30.0)
        add_stats(history, beto, n, points=35.0)
    db.session.commit()
    # Fase en curso con 350 puntos: todavía no se da
    check_achievements(beto.id)
    assert 'fase_300' not in earned_slugs(beto)

    add_fase_result(history, ana, 1, 10, 300.0)   # 300 justos: no
    add_fase_result(history, beto, 1, 10, 350.0)
    db.session.commit()
    check_achievements(ana.id)
    check_achievements(beto.id)
    assert 'fase_300' not in earned_slugs(ana)
    assert 'fase_300' in earned_slugs(beto)


def test_streak_crosses_fase_boundary_j15_j16(app, make_user):
    """La racha sigue de J15 (fase 1) a J16 (fase 2); el bye en medio no rompe."""
    from app.models import Season, Jornada
    from app.achievements import check_achievements
    season = Season(name='26/27', start_date=date(2026, 8, 1), end_date=date(2027, 6, 1))
    db.session.add(season)
    db.session.flush()
    js = {}
    for n in range(13, 19):
        js[n] = Jornada(season_id=season.id, number=n, status='finished',
                        date_start=datetime(2026, 11, 1) + timedelta(days=7 * n),
                        date_end=datetime(2026, 11, 3) + timedelta(days=7 * n))
        db.session.add(js[n])
    ana = make_user('ana')
    db.session.flush()
    h = {'season': season, 'jornadas': [None] * 12 + [js[n] for n in range(13, 19)]}
    # J13 L | J14 W | J15 W | J16 B | J17 W | J18 W  -> 4 seguidas cruzando la fase
    for n, d in ((13, 'L'), (14, 'W'), (15, 'W'), (16, 'B'), (17, 'W'), (18, 'W')):
        add_stats(h, ana, n, duel=d, fase=1 if n <= 15 else 2)
    add_fase_result(h, ana, 1, 15, 100.0)  # la fase 1 está cerrada
    db.session.commit()

    check_achievements(ana.id)
    assert 'racha_duelos_3' in earned_slugs(ana)
    from app.achievements import HistoryData, compute_user
    _, prog = compute_user(ana.id, HistoryData())
    assert prog['duel_streak_best'] == 4 and prog['duel_streak_current'] == 4


def test_streak_broken_by_jornada_without_row(history):
    from app.achievements import HistoryData, compute_user
    ana = history['ana']
    for n in (1, 2, 4, 5):  # falta la J3: estuvo fuera
        add_stats(history, ana, n, duel='W')
    db.session.commit()
    _, prog = compute_user(ana.id, HistoryData())
    assert prog['duel_streak_best'] == 2


def test_close_season_requires_last_fase_and_awards_season_trophies(history):
    from app.divisions import close_season
    from app.models import Season
    ana, beto, bot = history['ana'], history['beto'], history['bot']
    for u in (ana, beto):
        add_stats(history, u, 1)
    db.session.commit()

    with pytest.raises(ValueError, match='última fase'):
        close_season(history['season'].id)
    assert db.session.get(Season, history['season'].id).status != 'finished'

    # Última fase cerrada tras la J12: bot 1º por puntos generales, ana 2ª, beto 3º
    add_fase_result(history, bot, 1, 12, 900.0, position=1)
    add_fase_result(history, ana, 1, 12, 820.0, position=2)
    add_fase_result(history, beto, 1, 12, 560.0, position=3)
    db.session.commit()
    summary = close_season(history['season'].id)

    assert db.session.get(Season, history['season'].id).status == 'finished'
    assert summary['new_achievements'] > 0
    a, b = earned_slugs(ana), earned_slugs(beto)
    assert 'subcampeon_temporada_d1' in a and 'temporada_800' in a and 'temporada_550' in a
    assert 'tercero_temporada_d1' in b and 'temporada_550' in b and 'temporada_800' not in b
    assert earned_slugs(bot) == {}
    with pytest.raises(ValueError, match='ya está cerrada'):
        close_season(history['season'].id)


def _won_jornada(division):
    """Usuarios reales que tienen 'Ganador de jornada' tras cerrar J2 del fixture."""
    from app.models import UserAchievement, Achievement
    return {ua.user_id for ua in UserAchievement.query.join(Achievement)
            .filter(Achievement.slug == 'jornada_1_x1').all()}


def _add_finished_match(division):
    from app.models import Match, JornadaMatch
    m = Match(api_id=999, phase='no_draw', home_team='A', away_team='B', status='finished',
              match_datetime=datetime.utcnow() - timedelta(days=2), home_score_90=1, away_score_90=0,
              result_90='1')
    db.session.add(m)
    db.session.flush()
    db.session.add(JornadaMatch(jornada_id=division['j2'].id, match_id=m.id, status='finished'))
    db.session.commit()
    return m


def test_achievements_on_scheduled_close(division):
    from app.scheduler import cerrar_jornada
    from flask import current_app
    cerrar_jornada(current_app._get_current_object())
    assert _won_jornada(division)


def test_achievements_on_auto_close_when_results_complete(division):
    """Camino de sync_stuck_matches / resultado manual: close_completed_jornadas."""
    from app.scheduler import close_completed_jornadas
    m = _add_finished_match(division)
    close_completed_jornadas(m.id)
    assert _won_jornada(division)


def test_achievements_on_admin_manual_close(app, division, make_user):
    from flask_jwt_extended import create_access_token
    admin = make_user('admin', is_admin=True)
    db.session.commit()
    r = app.test_client().post(f'/api/v2/admin/jornada/{division["j2"].id}/close',
                               headers={'Authorization': f'Bearer {create_access_token(identity=str(admin.id))}'})
    assert r.status_code == 200, r.get_json()
    assert _won_jornada(division)


def test_endpoints(app, history):
    from flask_jwt_extended import create_access_token
    ana = history['ana']
    for n in (10, 11, 12):  # las tres últimas: racha actual viva
        add_stats(history, ana, n, duel='W', hits=7, points=25.0)
    db.session.commit()
    from app.achievements import check_achievements
    check_achievements(ana.id)

    client = app.test_client()
    headers = {'Authorization': f'Bearer {create_access_token(identity=str(ana.id))}'}
    r = client.get('/api/v2/stats/me', headers=headers)
    assert r.status_code == 200
    body = r.get_json()
    assert body['jornadas_played'] == 3 and body['total_points'] == 75.0
    assert body['duels']['W'] == 3 and body['duel_streak_best'] == 3

    r = client.get('/api/v2/achievements/me', headers=headers)
    assert r.status_code == 200
    body = r.get_json()
    duelos = next(i for i in body['items'] if i['item'] == 'duelos')
    racha5 = next(a for a in duelos['achievements'] if a['slug'] == 'racha_duelos_5')
    assert racha5['progress'] == {'current': 3, 'target': 5}
    assert body['rank_points'] >= 15

    bot_headers = {'Authorization': f'Bearer {create_access_token(identity=str(history["bot"].id))}'}
    assert client.get('/api/v2/achievements/me', headers=bot_headers).status_code == 404


def test_duel_balance_uses_fase_results_for_closed_fases_but_streak_does_not(history):
    """Fase 1 cerrada con 12-0-3 oficial aunque solo consten 2 jornadas; fase 2 por jornada."""
    from app.achievements import HistoryData, compute_user
    ana = history['ana']
    add_stats(history, ana, 1, duel='W', fase=1)
    add_stats(history, ana, 2, duel=None, fase=1)
    add_stats(history, ana, 3, duel='W', fase=2)
    add_stats(history, ana, 4, duel='L', fase=2)
    add_fase_result(history, ana, 1, 2, 300.0)
    from app.models import FaseResult
    fr = FaseResult.query.filter_by(user_id=ana.id).one()
    fr.g, fr.e, fr.p = 12, 0, 3
    db.session.commit()
    _, prog = compute_user(ana.id, HistoryData())
    assert prog['duels'] == {'W': 13, 'D': 0, 'L': 4}
    assert prog['duel_streak_best'] == 1  # la J2 sin resultado rompe


def test_fase_progress_is_current_fase_not_best_closed(app, history):
    from flask_jwt_extended import create_access_token
    from app.achievements import check_achievements
    ana = history['ana']
    for n in range(1, 11):
        add_stats(history, ana, n, points=44.0, fase=1)   # fase 1: 440
    for n in (11, 12):
        add_stats(history, ana, n, points=40.0, fase=2)   # fase 2 en curso: 80
    add_fase_result(history, ana, 1, 10, 440.0)
    db.session.commit()
    check_achievements(ana.id)
    r = app.test_client().get('/api/v2/achievements/me',
                              headers={'Authorization': f'Bearer {create_access_token(identity=str(ana.id))}'})
    records = next(i for i in r.get_json()['items'] if i['item'] == 'records')
    f450 = next(a for a in records['achievements'] if a['slug'] == 'fase_450')
    assert f450['progress'] == {'current': 80.0, 'target': 450}


def test_pleno_10_is_a_regular_achievement_not_a_pleno_pickgoal():
    from app.achievements import CATALOG, CATALOG_BY_SLUG
    assert CATALOG_BY_SLUG['pleno_10']['is_pleno'] is False
    jornada = [a for a in CATALOG if a['item'] == 'jornada' and not a['is_pleno']]
    assert len(jornada) == 7
    assert [a['slug'] for a in CATALOG if a['is_pleno']] == [
        'pleno_trofeos', 'pleno_duelos', 'pleno_jornada', 'pleno_records']


def test_endpoints_for_real_user_without_history_or_division(app, history):
    from flask_jwt_extended import create_access_token
    carla = history['carla']  # sin filas, sin división, sin logros
    add_stats(history, history['ana'], 1, points=40.0)  # que haya algún récord ajeno
    db.session.commit()
    client = app.test_client()
    headers = {'Authorization': f'Bearer {create_access_token(identity=str(carla.id))}'}

    r = client.get('/api/v2/stats/me', headers=headers)
    assert r.status_code == 200
    body = r.get_json()
    assert body['jornadas_played'] == 0 and body['best_jornada'] is None
    assert body['duels'] == {'W': 0, 'D': 0, 'L': 0} and body['fases'] == [] and body['jornadas'] == []

    r = client.get('/api/v2/achievements/me', headers=headers)
    assert r.status_code == 200
    body = r.get_json()
    assert body['rank_points'] == 0 and body['trophy_count'] == 0
    assert body['status']['name'] == 'Rookie'
    assert body['context']['record']['username'] == 'ana'
    assert all(not a['earned'] for i in body['items'] for a in i['achievements'])
