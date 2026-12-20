"""Usuarios en lista de espera (sin división): colocación en el grupo B
(waiting_users, place_waiting_users) y displace_bot(commit=False)."""
from datetime import datetime, timedelta

import pytest
from app import db


# ── (b) colocación de usuarios en espera ─────────────────────────────────────

@pytest.fixture
def waiting(app, division, make_user):
    """La liga del fixture pasa a División 2 (1 bot). Usuarios: dos en espera
    nuevos, uno antiguo, uno excluido por nombre y un pronóstico del bot."""
    from app.models import DivisionMember, Match, JornadaMatch, PredictionV2, User
    for dm in DivisionMember.query.filter_by(league_id=division['league'].id).all():
        dm.division = 2
    now = datetime.utcnow()
    since = now - timedelta(hours=1)
    w1 = make_user('espera_1')
    w2 = make_user('espera_2')
    w2.created_at = now + timedelta(minutes=1)
    old = make_user('antiguo')
    old.created_at = now - timedelta(days=180)
    User.query.filter_by(username='owner').one().created_at = now - timedelta(days=180)
    excluded = make_user('Jhon')
    m = Match(api_id=9900, phase='group', home_team='A', away_team='B',
              match_datetime=now + timedelta(days=1), status='scheduled')
    db.session.add(m)
    db.session.flush()
    jm = JornadaMatch(jornada_id=division['j2'].id, match_id=m.id, odds_1=2.0, odds_x=3.0, odds_2=3.5)
    db.session.add(jm)
    db.session.flush()
    p_new = PredictionV2(user_id=division['bot'].id, jornada_match_id=jm.id,
                         predicted_result='1', units_wagered=2)
    db.session.add(p_new)
    db.session.commit()
    return dict(division, since=since, w1=w1, w2=w2, old=old, excluded=excluded, p_new=p_new)


def test_waiting_users_filters(app, waiting):
    from app.bots import waiting_users
    got = [u.username for u in waiting_users(waiting['since'], ['Jhon'])]
    assert got == ['espera_1', 'espera_2']   # ni el antiguo, ni el excluido, ni los miembros


def test_place_waiting_users_takes_bot_slot_and_its_duel(app, waiting, monkeypatch):
    from sqlalchemy.orm import Session
    from app.bots import place_waiting_users
    from app.models import DivisionMember, Duelo, PredictionV2

    def _no_commit(self):
        raise AssertionError('place_waiting_users no debe hacer commit')
    monkeypatch.setattr(Session, 'commit', _no_commit)

    lid, bot = waiting['league'].id, waiting['bot']
    recs = place_waiting_users(waiting['since'], ['Jhon'],
                               removable_bot_prediction_ids=[waiting['p_new'].id])

    placed, not_placed = recs
    assert placed['placed'] is True and placed['username'] == 'espera_1'
    assert placed['league_id'] == lid and placed['bot_before']['user_id'] == bot.id
    # El usuario ocupa el hueco del bot: miembro, duelo de la J2 y calendario
    assert DivisionMember.query.filter_by(league_id=lid, user_id=waiting['w1'].id, is_bot=False).one()
    assert not DivisionMember.query.filter_by(league_id=lid, user_id=bot.id).first()
    d2 = Duelo.query.filter_by(jornada_id=waiting['j2'].id, player1_id=waiting['b'].id).one()
    assert d2.player2_id == waiting['w1'].id
    assert placed['duelo_ids'] and len(placed['calendar_ids']) == 3
    # El pronóstico del bot creado en esta transacción se borra y queda registrado
    assert db.session.get(PredictionV2, waiting['p_new'].id) is None
    assert [p['id'] for p in placed['dropped_bot_predictions']] == [waiting['p_new'].id]
    # No quedan bots: el segundo usuario no se coloca
    assert not_placed == {**not_placed, 'placed': False, 'username': 'espera_2'}


def test_place_waiting_users_keeps_other_bot_predictions(app, waiting):
    from app.bots import place_waiting_users
    from app.models import PredictionV2
    recs = place_waiting_users(waiting['since'], ['Jhon'])   # sin ids borrables
    assert recs[0]['placed'] and recs[0]['dropped_bot_predictions'] == []
    assert db.session.get(PredictionV2, waiting['p_new'].id) is not None


def test_displace_bot_commit_false_only_flushes(app, waiting, monkeypatch):
    from sqlalchemy.orm import Session
    from app.bots import displace_bot
    monkeypatch.setattr(Session, 'commit', lambda self: (_ for _ in ()).throw(AssertionError('commit')))
    res = displace_bot(waiting['league'].id, new_user_id=waiting['w1'].id,
                       bot_user_id=waiting['bot'].id, commit=False)
    assert res['displaced_bot_id'] == waiting['bot'].id
