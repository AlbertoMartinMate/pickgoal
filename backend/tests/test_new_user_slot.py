"""Regla de altas (19/12/2026): el usuario nuevo ocupa el mejor puesto de bot de la División 2."""
import pytest

from app import db


def _rows(pattern):
    """'rrb...' → clasificación con pos 1..n; user_id = 1000 + índice."""
    return [{'user_id': 1000 + i, 'is_bot': c == 'b', 'pos': i + 1} for i, c in enumerate(pattern)]


@pytest.fixture
def two_groups(app, make_user):
    """Dos ligas de División 2 (ids reales de BD) para que best_bot_slot las encuentre."""
    from app.models import League, DivisionMember
    owner = make_user('owner2')
    la = League(name='D2 A', created_by=owner.id)
    lb = League(name='D2 B', created_by=owner.id)
    db.session.add_all([la, lb])
    db.session.flush()
    # Basta un miembro por liga para que existan en la división; las
    # clasificaciones se simulan con monkeypatch.
    for lg in (la, lb):
        u = make_user(f'm_{lg.id}', is_bot=True)
        db.session.add(DivisionMember(league_id=lg.id, user_id=u.id, is_bot=True, division=2))
    db.session.commit()
    return la.id, lb.id


def _patch_standings(monkeypatch, table):
    monkeypatch.setattr('app.divisions.get_division_standings', lambda lid: table[lid])


def test_best_position_wins_across_groups(two_groups, monkeypatch):
    from app.bots import best_bot_slot
    a, b = two_groups
    _patch_standings(monkeypatch, {a: _rows('r' * 8 + 'b' + 'r' * 4 + 'b' + 'rr'),   # bots 9.º y 14.º
                                   b: _rows('rrrrb' + 'b' * 11)})                   # mejor bot 5.º
    slot = best_bot_slot()
    assert (slot['league_id'], slot['pos']) == (b, 5)


def test_tie_on_position_goes_to_group_with_fewer_reals(two_groups, monkeypatch):
    from app.bots import best_bot_slot
    a, b = two_groups
    _patch_standings(monkeypatch, {a: _rows('r' * 8 + 'b' + 'r' * 7),        # bot 9.º, 15 reales
                                   b: _rows('r' * 8 + 'b' * 8)})             # bot 9.º, 8 reales
    assert best_bot_slot()['league_id'] == b


def test_full_tie_goes_to_lower_league_id(two_groups, monkeypatch):
    from app.bots import best_bot_slot
    a, b = two_groups
    _patch_standings(monkeypatch, {a: _rows('b' * 16), b: _rows('b' * 16)})
    assert best_bot_slot()['league_id'] == min(a, b)


def test_no_bots_in_division_returns_none(two_groups, monkeypatch):
    from app.bots import best_bot_slot
    a, b = two_groups
    _patch_standings(monkeypatch, {a: _rows('r' * 16), b: _rows('r' * 16)})
    assert best_bot_slot() is None


def test_primera_bots_are_not_used(division, monkeypatch):
    """La liga del fixture `division` es División 1 y tiene un bot: no se usa para altas."""
    from app.bots import best_bot_slot
    assert best_bot_slot() is None


def test_assign_new_user_takes_the_chosen_bot_slot(app, division, make_user):
    """Integración: el usuario hereda el hueco del bot elegido (duelos incluidos), no otro."""
    from app.models import DivisionMember, Duelo
    from app.bots import assign_new_user_to_division

    league = division['league']
    bot = division['bot']
    # Convertimos la liga del fixture en División 2 y añadimos un segundo bot
    # con más puntos de temporada en caché (el criterio antiguo lo elegiría a él).
    for dm in DivisionMember.query.filter_by(league_id=league.id).all():
        dm.division = 2
    other = make_user('bot_rico.', is_bot=True)
    db.session.add(DivisionMember(league_id=league.id, user_id=other.id, is_bot=True,
                                  division=2, season_div_points=99))
    db.session.commit()

    from app.divisions import get_division_standings
    best_bot_now = next(r for r in get_division_standings(league.id) if r['is_bot'])
    assert best_bot_now['user_id'] == bot.id  # ganó en J1: 3 pts frente a 0 del "bot rico"

    newbie = make_user('nuevo')
    db.session.commit()
    result = assign_new_user_to_division(newbie.id)

    assert result is not None
    dm = DivisionMember.query.filter_by(user_id=newbie.id).one()
    assert dm.league_id == league.id and dm.division == 2
    assert DivisionMember.query.filter_by(user_id=bot.id).first() is None
    assert DivisionMember.query.filter_by(user_id=other.id).first() is not None  # el criterio antiguo
    # El bot tenía duelo en J2: ahora es del usuario nuevo
    assert Duelo.query.filter_by(jornada_id=division['j2'].id).filter(
        (Duelo.player1_id == newbie.id) | (Duelo.player2_id == newbie.id)).count() == 1


def test_admins_are_alerted_when_no_bot_slot(app, make_user, monkeypatch):
    """Sin bots en División 2: el usuario queda sin división y se avisa a los admins (solo a ellos)."""
    from app.bots import assign_new_user_to_division

    admin = make_user('jefe', is_admin=True)
    make_user('normal')
    newbie = make_user('recien')
    db.session.commit()

    sent = []
    monkeypatch.setattr('app.routes.notifications.send_push_notification',
                        lambda uid, title, body, url='/': sent.append((uid, title, body)) or 1)

    assert assign_new_user_to_division(newbie.id) is None
    assert [s[0] for s in sent] == [admin.id]
    assert 'recien' in sent[0][2] and 'Falta un bot' in sent[0][1]


def test_no_alert_when_slot_found(two_groups, make_user, monkeypatch):
    from app.bots import assign_new_user_to_division
    make_user('jefe', is_admin=True)
    newbie = make_user('recien2')
    db.session.commit()
    sent = []
    monkeypatch.setattr('app.routes.notifications.send_push_notification',
                        lambda *a, **k: sent.append(a) or 1)
    assert assign_new_user_to_division(newbie.id) is not None
    assert sent == []
