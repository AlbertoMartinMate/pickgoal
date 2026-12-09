"""
Tests contra SQLite en memoria. DATABASE_URL se fija ANTES de importar la app:
load_dotenv() no sobrescribe variables ya definidas, así que nunca se usa la
base de datos de backend/.env (producción).
"""
import os
from datetime import date, datetime, timedelta

os.environ['DATABASE_URL'] = 'sqlite://'
os.environ['SECRET_KEY'] = 'test-secret'

import pytest  # noqa: E402

from app import create_app, db  # noqa: E402


@pytest.fixture
def app():
    app = create_app()
    assert app.config['SQLALCHEMY_DATABASE_URI'] == 'sqlite://'
    app.config['TESTING'] = True
    with app.app_context():
        yield app
        db.session.remove()
        db.drop_all()


@pytest.fixture
def make_user(app):
    from app.models import User
    counter = {'n': 0}

    def _make(username=None, is_bot=False, is_admin=False):
        counter['n'] += 1
        name = username or f'user{counter["n"]}'
        u = User(username=name, email=f'{name}@example.com', password_hash='x',
                 is_bot=is_bot, is_admin=is_admin)
        db.session.add(u)
        db.session.flush()
        return u
    return _make


@pytest.fixture
def division(app, make_user):
    """Liga de división con 4 miembros (3 reales + 1 bot), calendario de la
    vuelta 1 y una jornada activa (nº 2) con sus duelos ya creados."""
    from app.models import League, DivisionMember, DueloCalendar, Duelo, Season, Jornada

    owner = make_user('owner')
    league = League(name='Division 1', created_by=owner.id)
    db.session.add(league)
    db.session.flush()

    a, b, c = make_user('ana'), make_user('beto'), make_user('carla')
    bot = make_user('bot_1.', is_bot=True)
    for u in (a, b, c, bot):
        db.session.add(DivisionMember(league_id=league.id, user_id=u.id,
                                      is_bot=u.is_bot, division=1))
        u.current_league_id = league.id

    season = Season(name='26/27', start_date=date(2026, 8, 1), end_date=date(2027, 6, 1))
    db.session.add(season)
    db.session.flush()
    now = datetime.utcnow()
    j1 = Jornada(season_id=season.id, number=1, status='finished',
                 date_start=now - timedelta(days=14), date_end=now - timedelta(days=7))
    j2 = Jornada(season_id=season.id, number=2, status='active',
                 date_start=now - timedelta(days=7), date_end=now - timedelta(days=1))
    db.session.add_all([j1, j2])
    db.session.flush()

    rounds = {1: [(a.id, b.id), (c.id, bot.id)],
              2: [(a.id, c.id), (b.id, bot.id)],
              3: [(a.id, bot.id), (b.id, c.id)]}
    for rnd, pairs in rounds.items():
        for p1, p2 in pairs:
            db.session.add(DueloCalendar(league_id=league.id, vuelta=1, round_number=rnd,
                                         player1_id=p1, player2_id=p2))
    # J1 terminada: el bot ganó a carla. J2 en curso.
    db.session.add(Duelo(jornada_id=j1.id, division_league_id=league.id,
                         player1_id=a.id, player2_id=b.id, div_points_p1=1, div_points_p2=1))
    db.session.add(Duelo(jornada_id=j1.id, division_league_id=league.id,
                         player1_id=c.id, player2_id=bot.id, points_player1=5, points_player2=9,
                         winner_id=bot.id, div_points_p1=0, div_points_p2=3))
    for p1, p2 in rounds[2]:
        db.session.add(Duelo(jornada_id=j2.id, division_league_id=league.id,
                             player1_id=p1, player2_id=p2))
    db.session.commit()
    return dict(league=league, a=a, b=b, c=c, bot=bot, j1=j1, j2=j2, season=season)
