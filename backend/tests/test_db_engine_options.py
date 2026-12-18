"""La app comprueba las conexiones antes de usarlas y las renueva cada 280 s."""
from app import db


def test_engine_uses_pre_ping_and_recycle(app):
    assert app.config['SQLALCHEMY_ENGINE_OPTIONS'] == {'pool_pre_ping': True, 'pool_recycle': 280}
    pool = db.engine.pool
    assert pool._pre_ping is True
    assert pool._recycle == 280
