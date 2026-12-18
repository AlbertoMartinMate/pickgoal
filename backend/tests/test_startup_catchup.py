"""
Recuperación al arrancar (startup_catchup): simula un servicio que estuvo
dormido durante el cierre del domingo y el bloqueo de un partido.
Las sincronizaciones con football-data se sustituyen por stubs (sin red).
"""
from datetime import datetime, timedelta

import pytest

from app import db


@pytest.fixture
def no_network(monkeypatch):
    calls = []
    monkeypatch.setattr('app.scheduler.sync_stuck_matches', lambda app: calls.append('stuck'))
    monkeypatch.setattr('app.scheduler.sync_live_matches', lambda app: calls.append('live'))
    monkeypatch.setattr('app.scheduler._ensure_bot_predictions_v2', lambda app: calls.append('bots'))
    return calls


@pytest.fixture
def inactive_calls(monkeypatch):
    calls = []
    monkeypatch.setattr('app.scheduler.check_inactive_users', lambda app: calls.append('inactive'))
    return calls


def _add_locked_match(jornada, api_id=9001, minutes_ago=10):
    """Partido de la jornada que empezó hace poco: bloqueado, sin resultado aún."""
    from app.models import Match, JornadaMatch
    m = Match(api_id=api_id, phase='group', home_team='A', away_team='B',
              match_datetime=datetime.utcnow() - timedelta(minutes=minutes_ago),
              status='scheduled')
    db.session.add(m)
    db.session.flush()
    jm = JornadaMatch(jornada_id=jornada.id, match_id=m.id, odds_1=2.0, odds_x=3.0, odds_2=3.5)
    db.session.add(jm)
    db.session.commit()
    return jm


def _add_match_with_status(jornada, api_id, status, result=None, jm_status='scheduled', days_ago=2):
    from app.models import Match, JornadaMatch
    m = Match(api_id=api_id, phase='group', home_team='A', away_team='B',
              match_datetime=datetime.utcnow() - timedelta(days=days_ago),
              status=status, result_90=result)
    db.session.add(m)
    db.session.flush()
    jm = JornadaMatch(jornada_id=jornada.id, match_id=m.id, odds_1=2.0, odds_x=3.0, odds_2=3.5,
                      status=jm_status)
    db.session.add(jm)
    db.session.commit()
    return jm


@pytest.fixture
def j2_complete(division):
    """j2 vencida con todos sus partidos terminados: la recuperación debe cerrarla."""
    _add_match_with_status(division['j2'], 8001, 'finished', '1')
    _add_match_with_status(division['j2'], 8002, 'finished', 'X')
    return division


def _backdate_users(*users):
    # Los usuarios del fixture se crean "ahora": sin esto el partido se habría
    # bloqueado antes de su alta y no recibirían pronóstico aleatorio.
    for u in users:
        u.created_at = datetime.utcnow() - timedelta(days=30)
    db.session.commit()


def test_catchup_closes_overdue_jornada_and_runs_inactivity_check(
        app, division, j2_complete, no_network, inactive_calls):
    from app.scheduler import startup_catchup
    from app.models import Jornada

    j2 = division['j2']  # activa, date_end hace 1 día: el cron del domingo no corrió
    assert j2.status == 'active'

    cerradas = startup_catchup(app)

    assert cerradas == [2]
    db.session.expire_all()
    assert db.session.get(Jornada, j2.id).status == 'finished'
    assert inactive_calls == ['inactive']
    assert no_network == ['bots', 'stuck', 'live']


def test_catchup_is_idempotent(app, division, j2_complete, no_network, inactive_calls):
    from app.scheduler import startup_catchup

    assert startup_catchup(app) == [2]
    # Segundo arranque (otro despertar o un deploy): nada que cerrar, sin repetir avisos
    assert startup_catchup(app) == []
    assert inactive_calls == ['inactive']


def test_catchup_does_not_close_jornada_still_in_progress(app, division, no_network, inactive_calls):
    from app.scheduler import startup_catchup
    from app.models import Jornada

    j2 = division['j2']
    j2.date_end = datetime.utcnow() + timedelta(days=2)
    db.session.commit()

    assert startup_catchup(app) == []
    assert db.session.get(Jornada, j2.id).status == 'active'
    assert inactive_calls == []


def test_catchup_does_not_close_overdue_jornada_with_unfinished_match(
        app, division, no_network, inactive_calls):
    """Regla (1): vencida pero con un partido aplazado/sin resultado → la recuperación no la cierra."""
    from app.scheduler import startup_catchup
    from app.models import Jornada

    _add_match_with_status(division['j2'], 8101, 'finished', '1')
    _add_match_with_status(division['j2'], 8102, 'scheduled')  # aplazado (POSTPONED → scheduled)

    assert startup_catchup(app) == []
    db.session.expire_all()
    assert db.session.get(Jornada, division['j2'].id).status == 'active'
    assert inactive_calls == []


def test_catchup_does_not_close_overdue_jornada_with_live_match(app, division, no_network, inactive_calls):
    from app.scheduler import startup_catchup

    _add_match_with_status(division['j2'], 8201, 'finished', '1')
    _add_match_with_status(division['j2'], 8202, 'live')  # la sincronización no llegó a terminarlo
    assert startup_catchup(app) == []


def test_catchup_ignores_cancelled_matches(app, division, no_network, inactive_calls):
    from app.scheduler import startup_catchup

    _add_match_with_status(division['j2'], 8301, 'finished', '2')
    _add_match_with_status(division['j2'], 8302, 'scheduled', jm_status='cancelled')
    assert startup_catchup(app) == [2]


def test_sunday_cron_rule_unchanged(app, division):
    """El cron del domingo sigue cerrando la jornada vencida aunque tenga un partido sin terminar."""
    from app.scheduler import cerrar_jornada

    _add_match_with_status(division['j2'], 8401, 'finished', '1')
    _add_match_with_status(division['j2'], 8402, 'scheduled')
    assert cerrar_jornada(app) == [2]


def test_catchup_assigns_random_predictions_for_locked_matches(
        app, division, no_network, inactive_calls):
    from app.scheduler import startup_catchup
    from app.models import PredictionV2

    j2 = division['j2']
    j2.date_end = datetime.utcnow() + timedelta(days=2)  # que no se cierre: solo miramos los pronósticos
    a, b, c = division['a'], division['b'], division['c']
    _backdate_users(a, b, c)
    jm = _add_locked_match(j2)
    # ana sí había pronosticado; beto y carla no
    db.session.add(PredictionV2(user_id=a.id, jornada_match_id=jm.id,
                                predicted_result='1', units_wagered=3))
    db.session.commit()

    startup_catchup(app)

    preds = {p.user_id: p for p in PredictionV2.query.filter_by(jornada_match_id=jm.id)}
    assert set(preds) == {a.id, b.id, c.id}  # el bot no recibe aleatorio
    assert preds[a.id].is_auto is False
    assert preds[b.id].is_auto and preds[c.id].is_auto

    # Otro arranque no duplica
    startup_catchup(app)
    assert PredictionV2.query.filter_by(jornada_match_id=jm.id).count() == 3


def test_catchup_step_failure_does_not_stop_the_rest(app, division, j2_complete, monkeypatch,
                                                    inactive_calls):
    from app.scheduler import startup_catchup

    def boom(app):
        raise RuntimeError('football-data caído')

    monkeypatch.setattr('app.scheduler.sync_stuck_matches', boom)
    monkeypatch.setattr('app.scheduler.sync_live_matches', boom)
    monkeypatch.setattr('app.scheduler._ensure_bot_predictions_v2', lambda app: None)

    assert startup_catchup(app) == [2]
    assert inactive_calls == ['inactive']


def test_init_scheduler_registers_startup_catchup(app, monkeypatch):
    from app import scheduler as sched_mod
    from apscheduler.schedulers.background import BackgroundScheduler

    fresh = BackgroundScheduler()
    monkeypatch.setattr(sched_mod, 'scheduler', fresh)
    monkeypatch.setattr(fresh, 'start', lambda *a, **k: None)

    sched_mod.init_scheduler(app)

    job = fresh.get_job('startup_catchup')
    assert job is not None
    assert job.func is sched_mod.startup_catchup
    # El resto de jobs sigue registrado
    assert fresh.get_job('cerrar_jornada') is not None


def test_push_jornada_cerrada_reaches_send(app, division, monkeypatch):
    """Comprueba si el aviso de jornada cerrada llega a enviarse."""
    from app.models import PushSubscription
    from app.scheduler import _push_jornada_cerrada

    sent = []
    monkeypatch.setattr('app.routes.notifications.send_push_notification',
                        lambda uid, title, body, url='/': sent.append(uid) or 1)
    db.session.add(PushSubscription(user_id=division['a'].id, endpoint='https://x',
                                    p256dh='k', auth='a'))
    db.session.commit()

    _push_jornada_cerrada(division['j2'])
    assert sent == [division['a'].id]


def test_push_jornada_nueva_reaches_send(app, division, monkeypatch):
    from app.models import PushSubscription
    from app.scheduler import _push_jornada_nueva

    sent = []
    monkeypatch.setattr('app.routes.notifications.send_push_notification',
                        lambda uid, title, body, url='/': sent.append(uid) or 1)
    db.session.add(PushSubscription(user_id=division['b'].id, endpoint='https://y',
                                    p256dh='k', auth='a'))
    db.session.commit()

    _push_jornada_nueva(division['j2'])
    assert sent == [division['b'].id]
