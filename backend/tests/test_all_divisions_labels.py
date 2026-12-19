"""Etiquetas de /clasificacion/all-divisions: el grupo B sale como "División 2 · Grupo B"."""
from flask_jwt_extended import create_access_token

from app import db


def _add_league(make_user, name, division, n_bots=2):
    from app.models import League, DivisionMember
    owner = make_user(f'owner_{name}')
    lg = League(name=name, created_by=owner.id)
    db.session.add(lg)
    db.session.flush()
    for i in range(n_bots):
        b = make_user(f'{name}_bot{i}', is_bot=True)
        db.session.add(DivisionMember(league_id=lg.id, user_id=b.id, is_bot=True, division=division))
    db.session.commit()
    return lg


def _get(app, user_id):
    client = app.test_client()
    token = create_access_token(identity=str(user_id))
    resp = client.get('/api/v2/clasificacion/all-divisions', headers={'Authorization': f'Bearer {token}'})
    assert resp.status_code == 200
    return resp.get_json()['divisions']


def test_labels_with_two_groups_in_division_2(app, make_user):
    primera = _add_league(make_user, 'Primera', 1)
    seg_a = _add_league(make_user, 'SegundaA', 2)
    seg_b = _add_league(make_user, 'SegundaB', 2)
    divs = _get(app, make_user('lector').id)

    assert [(d['league_id'], d['division_number'], d['group_code'], d['label']) for d in divs] == [
        (primera.id, 1, None, 'División 1'),
        (seg_a.id, 2, 'A', 'División 2 · Grupo A'),
        (seg_b.id, 2, 'B', 'División 2 · Grupo B'),
    ]


def test_single_group_division_has_no_group_label(app, make_user):
    _add_league(make_user, 'Primera', 1)
    _add_league(make_user, 'Segunda', 2)
    divs = _get(app, make_user('lector').id)
    assert [d['label'] for d in divs] == ['División 1', 'División 2']
    assert all(d['group_code'] is None for d in divs)
