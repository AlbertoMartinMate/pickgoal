"""Orden de los partidos en Pronósticos: primero los no empezados (del más
próximo al más tardío) y al final los empezados o terminados. En "Próximos
partidos" de Inicio, el mismo orden pero sin los empezados."""
from datetime import datetime, timedelta

import pytest
from flask_jwt_extended import create_access_token

from app import db


@pytest.fixture
def add_match(app, division):
    from app.models import Competition, JornadaMatch, Match
    comps = {}
    base = datetime.utcnow().replace(microsecond=0)

    def _add(name, minutes, comp=None, status='scheduled', jm_status='scheduled'):
        if comp and comp not in comps:
            comps[comp] = Competition(code=comp[:10], name=comp)
            db.session.add(comps[comp])
            db.session.flush()
        n = Match.query.count() + 1
        m = Match(api_id=n, phase='group', home_team=name, away_team='Rival', status=status,
                  match_datetime=base + timedelta(minutes=minutes),
                  competition_id=comps[comp].id if comp else None)
        db.session.add(m)
        db.session.flush()
        db.session.add(JornadaMatch(jornada_id=division['j2'].id, match_id=m.id, status=jm_status))
        db.session.commit()
    return _add


@pytest.fixture
def order(app, division):
    def _order(path='list'):
        headers = {'Authorization': f"Bearer {create_access_token(str(division['a'].id))}"}
        data = app.test_client().get(f'/api/v2/jornada/{path}', headers=headers).get_json()
        if path == 'list':
            data = next(j for j in data['jornadas'] if j['jornada']['id'] == division['j2'].id)
        return [m['home_team'] for m in data['matches']]
    return _order


@pytest.mark.parametrize('path', ['list', 'current'])
def test_no_empezados_primero_y_empezados_al_final(add_match, order, path):
    add_match('pasado_manana', 2880)
    add_match('terminado_ayer', -1440, status='finished')
    add_match('manana', 1440)
    add_match('en_juego', -30, status='live')
    add_match('hoy', 120)
    assert order(path) == ['hoy', 'manana', 'pasado_manana', 'terminado_ayer', 'en_juego']


def test_empezado_por_hora_aunque_siga_scheduled(add_match, order):
    """La sincronización puede tardar: si ya pasó la hora, cuenta como empezado."""
    add_match('ya_es_la_hora', -1)
    add_match('futuro', 600)
    assert order() == ['futuro', 'ya_es_la_hora']


def test_empezado_por_estado_aunque_la_hora_sea_futura(add_match, order):
    add_match('adelantado', 5, status='live')
    add_match('futuro', 600)
    assert order() == ['futuro', 'adelantado']


def test_bloqueado_pero_no_empezado_sigue_arriba(add_match, order):
    """Se bloquea 30 min antes, pero no baja hasta que empieza."""
    add_match('futuro', 600)
    add_match('bloqueado', 10)
    assert order() == ['bloqueado', 'futuro']


@pytest.mark.parametrize('minutes', [600, -600])
def test_desempate_por_competicion_y_luego_id(add_match, order, minutes):
    add_match('sin_competicion', minutes)
    add_match('serie_a', minutes, comp='Serie A')
    add_match('laliga_1', minutes, comp='LaLiga')
    add_match('laliga_2', minutes, comp='LaLiga')
    assert order() == ['laliga_1', 'laliga_2', 'serie_a', 'sin_competicion']


@pytest.fixture
def home_order(app, division):
    def _order():
        headers = {'Authorization': f"Bearer {create_access_token(str(division['a'].id))}"}
        data = app.test_client().get('/api/home/summary', headers=headers).get_json()
        return [x['match']['home_team'] for x in data['upcoming_matches']]
    return _order


def test_inicio_solo_no_empezados_por_hora(add_match, home_order):
    add_match('pasado_manana', 2880)
    add_match('terminado', -1440, status='finished')
    add_match('en_juego', -30, status='live')
    add_match('ya_es_la_hora', -1)                  # aún sin sincronizar
    add_match('adelantado', 5, status='live')
    add_match('manana', 1440)
    add_match('bloqueado', 10)                      # bloqueado, pero no empezado
    assert home_order() == ['bloqueado', 'manana', 'pasado_manana']


def test_inicio_mismo_desempate_que_pronosticos(add_match, order, home_order):
    add_match('sin_competicion', 600)
    add_match('serie_a', 600, comp='Serie A')
    add_match('laliga_1', 600, comp='LaLiga')
    add_match('laliga_2', 600, comp='LaLiga')
    assert home_order() == ['laliga_1', 'laliga_2', 'serie_a', 'sin_competicion'] == order()


def test_inicio_vacio_si_todos_han_empezado(add_match, home_order):
    add_match('terminado', -1440, status='finished')
    add_match('en_juego', -30, status='live')
    assert home_order() == []


def test_inicio_mantiene_si_esta_predicho(app, division, add_match):
    from app.models import JornadaMatch, PredictionV2
    add_match('sin_predecir', 1440)
    add_match('predicho', 60)
    jm = JornadaMatch.query.order_by(JornadaMatch.id.desc()).first()
    db.session.add(PredictionV2(user_id=division['a'].id, jornada_match_id=jm.id, predicted_result='1'))
    db.session.commit()
    headers = {'Authorization': f"Bearer {create_access_token(str(division['a'].id))}"}
    data = app.test_client().get('/api/home/summary', headers=headers).get_json()
    assert [(x['match']['home_team'], x['has_prediction']) for x in data['upcoming_matches']] == [
        ('predicho', True), ('sin_predecir', False)]
