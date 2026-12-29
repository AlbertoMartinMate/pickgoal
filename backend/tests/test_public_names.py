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


# ── (a) Registro: no se puede elegir un nombre que se vería igual que otro ────

def _register(app, username, email=None):
    email = email or f'{abs(hash(username)) % 10**8}@ejemplo.com'
    return app.test_client().post('/api/auth/register', json={
        'username': username, 'email': email, 'password': 'secreto1'})


@pytest.mark.parametrize('existing, new', [
    ('flowzeta34@gmail.com', 'flowzeta34'),          # sin @ contra uno enmascarado
    ('flowzeta34', 'flowzeta34@otro.com'),           # con @ contra uno sin @
    ('luca@vige.it', 'luca@gmail.com'),              # los dos enmascarados
    ('luca@vige.it', 'luca @hotmail.com'),           # espacios antes de la @
])
def test_register_rejects_masked_collision(app, make_user, existing, new):
    make_user(existing)
    db.session.commit()
    resp = _register(app, new)
    assert resp.status_code == 409
    err = resp.get_json()['error']
    assert 'se mostraría como' in err and public_name(existing) in err
    from app.models import User
    assert User.query.filter_by(username=new).first() is None


def test_register_rejects_empty_visible_name(app):
    resp = _register(app, '@solo-dominio.com')
    assert resp.status_code == 400
    assert 'antes de la @' in resp.get_json()['error']


def test_register_exact_duplicate_keeps_old_message(app, make_user):
    make_user('martin')
    db.session.commit()
    resp = _register(app, 'martin')
    assert resp.status_code == 409
    assert resp.get_json()['error'] == 'El nombre de usuario ya está en uso'


def test_register_email_name_without_conflict_ok(app, make_user):
    make_user('flowzeta34@gmail.com')
    db.session.commit()
    resp = _register(app, 'otro@gmail.com', email='otro@gmail.com')
    assert resp.status_code == 201
    user = resp.get_json()['user']
    assert user['username'] == 'otro@gmail.com' and user['display_name'] == 'otro'


def test_existing_collisions_untouched_and_login_works(app):
    """Los nombres existentes no se tocan aunque ya chocaran, y el login sigue
    funcionando con email y con el nombre completo."""
    from app import bcrypt
    from app.models import User
    pw = bcrypt.generate_password_hash('secreto1').decode('utf-8')
    a = User(username='pepe@a.com', email='pepe@a.com', password_hash=pw)
    b = User(username='pepe', email='pepe@b.com', password_hash=pw)
    db.session.add_all([a, b])
    db.session.commit()
    client = app.test_client()
    for ident in ('pepe@a.com', 'pepe'):
        r = client.post('/api/auth/login', json={'identifier': ident, 'password': 'secreto1'})
        assert r.status_code == 200, r.get_json()
    assert {u.username for u in User.query.all()} >= {'pepe@a.com', 'pepe'}


@pytest.mark.parametrize('existing, new', [
    ('flowzeta34@gmail.com', 'Flowzeta34'),
    ('Flowzeta34', 'flowzeta34@otro.com'),
    ('LUCA@vige.it', 'luca@gmail.com'),
    ('martin', 'Martin'),                 # también sin @: solo afecta a altas nuevas
])
def test_register_collision_is_case_insensitive(app, make_user, existing, new):
    make_user(existing)
    db.session.commit()
    resp = _register(app, new)
    assert resp.status_code == 409
    assert 'ya usa otro jugador' in resp.get_json()['error']


def test_existing_case_variants_untouched(app, make_user):
    """Los nombres que ya existen y solo difieren en mayúsculas no se tocan."""
    from app.models import User
    make_user('pepa'); make_user('Pepa@x.com')
    db.session.commit()
    assert {u.username for u in User.query.all()} >= {'pepa', 'Pepa@x.com'}
