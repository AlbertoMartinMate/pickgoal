"""El botón "Generar bots" no debe crear pronósticos en jornadas terminadas."""
from datetime import datetime, timedelta

from app import db


def _add_match(jornada, api_id):
    from app.models import Match, JornadaMatch
    m = Match(api_id=api_id, phase='group', home_team='A', away_team='B',
              match_datetime=datetime.utcnow() + timedelta(days=1), status='scheduled')
    db.session.add(m)
    db.session.flush()
    jm = JornadaMatch(jornada_id=jornada.id, match_id=m.id, odds_1=2.0, odds_x=3.0, odds_2=3.5)
    db.session.add(jm)
    db.session.commit()
    return jm


def _add_matches(jornada, base_api_id, n=4):
    # Los bots reparten 20 unidades con máx. 5 por partido: hacen falta ≥4 partidos
    return [_add_match(jornada, base_api_id + i) for i in range(n)]


def _bot_preds(jm):
    from app.models import PredictionV2
    return PredictionV2.query.filter_by(jornada_match_id=jm.id).count()


def test_generate_bot_predictions_v2_skips_finished_jornada(app, division):
    from app.bots import generate_bot_predictions_v2
    jm = _add_matches(division['j1'], 7100)[0]  # j1 está terminada
    generate_bot_predictions_v2(division['j1'].id)
    assert _bot_preds(jm) == 0


def test_generate_bot_predictions_v2_still_works_on_open_jornada(app, division):
    from app.bots import generate_bot_predictions_v2
    jm = _add_matches(division['j2'], 7200)[0]  # j2 activa
    generate_bot_predictions_v2(division['j2'].id)
    assert _bot_preds(jm) == 1  # el único bot de la división


def test_generate_button_only_touches_open_jornadas(app, division):
    from app.routes import admin_v2
    jm_finished = _add_matches(division['j1'], 7300)[0]
    jm_open = _add_matches(division['j2'], 7400)[0]

    admin_v2._bots_running = True
    admin_v2._run_bots_generate(app)

    assert _bot_preds(jm_finished) == 0
    assert _bot_preds(jm_open) == 1
    assert admin_v2._bots_running is False
