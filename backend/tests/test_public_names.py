"""Nombres públicos: si el nombre de usuario contiene '@', en todo lo que ven los
demás se muestra solo lo anterior a la '@'. El nombre guardado y el login no
cambian; /auth/me, login y las rutas de admin siguen dando el nombre completo."""
import re
from pathlib import Path

import pytest
from flask_jwt_extended import create_access_token

from app import db
from app.names import public_name

EMAIL_NAME = 'flowzeta34@gmail.com'


@pytest.mark.parametrize('raw, shown', [
    ('flowzeta34@gmail.com', 'flowzeta34'),
    ('luca.stancapiano@vige.it', 'luca.stancapiano'),
    ('Alberto Martin', 'Alberto Martin'),
    ('Victor_87.', 'Victor_87.'),
    (' ana @x.com', 'ana'),
    ('a@b@c', 'a'),
    ('@solo-dominio.com', 'Usuario'),
    ('', ''),
    (None, None),
])
def test_public_name(raw, shown):
    assert public_name(raw) == shown


def _get(app, user, url):
    token = create_access_token(identity=str(user.id))
    resp = app.test_client().get(url, headers={'Authorization': f'Bearer {token}'})
    assert resp.status_code == 200, resp.get_data(as_text=True)
    return resp.get_json()


@pytest.fixture
def email_user(app, division):
    """Renombra a 'ana' (miembro real de la división del fixture) con un correo."""
    u = division['a']
    u.username = EMAIL_NAME
    db.session.commit()
    return u


def _no_email_anywhere(payload):
    text = repr(payload)
    assert EMAIL_NAME not in text and '@gmail.com' not in text, text


def test_user_to_dict_public_vs_self(app, email_user):
    pub = email_user.to_dict()
    assert pub['username'] == 'flowzeta34' and pub['display_name'] == 'flowzeta34'
    me = email_user.to_dict(include_email=True)
    assert me['username'] == EMAIL_NAME and me['display_name'] == 'flowzeta34'


def test_stored_name_and_login_unchanged(app, email_user):
    from app.models import User
    assert db.session.get(User, email_user.id).username == EMAIL_NAME
    data = _get(app, email_user, '/api/auth/me')['user']
    assert data['username'] == EMAIL_NAME
    assert data['display_name'] == 'flowzeta34'


def test_division_standings_and_all_divisions(app, division, email_user):
    from app.divisions import get_division_standings
    rows = get_division_standings(division['league'].id)
    assert 'flowzeta34' in [r['username'] for r in rows]
    _no_email_anywhere(rows)
    viewer = division['b']
    _no_email_anywhere(_get(app, viewer, '/api/v2/clasificacion/all-divisions'))
    _no_email_anywhere(_get(app, viewer, '/api/v2/clasificacion/division'))


def test_general_and_jornada_standings(app, division, email_user):
    viewer = division['b']
    _no_email_anywhere(_get(app, viewer, '/api/v2/clasificacion/general'))
    jid = division['j2'].id
    _no_email_anywhere(_get(app, viewer, f'/api/v2/clasificacion/jornada/{jid}'))


def test_duelo_rival_name(app, division, email_user):
    for viewer in (division['b'], division['c'], division['bot']):
        for url in ('/api/v2/duelo/current', '/api/v2/duelo/list'):
            _no_email_anywhere(_get(app, viewer, url))


def test_profile_and_mentions_lists(app, division, email_user):
    viewer = division['b']
    _no_email_anywhere(_get(app, viewer, f'/api/predictions/user/{email_user.id}'))
    users = _get(app, viewer, '/api/auth/users/for-mentions')['users']
    assert 'flowzeta34' in [u['username'] for u in users]
    _no_email_anywhere(users)


def test_mention_by_public_name_counts(app, division, email_user):
    """Al mencionar con el nombre visible (@flowzeta34) le llega la mención."""
    from datetime import datetime, timedelta, timezone
    from app.models import BoardMessage
    db.session.add(BoardMessage(user_id=division['b'].id, message='hola @flowzeta34 qué tal'))
    db.session.commit()
    since = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    data = _get(app, email_user, f'/api/board/mentions?since={since}')
    assert data['count'] == 1


def test_mentioned_users_match_public_or_full_name(app, division, email_user):
    from app.routes.board import _mentioned_users
    from app.models import User
    users = User.query.filter_by(is_bot=False).all()
    assert email_user in _mentioned_users('hola @flowzeta34', users)
    assert email_user in _mentioned_users(f'hola @{EMAIL_NAME}', users)
    assert email_user not in _mentioned_users('hola @beto', users)


# ── Frontend: el nombre propio se pinta con displayName ──────────────────────
FRONT = Path(__file__).resolve().parents[2] / 'frontend' / 'src' / 'js'


def test_frontend_own_name_uses_display_name():
    """Ningún sitio pinta el nombre propio con me.username / user.username, salvo
    las páginas de admin (que ven el nombre completo a propósito)."""
    offenders = []
    for f in FRONT.rglob('*.js'):
        if f.name in ('admin.js',):
            continue
        for i, line in enumerate(f.read_text(encoding='utf-8').splitlines(), 1):
            if re.search(r'\b(me|user)\.username\b', line):
                offenders.append(f'{f.relative_to(FRONT)}:{i}: {line.strip()}')
    assert offenders == [], '\n'.join(offenders)
