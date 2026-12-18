import logging
import os
from datetime import timedelta
from flask import Flask, jsonify
from flask_sqlalchemy import SQLAlchemy
from flask_migrate import Migrate
from flask_jwt_extended import JWTManager
from flask_bcrypt import Bcrypt
from flask_cors import CORS
from flask_mail import Mail
from dotenv import load_dotenv

logger = logging.getLogger(__name__)

load_dotenv()

db = SQLAlchemy()
migrate = Migrate()
jwt = JWTManager()
bcrypt = Bcrypt()
mail = Mail()


def create_app():
    app = Flask(__name__)

    app.config['SQLALCHEMY_DATABASE_URI'] = os.environ.get('DATABASE_URL', 'sqlite:///pickgoal.db')
    app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    # El pooler de Supabase cierra conexiones inactivas: comprobar cada una antes
    # de usarla y renovarlas antes de 5 min evita errores en los jobs del scheduler.
    app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {'pool_pre_ping': True, 'pool_recycle': 280}
    app.config['JWT_SECRET_KEY'] = os.environ.get('SECRET_KEY', 'dev-secret-key')
    app.config['JWT_ACCESS_TOKEN_EXPIRES'] = timedelta(days=30)
    app.config['MAIL_SERVER'] = os.environ.get('MAIL_SERVER', 'smtp.gmail.com')
    app.config['MAIL_PORT'] = int(os.environ.get('MAIL_PORT', 587))
    app.config['MAIL_USE_TLS'] = True
    app.config['MAIL_USERNAME'] = os.environ.get('MAIL_USERNAME')
    app.config['MAIL_PASSWORD'] = os.environ.get('MAIL_PASSWORD')
    app.config['MAIL_DEFAULT_SENDER'] = os.environ.get('MAIL_USERNAME')
    app.config['MAIL_TIMEOUT'] = 10  # evita que el worker se cuelgue esperando SMTP
    app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'dev-secret-key')
    app.config['SENDGRID_API_KEY'] = os.environ.get('SENDGRID_API_KEY')

    db.init_app(app)
    migrate.init_app(app, db)
    jwt.init_app(app)
    bcrypt.init_app(app)
    mail.init_app(app)

    CORS(app, resources={r"/api/*": {"origins": [
             "https://pickgoal.es",
             "https://www.pickgoal.es",
             "http://pickgoal.es",
             "http://www.pickgoal.es",
             "http://localhost:5173",
         ]}},
         supports_credentials=True)

    from app import guards  # noqa: F401 — registra la protección de usuarios reales
    from app.routes.auth import auth_bp
    from app.routes.matches import matches_bp
    from app.routes.predictions import predictions_bp
    from app.routes.leagues import leagues_bp
    from app.routes.board import board_bp
    from app.routes.home import home_bp
    from app.routes.notifications import notifications_bp
    from app.routes.jornadas import jornadas_bp
    from app.routes.duelos import duelos_bp
    from app.routes.clasificacion import clasificacion_bp
    from app.routes.admin_v2 import admin_v2_bp
    from app.routes.messages import messages_bp
    from app.routes.stats import stats_bp, achievements_bp

    app.register_blueprint(auth_bp, url_prefix='/api/auth')
    app.register_blueprint(matches_bp, url_prefix='/api/matches')
    app.register_blueprint(predictions_bp, url_prefix='/api/predictions')
    app.register_blueprint(leagues_bp, url_prefix='/api/leagues')
    app.register_blueprint(board_bp, url_prefix='/api/board')
    app.register_blueprint(home_bp, url_prefix='/api/home')
    app.register_blueprint(notifications_bp, url_prefix='/api/notifications')
    app.register_blueprint(jornadas_bp, url_prefix='/api/v2/jornada')
    app.register_blueprint(duelos_bp, url_prefix='/api/v2/duelo')
    app.register_blueprint(clasificacion_bp, url_prefix='/api/v2/clasificacion')
    app.register_blueprint(admin_v2_bp, url_prefix='/api/v2/admin')
    app.register_blueprint(messages_bp, url_prefix='/api/messages')
    app.register_blueprint(stats_bp, url_prefix='/api/v2/stats')
    app.register_blueprint(achievements_bp, url_prefix='/api/v2/achievements')

    # Lightweight ping target (cron-job.org) so Render doesn't put the service to sleep
    @app.get('/health')
    def health():
        return {'status': 'ok'}

    # Catch-all: ensures CORS headers are present even on unhandled 500s.
    # Without this, Gunicorn intercepts the exception before Flask's after_request
    # hooks run, so Flask-CORS never gets to add the headers.
    @app.errorhandler(Exception)
    def handle_unhandled_exception(e):
        from werkzeug.exceptions import HTTPException
        if isinstance(e, HTTPException):
            # 404/405/400… (abort, get_or_404, rutas inexistentes) conservan su código
            return jsonify({'error': e.name, 'detail': e.description}), e.code
        logger.exception('Unhandled exception: %s', e)
        return jsonify({'error': 'Internal server error', 'detail': str(e)}), 500

    with app.app_context():
        db.create_all()

    return app
