"""Mensaje de lista de espera del frontend: se basa en league_id null de
/v2/clasificacion/division (nunca en current_division ni current_league_id)."""
from flask_jwt_extended import create_access_token

from app import db


def _get_division(app, user):
    token = create_access_token(identity=str(user.id))
    resp = app.test_client().get('/api/v2/clasificacion/division',
                                 headers={'Authorization': f'Bearer {token}'})
    assert resp.status_code == 200
    return resp.get_json()


# ── (a) contrato: el frontend muestra la lista de espera con league_id null ──

def test_division_endpoint_league_id_null_without_division(app, division, make_user):
    nuevo = make_user('nuevo')
    db.session.commit()
    data = _get_division(app, nuevo)
    assert data['league_id'] is None
    assert data['standings'] == []


def test_division_endpoint_null_even_with_stale_current_league_id(app, division, make_user):
    """Como Nené, Jaime o Jhon: current_league_id apunta a una liga pero no son miembros."""
    viejo = make_user('viejo')
    viejo.current_division = 1
    viejo.current_league_id = division['league'].id
    db.session.commit()
    assert _get_division(app, viejo)['league_id'] is None


def test_division_endpoint_member_has_league_id(app, division):
    data = _get_division(app, division['a'])
    assert data['league_id'] == division['league'].id
    assert len(data['standings']) == 4
