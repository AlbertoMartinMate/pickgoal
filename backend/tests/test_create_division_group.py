"""Creación de un grupo de división (grupo B) y bloqueo del cierre de fase con varios grupos."""
from datetime import datetime, timedelta

import pytest
from flask_jwt_extended import create_access_token

from app import db


@pytest.fixture
def ready(app, division, make_user):
    """J2 cerrada, J3 en espera con 4 partidos y 16 bots libres en el pool."""
    from app.models import Jornada, Match, JornadaMatch
    division['j2'].status = 'finished'
    now = datetime.utcnow()
    j3 = Jornada(season_id=division['season'].id, number=3, status='upcoming',
                 date_start=now, date_end=now + timedelta(days=6))
    db.session.add(j3)
    db.session.flush()
    for i in range(4):
        m = Match(api_id=9500 + i, phase='group', home_team='A', away_team='B',
                  match_datetime=now + timedelta(days=2), status='scheduled')
        db.session.add(m)
        db.session.flush()
        db.session.add(JornadaMatch(jornada_id=j3.id, match_id=m.id, odds_1=2.0, odds_x=3.0, odds_2=3.5))
    pool = [make_user(f'pool_{i}.', is_bot=True) for i in range(16)]
    admin = make_user('admin', is_admin=True)
    db.session.commit()
    return dict(division, j3=j3, pool=pool, admin=admin)


def test_creates_group_with_only_first_jornada_data(ready):
    from app.divisions import create_division_group
    from app.models import DivisionMember, Duelo, DueloCalendar, PredictionV2, JornadaMatch

    rec = create_division_group('Grupo B', 2, 3, ready['admin'].id)
    lid = rec['league_id']

    assert DivisionMember.query.filter_by(league_id=lid, division=2, is_bot=True).count() == 16
    assert {b['user_id'] for b in rec['bots']} == {u.id for u in ready['pool']}
    # Jornadas anteriores neutras: ni duelos ni pronósticos
    assert Duelo.query.filter_by(division_league_id=lid).filter(
        Duelo.jornada_id.in_([ready['j1'].id, ready['j2'].id])).count() == 0
    assert Duelo.query.filter_by(division_league_id=lid, jornada_id=ready['j3'].id).count() == 8
    assert DueloCalendar.query.filter_by(league_id=lid).count() == 120  # vuelta completa
    jm3 = [jm.id for jm in JornadaMatch.query.filter_by(jornada_id=ready['j3'].id)]
    pool_ids = [u.id for u in ready['pool']]
    assert PredictionV2.query.filter(PredictionV2.user_id.in_(pool_ids)).count() == 16 * 4
    assert PredictionV2.query.filter(PredictionV2.user_id.in_(pool_ids),
                                     ~PredictionV2.jornada_match_id.in_(jm3)).count() == 0
    # El registro recoge todo lo creado
    assert len(rec['division_member_ids']) == 16 and len(rec['calendar_ids']) == 120
    assert len(rec['duelo_ids']) == 8 and len(rec['prediction_ids']) >= 64


def test_creation_does_not_commit_by_itself(ready):
    """Todo va en la transacción del llamante: un rollback lo deshace entero."""
    from app.divisions import create_division_group
    from app.models import League, DivisionMember, Duelo, DueloCalendar, PredictionV2

    before = (League.query.count(), DivisionMember.query.count(), Duelo.query.count(),
              DueloCalendar.query.count(), PredictionV2.query.count())
    create_division_group('Grupo B', 2, 3, ready['admin'].id)
    db.session.rollback()
    after = (League.query.count(), DivisionMember.query.count(), Duelo.query.count(),
             DueloCalendar.query.count(), PredictionV2.query.count())
    assert after == before


def test_refuses_if_previous_jornada_open(ready):
    from app.divisions import create_division_group
    ready['j2'].status = 'active'
    db.session.commit()
    with pytest.raises(ValueError, match='J2 no está cerrada'):
        create_division_group('Grupo B', 2, 3, ready['admin'].id)


def test_refuses_if_group_already_exists(ready):
    from app.divisions import create_division_group
    create_division_group('Grupo B', 2, 3, ready['admin'].id)
    db.session.commit()
    with pytest.raises(ValueError, match='Ya existe'):
        create_division_group('Grupo B', 2, 3, ready['admin'].id)


def test_fase_close_refuses_with_two_groups(app, ready):
    """Con dos ligas en División 2: process_fase_close y el botón paran con un error claro."""
    from app.divisions import create_division_group, process_fase_close, MultipleGroupsError
    from app.models import DivisionMember

    for dm in DivisionMember.query.filter_by(league_id=ready['league'].id).all():
        dm.division = 2
    create_division_group('Grupo B', 2, 3, ready['admin'].id)
    db.session.commit()

    with pytest.raises(MultipleGroupsError, match='varios grupos'):
        process_fase_close()

    token = create_access_token(identity=str(ready['admin'].id))
    resp = app.test_client().post('/api/v2/admin/close_fase',
                                  headers={'Authorization': f'Bearer {token}'})
    assert resp.status_code == 409
    assert 'División 2: 2 grupos' in resp.get_json()['error']
