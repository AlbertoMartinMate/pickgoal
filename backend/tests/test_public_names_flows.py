"""Flujos principales con un usuario de prueba cuyo nombre es un correo, con el
cliente de Flask contra SQLite en memoria (nunca producción). Las push se
capturan en lugar de enviarse."""
from datetime import datetime, timedelta, timezone

import pytest
from flask_jwt_extended import create_access_token

from app import db, bcrypt

FULL = 'prueba.correo@gmail.com'
SHOWN = 'prueba.correo'


@pytest.fixture
def pushes(monkeypatch):
    sent = []
    import app.routes.notifications as notif
    monkeypatch.setattr(notif, 'send_push_notification',
                        lambda uid, title, body, url='/': sent.append((uid, title, body)) or 1)
    return sent


@pytest.fixture
def flow(app, division, pushes):
    """'ana' pasa a llamarse con un correo y tiene contraseña conocida."""
    a = division['a']
    a.username = FULL
    a.email = 'ana@ejemplo.com'
    a.password_hash = bcrypt.generate_password_hash('secreto1').decode('utf-8')
    db.session.commit()
    client = app.test_client()

    def call(user, method, url, **kw):
        token = create_access_token(identity=str(user.id))
        resp = getattr(client, method)(url, headers={'Authorization': f'Bearer {token}'}, **kw)
        assert resp.status_code < 300, (url, resp.status_code, resp.get_data(as_text=True))
        return resp.get_json()
    return dict(division, client=client, call=call, a=a, pushes=pushes)


def _clean(payload):
    text = repr(payload)
    assert FULL not in text and '@gmail.com' not in text, text


def test_flow_login(flow):
    for ident in ('ana@ejemplo.com', FULL):
        r = flow['client'].post('/api/auth/login', json={'identifier': ident, 'password': 'secreto1'})
        assert r.status_code == 200
        user = r.get_json()['user']
        assert user['username'] == FULL and user['display_name'] == SHOWN


def test_flow_register_then_others_see_public_name(flow):
    r = flow['client'].post('/api/auth/register', json={
        'username': 'nuevo.jugador@hotmail.com', 'email': 'nuevo@ejemplo.com', 'password': 'secreto1'})
    assert r.status_code == 201
    new = r.get_json()['user']
    assert new['username'] == 'nuevo.jugador@hotmail.com' and new['display_name'] == 'nuevo.jugador'
    users = flow['call'](flow['b'], 'get', '/api/auth/users/for-mentions')['users']
    assert {'nuevo.jugador', SHOWN} <= {u['username'] for u in users}
    assert not any('@' in u['username'] for u in users)
    # y no se puede registrar otro que se vería igual
    r2 = flow['client'].post('/api/auth/register', json={
        'username': SHOWN, 'email': 'otro@ejemplo.com', 'password': 'secreto1'})
    assert r2.status_code == 409


def test_flow_clasificaciones(flow):
    viewer, jid = flow['b'], flow['j2'].id
    for url in ('/api/v2/clasificacion/division', '/api/v2/clasificacion/all-divisions',
                '/api/v2/clasificacion/general', f'/api/v2/clasificacion/jornada/{jid}'):
        data = flow['call'](viewer, 'get', url)
        _clean(data)
    rows = flow['call'](viewer, 'get', '/api/v2/clasificacion/division')['standings']
    assert SHOWN in [r['username'] for r in rows]


def test_flow_duelo(flow):
    for viewer in (flow['b'], flow['c'], flow['bot']):
        for url in ('/api/v2/duelo/current', '/api/v2/duelo/list', '/api/v2/duelo/current/detail'):
            _clean(flow['call'](viewer, 'get', url))
    # su propio rival ve el nombre corto
    seen = set()
    for viewer in (flow['b'], flow['c'], flow['bot']):
        rival = ((flow['call'](viewer, 'get', '/api/v2/duelo/current').get('duelo') or {}).get('rival') or {})
        seen.add(rival.get('username'))
    assert SHOWN in seen


def test_flow_mensajes_privados(flow):
    a, b, call, pushes = flow['a'], flow['b'], flow['call'], flow['pushes']
    call(a, 'post', f'/api/messages/{b.id}', json={'message': 'hola beto'})
    assert pushes[-1][0] == b.id and pushes[-1][1] == f'💬 Mensaje de {SHOWN}'
    call(b, 'post', f'/api/messages/{a.id}', json={'message': 'hola'})
    convs = call(b, 'get', '/api/messages/')
    _clean(convs)
    chat = call(b, 'get', f'/api/messages/{a.id}')
    _clean(chat)
    assert chat['partner']['username'] == SHOWN


def test_flow_tablon_menciones_y_push(flow):
    a, b, call, pushes = flow['a'], flow['b'], flow['call'], flow['pushes']
    # mención por el nombre visible y por el completo: las dos le llegan
    call(b, 'post', '/api/board/', json={'message': f'@{SHOWN} buen duelo'})
    assert any(uid == a.id and 'te ha mencionado' in t for uid, t, _ in pushes)
    n = len(pushes)
    call(b, 'post', '/api/board/', json={'message': f'@{FULL} otra vez'})
    assert any(uid == a.id for uid, _, _ in pushes[n:])
    # a escribe y menciona a b: el título de la push no lleva el correo
    call(a, 'post', '/api/board/', json={'message': '@beto suerte'})
    assert pushes[-1][0] == b.id and pushes[-1][1] == f'📣 {SHOWN} te ha mencionado'
    board = call(b, 'get', '/api/board/')
    authors = [m['username'] for m in board['messages']]
    assert SHOWN in authors and FULL not in authors
    since = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    assert call(a, 'get', f'/api/board/mentions?since={since}')['count'] == 2


def test_flow_notificacion_inactividad(flow, pushes):
    from app.scheduler import _push_inactivity_warning
    _push_inactivity_warning(flow['a'])
    assert pushes and pushes[-1][0] == flow['a'].id
    assert f'Hola {SHOWN},' in pushes[-1][2] and FULL not in pushes[-1][2]


# ── (d) el admin sigue viendo el nombre completo donde debe ──────────────────

@pytest.fixture
def admin(flow, make_user):
    adm = make_user('jefe', is_admin=True)
    db.session.commit()
    return adm


def test_admin_sees_full_name(flow, admin):
    call, a = flow['call'], flow['a']
    users = call(admin, 'get', '/api/auth/users')['users']
    assert FULL in [u['username'] for u in users]
    found = call(admin, 'get', '/api/v2/admin/users/search?q=prueba')
    assert FULL in repr(found)
    for path in ('toggle-mute', 'toggle-mute', 'toggle-admin', 'toggle-admin'):
        assert call(admin, 'patch', f'/api/auth/users/{a.id}/{path}')['user']['username'] == FULL


def test_non_admin_cannot_use_admin_lists(flow):
    token = create_access_token(identity=str(flow['b'].id))
    r = flow['client'].get('/api/v2/admin/users/search?q=prueba',
                           headers={'Authorization': f'Bearer {token}'})
    assert r.status_code == 403
