"""El hueco de división (duelos + calendario) siempre sigue a quien lo ocupa."""
from datetime import datetime, timedelta

import pytest
from flask_jwt_extended import create_access_token
from sqlalchemy import or_

from app import db
from app.models import Duelo, DueloCalendar, DivisionMember, User, Jornada


def _duelos_of(uid):
    return Duelo.query.filter(or_(Duelo.player1_id == uid, Duelo.player2_id == uid)).all()


def _calendar_of(uid):
    return DueloCalendar.query.filter(
        or_(DueloCalendar.player1_id == uid, DueloCalendar.player2_id == uid)).all()


def test_transfer_division_slot_moves_duelos_winner_and_calendar(division, make_user):
    from app.bots import transfer_division_slot
    bot, league = division['bot'], division['league']
    new = make_user('nuevo')

    result = transfer_division_slot(league.id, bot.id, new.id)
    db.session.commit()

    assert result == {'duelos': 2, 'calendar': 3}
    assert _duelos_of(bot.id) == [] and _calendar_of(bot.id) == []
    j1_duel = Duelo.query.filter_by(jornada_id=division['j1'].id, player2_id=new.id).one()
    assert j1_duel.winner_id == new.id
    assert len(_calendar_of(new.id)) == 3


def test_restore_user_inherits_bot_duelos_and_calendar(app, division, make_user):
    bot, league = division['bot'], division['league']
    admin = make_user('admin', is_admin=True)
    restored = make_user('restaurado')
    restored.current_league_id = league.id  # como los restaurados del 01/12
    db.session.commit()

    token = create_access_token(identity=str(admin.id))
    resp = app.test_client().post(
        '/api/v2/admin/divisions/restore-user',
        json={'user_id': restored.id, 'league_id': league.id, 'division': 1,
              'bot_to_remove_id': bot.id},
        headers={'Authorization': f'Bearer {token}'},
    )
    assert resp.status_code == 200, resp.get_json()
    assert resp.get_json()['transferred'] == {'duelos': 2, 'calendar': 3}
    assert len(_duelos_of(restored.id)) == 2
    assert _duelos_of(bot.id) == [] and _calendar_of(bot.id) == []

    from app.divisions import duelo_problems
    assert duelo_problems(division['j2'].id) == {}


def test_displace_bot_transfers_even_if_current_league_already_set(division, make_user):
    from app.bots import displace_bot
    bot, league = division['bot'], division['league']
    user = make_user('vuelve')
    user.current_league_id = league.id  # antes esto impedía el traspaso
    db.session.commit()

    displace_bot(league.id, new_user_id=user.id)

    assert DivisionMember.query.filter_by(league_id=league.id, user_id=user.id).one()
    assert len(_duelos_of(user.id)) == 2
    assert len(_calendar_of(user.id)) == 3
    assert _duelos_of(bot.id) == []


def test_replace_user_with_bot_transfers_calendar(division, monkeypatch):
    from app.bots import replace_user_with_bot
    # El Python local puede no tener hashlib.scrypt (LibreSSL); no es lo que se prueba
    monkeypatch.setattr('werkzeug.security.generate_password_hash', lambda *a, **k: 'x')
    ana = division['a']
    ana_id = ana.id

    [bot_id] = replace_user_with_bot(ana_id, account_deletion=True)

    assert _duelos_of(ana_id) == [] and _calendar_of(ana_id) == []
    assert len(_duelos_of(bot_id)) == 2
    assert len(_calendar_of(bot_id)) == 3


def _orphan_bot_slot(division, make_user):
    """Reproduce el bug: el usuario entra en la división pero duelos y
    calendario siguen a nombre del bot quitado."""
    bot, league = division['bot'], division['league']
    DivisionMember.query.filter_by(league_id=league.id, user_id=bot.id).delete()
    user = make_user('huerfano')
    db.session.add(DivisionMember(league_id=league.id, user_id=user.id, is_bot=False, division=1))
    db.session.commit()
    return user


def test_assign_duelos_refuses_when_member_missing_from_calendar(division, make_user):
    from app.routes.duelos import assign_duelos
    from app.divisions import DivisionConsistencyError
    user = _orphan_bot_slot(division, make_user)
    now = datetime.utcnow()
    j3 = Jornada(season_id=division['season'].id, number=3, status='upcoming',
                 date_start=now, date_end=now + timedelta(days=7))
    db.session.add(j3)
    db.session.commit()

    with pytest.raises(DivisionConsistencyError) as exc:
        assign_duelos(j3.id, division['league'].id)
    assert str(user.id) in str(exc.value)
    db.session.rollback()
    assert Duelo.query.filter_by(jornada_id=j3.id).count() == 0


def test_assign_duelos_ok_when_consistent(division):
    from app.routes.duelos import assign_duelos
    now = datetime.utcnow()
    j3 = Jornada(season_id=division['season'].id, number=3, status='upcoming',
                 date_start=now, date_end=now + timedelta(days=7))
    db.session.add(j3)
    db.session.commit()

    assign_duelos(j3.id, division['league'].id)
    assert Duelo.query.filter_by(jornada_id=j3.id).count() == 2


def test_close_refuses_when_member_has_no_duelo(division, make_user):
    from app.scheduler import _close_single_jornada
    from app.divisions import DivisionConsistencyError
    _orphan_bot_slot(division, make_user)
    j2 = division['j2']

    with pytest.raises(DivisionConsistencyError):
        _close_single_jornada(j2)
    db.session.rollback()
    assert db.session.get(Jornada, j2.id).status == 'active'


def test_close_works_when_consistent(division):
    from app.scheduler import _close_single_jornada
    j2 = division['j2']
    assert _close_single_jornada(j2) is True
    assert db.session.get(Jornada, j2.id).status == 'finished'
