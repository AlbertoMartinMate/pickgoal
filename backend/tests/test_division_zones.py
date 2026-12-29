"""Zonas (sombreado) de la clasificación según la división:
División 1 sin ascenso y con descenso de 4; División 2 con ascenso solo para
los 2 primeros de cada grupo y sin descenso mientras no exista la División 3
(en cuanto exista, el descenso aparece solo)."""
from flask_jwt_extended import create_access_token

from app import db
from app.divisions import division_zone, get_division_standings


def _zones(division, n=16, has_lower=None):
    if has_lower is None:
        has_lower = division == 1
    return [division_zone(division, pos, n, has_lower) for pos in range(1, n + 1)]


def test_division_1_relegation_bottom_4_no_promotion():
    z = _zones(1)
    assert 'promotion' not in z
    assert z[:12] == ['mid'] * 12
    assert z[12:] == ['relegation'] * 4


def test_division_2_promotion_is_by_position_bots_included(app, make_user):
    """Suben los 2 primeros de cada grupo, sean bots o reales: un grupo solo de
    bots también tiene sus 2 primeros en verde."""
    lg = _league(make_user, 'SoloBots', 2)
    rows = get_division_standings(lg.id)
    assert all(r['is_bot'] for r in rows)
    assert [r['zone'] for r in rows] == ['promotion'] * 2 + ['mid'] * 14


def test_division_2_relegation_appears_with_division_3():
    z = _zones(2, has_lower=True)
    assert z[:2] == ['promotion'] * 2
    assert z[2:12] == ['mid'] * 10
    assert z[12:] == ['relegation'] * 4


def test_standings_division_2_red_only_once_division_3_exists(app, make_user):
    _league(make_user, 'Primera', 1)
    seg = _league(make_user, 'SegundaA', 2)
    zones = lambda: [r['zone'] for r in get_division_standings(seg.id)]
    assert 'relegation' not in zones()
    tercera = _league(make_user, 'TerceraA', 3)
    assert zones() == ['promotion'] * 2 + ['mid'] * 10 + ['relegation'] * 4
    t = [r['zone'] for r in get_division_standings(tercera.id)]
    assert t == ['promotion'] * 2 + ['mid'] * 14


def test_division_2_promotion_top_2_no_relegation():
    z = _zones(2)
    assert z[:2] == ['promotion'] * 2
    assert z[2:] == ['mid'] * 14
    assert 'relegation' not in z


def _league(make_user, name, division, n=16):
    from app.models import League, DivisionMember
    owner = make_user(f'owner_{name}')
    lg = League(name=name, created_by=owner.id)
    db.session.add(lg)
    db.session.flush()
    for i in range(n):
        b = make_user(f'{name}_bot{i}', is_bot=True)
        db.session.add(DivisionMember(league_id=lg.id, user_id=b.id, is_bot=True, division=division))
    db.session.commit()
    return lg


def test_standings_zones_per_league(app, make_user):
    primera = _league(make_user, 'Primera', 1)
    seg_a = _league(make_user, 'SegundaA', 2)
    seg_b = _league(make_user, 'SegundaB', 2)

    def count(lid, zone):
        return sum(r['zone'] == zone for r in get_division_standings(lid))

    assert (count(primera.id, 'promotion'), count(primera.id, 'relegation')) == (0, 4)
    for lg in (seg_a, seg_b):
        assert (count(lg.id, 'promotion'), count(lg.id, 'relegation')) == (2, 0)


def test_all_divisions_endpoint_carries_zones(app, make_user):
    _league(make_user, 'Primera', 1)
    _league(make_user, 'SegundaA', 2)
    _league(make_user, 'SegundaB', 2)
    token = create_access_token(identity=str(make_user('lector').id))
    resp = app.test_client().get('/api/v2/clasificacion/all-divisions',
                                 headers={'Authorization': f'Bearer {token}'})
    assert resp.status_code == 200
    got = {d['label']: [r['zone'] for r in d['standings']] for d in resp.get_json()['divisions']}
    assert got['División 1'] == ['mid'] * 12 + ['relegation'] * 4
    assert got['División 2 · Grupo A'] == ['promotion'] * 2 + ['mid'] * 14
    assert got['División 2 · Grupo B'] == ['promotion'] * 2 + ['mid'] * 14


# ── Desempate (regla del usuario, 20/12/2026) ────────────────────────────────
from app.divisions import rank_standings


def _r(uid, pts, gen, seniority=None):
    return {'user_id': uid, 'pts_division': pts, 'pts_general': gen,
            '_seniority': uid if seniority is None else seniority}


def _order(rows, h2h=None):
    return [r['user_id'] for r in rank_standings(rows, h2h or {})]


def test_tie_of_2_head_to_head_winner_first():
    # 2 tenía más puntos generales, pero 1 le ganó el duelo directo
    rows = [_r(1, 9, 100.0), _r(2, 9, 300.0), _r(3, 12, 50.0)]
    assert _order(rows, {(1, 2): 3, (2, 1): 0}) == [3, 1, 2]


def test_tie_of_2_without_duel_by_general_points():
    rows = [_r(1, 9, 100.0), _r(2, 9, 300.0)]
    assert _order(rows) == [2, 1]


def test_tie_of_2_drawn_duel_by_general_points():
    rows = [_r(1, 9, 100.0), _r(2, 9, 300.0)]
    assert _order(rows, {(1, 2): 1, (2, 1): 1}) == [2, 1]


def test_tie_of_3_by_general_points_ignores_head_to_head():
    rows = [_r(1, 6, 100.0), _r(2, 6, 300.0), _r(3, 6, 200.0)]
    # aunque 1 ganara a 2 y a 3, en empate de 3 manda la clasificación general
    h2h = {(1, 2): 3, (2, 1): 0, (1, 3): 3, (3, 1): 0}
    assert _order(rows, h2h) == [2, 3, 1]


def test_two_different_tie_groups_in_same_table():
    rows = [_r(1, 12, 10.0), _r(2, 9, 50.0), _r(3, 9, 80.0),        # empate de 2 (9 pts)
            _r(4, 3, 10.0), _r(5, 3, 30.0), _r(6, 3, 20.0), _r(7, 0, 0.0)]  # empate de 3 (3 pts)
    h2h = {(2, 3): 3, (3, 2): 0}
    assert _order(rows, h2h) == [1, 2, 3, 5, 6, 4, 7]


def test_full_tie_falls_back_to_seniority():
    rows = [_r(1, 0, 0.0, seniority=20), _r(2, 0, 0.0, seniority=10), _r(3, 0, 0.0, seniority=30)]
    assert _order(rows) == [2, 1, 3]


def _h2h_league(make_user, with_previous_fase_duel=False):
    """x e y empatan a 3 pts; y tiene más puntos generales pero x le ganó el
    duelo directo en esta fase (J1)."""
    from app.models import League, DivisionMember, Duelo, Season, Jornada, FaseResult
    from datetime import date, datetime, timedelta
    owner = make_user('owner_h2h')
    lg = League(name='H2H', created_by=owner.id)
    db.session.add(lg)
    db.session.flush()
    x, y, w, z = (make_user(n) for n in ('x', 'y', 'w', 'z'))
    for u in (x, y, w, z):
        db.session.add(DivisionMember(league_id=lg.id, user_id=u.id, is_bot=False, division=2))
    season = Season(name='h2h', start_date=date(2026, 8, 1), end_date=date(2027, 6, 1))
    db.session.add(season)
    db.session.flush()
    now = datetime.utcnow()
    j = {}
    for n in (1, 2):
        j[n] = Jornada(season_id=season.id, number=n + 15, status='finished',
                       date_start=now - timedelta(days=30 - n), date_end=now - timedelta(days=29 - n))
        db.session.add(j[n])
    db.session.flush()
    # J16: x gana a y (pocos puntos); w-z empatan
    db.session.add(Duelo(jornada_id=j[1].id, division_league_id=lg.id, player1_id=x.id, player2_id=y.id,
                         points_player1=10, points_player2=5, div_points_p1=3, div_points_p2=0))
    db.session.add(Duelo(jornada_id=j[1].id, division_league_id=lg.id, player1_id=w.id, player2_id=z.id,
                         points_player1=1, points_player2=1, div_points_p1=1, div_points_p2=1))
    # J17: y gana a w con muchos puntos; x pierde con z
    db.session.add(Duelo(jornada_id=j[2].id, division_league_id=lg.id, player1_id=y.id, player2_id=w.id,
                         points_player1=90, points_player2=1, div_points_p1=3, div_points_p2=0))
    db.session.add(Duelo(jornada_id=j[2].id, division_league_id=lg.id, player1_id=x.id, player2_id=z.id,
                         points_player1=2, points_player2=3, div_points_p1=0, div_points_p2=3))
    if with_previous_fase_duel:
        # La fase anterior terminó en la J16: el duelo directo x-y ya no es de esta fase
        db.session.add(FaseResult(season_id=season.id, fase=1, last_jornada_number=16, league_id=lg.id,
                                  division=2, user_id=x.id, position=1))
    db.session.commit()
    return lg


def test_standings_use_head_to_head_and_match_fase_close_order(app, make_user):
    from app.divisions import _standings_with_tiebreaker
    lg = _h2h_league(make_user)
    rows = get_division_standings(lg.id)
    names = [r['username'] for r in rows]
    # z: 4 pts. x e y: 3 pts; y tiene más generales pero x ganó el directo. w: 1 pt
    assert names == ['z', 'x', 'y', 'w']
    assert [r['zone'] for r in rows] == ['promotion', 'promotion', 'mid', 'mid']
    assert [r['user_id'] for r in _standings_with_tiebreaker(lg.id)] == [r['user_id'] for r in rows]


def test_head_to_head_only_counts_current_fase(app, make_user):
    lg = _h2h_league(make_user, with_previous_fase_duel=True)
    names = [r['username'] for r in get_division_standings(lg.id)]
    # el directo x-y fue en la fase anterior: decide la general (y > x)
    assert names.index('y') < names.index('x')
