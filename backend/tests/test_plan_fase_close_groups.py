"""Plan del cierre de fase con grupos (función pura, sin BD)."""
import pytest

from app.divisions import plan_fase_close_groups, _snake_order


def ordered(pattern, start_uid):
    out = [{'user_id': start_uid + i, 'is_bot': c == 'b', 'pos': i + 1} for i, c in enumerate(pattern)]
    return out


def test_snake_two_groups():
    assert _snake_order(4, 2) == [0, 1, 1, 0]
    assert _snake_order(8, 4) == [0, 1, 2, 3, 3, 2, 1, 0]


def test_symmetric_when_both_groups_have_reals():
    primera = ordered('r' * 16, 100)
    a = ordered('r' * 14 + 'b' * 2, 200)
    b = ordered('r' * 3 + 'b' * 13, 300)
    plan = plan_fase_close_groups(primera, [(5, a), (9, b)])

    assert [(r['pos'], r['to_league_id']) for r in plan['relegated']] == [(13, 5), (14, 9), (15, 9), (16, 5)]
    assert [p['user_id'] for p in plan['promoted'][5]] == [200, 201]
    assert [p['user_id'] for p in plan['promoted'][9]] == [300, 301]
    assert plan['primera'] == {'before': 16, 'relegated': 4, 'promoted_in': 4, 'bots_added': 0, 'after': 16}
    assert all(g['after'] == 16 and g['eliminated_bots'] == 0 for g in plan['groups'])


def test_bots_never_promote_and_best_reals_skip_bots():
    primera = ordered('r' * 16, 100)
    a = ordered('b' + 'r' * 13 + 'b' * 2, 200)  # un bot en cabeza
    b = ordered('r' * 16, 300)
    plan = plan_fase_close_groups(primera, [(5, a), (9, b)])
    assert [p['user_id'] for p in plan['promoted'][5]] == [201, 202]  # salta al bot 1.º


def test_group_without_reals_promotes_none_and_fills_with_bots():
    """Hoy: grupo B todo bots → no sube nadie de B, Primera +2 bots, B elimina 2 bots."""
    primera = ordered('r' * 16, 100)
    a = ordered('r' * 8 + 'b' + 'r' * 4 + 'b' + 'r' * 2, 200)  # bots 9.º y 14.º
    b = ordered('b' * 16, 300)
    plan = plan_fase_close_groups(primera, [(5, a), (9, b)])

    assert plan['promoted'][9] == []
    assert plan['primera'] == {'before': 16, 'relegated': 4, 'promoted_in': 2, 'bots_added': 2, 'after': 16}
    ga, gb = plan['groups']
    assert (ga['before'], ga['promoted'], ga['incoming'], ga['eliminated_bots'], ga['after']) == (16, 2, 2, 0, 16)
    assert (gb['before'], gb['promoted'], gb['incoming'], gb['eliminated_bots'], gb['after']) == (16, 0, 2, 2, 16)
    # Se eliminan los bots peor clasificados de B (16.º y 15.º), nunca los que llegan de Primera
    assert [e['pos'] for e in plan['eliminated_bots'][9]] == [16, 15]


def test_one_real_in_group():
    primera = ordered('r' * 16, 100)
    a = ordered('r' * 16, 200)
    b = ordered('b' * 5 + 'r' + 'b' * 10, 300)
    plan = plan_fase_close_groups(primera, [(5, a), (9, b)])
    assert [p['pos'] for p in plan['promoted'][9]] == [6]
    assert plan['primera']['bots_added'] == 1
    assert plan['groups'][1]['eliminated_bots'] == 1


def test_error_if_group_must_eliminate_but_has_no_bots():
    """Un grupo de 16 reales que recibe 2 y solo sube 1 se quedaría en 17 sin bots que eliminar."""
    primera = ordered('r' * 16, 100)
    a = ordered('r' * 16, 200)
    b = ordered('r' * 16, 300)
    with pytest.raises(ValueError):
        plan_fase_close_groups(primera, [(5, a), (9, b)], promotion_per_group=1)
