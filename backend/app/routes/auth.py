import logging
import os
import re
from flask import Blueprint, request, jsonify
from flask_jwt_extended import (create_access_token, jwt_required,
                                 get_jwt_identity)
from app.names import public_name, has_visible_part, public_name_owner
from itsdangerous import URLSafeTimedSerializer, SignatureExpired, BadSignature
from flask import current_app
from app import db, bcrypt
from app.models import User, Prediction, LeagueMember, ChampionPrediction, PushSubscription
from sqlalchemy import func

logger = logging.getLogger(__name__)

auth_bp = Blueprint('auth', __name__)


def get_serializer():
    return URLSafeTimedSerializer(current_app.config['SECRET_KEY'])


@auth_bp.route('/register', methods=['POST'])
def register():
    data = request.get_json()
    username = data.get('username', '').strip()
    email = data.get('email', '').strip().lower()
    password = data.get('password', '')
    country = data.get('country', '').strip()

    if not username or not email or not password:
        return jsonify({'error': 'Faltan campos obligatorios'}), 400
    if not re.match(r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$', email):
        return jsonify({'error': 'Formato de email inválido'}), 400
    if len(password) < 6:
        return jsonify({'error': 'La contraseña debe tener al menos 6 caracteres'}), 400
    if User.query.filter_by(username=username).first():
        return jsonify({'error': 'El nombre de usuario ya está en uso'}), 409
    # Si el nombre es un correo, los demás solo ven lo anterior a la @:
    # no puede verse igual que el de otro usuario (los existentes no se tocan).
    if not has_visible_part(username):
        return jsonify({'error': 'El nombre de usuario debe tener algo antes de la @'}), 400
    if public_name_owner(username, (n for (n,) in db.session.query(User.username))):
        return jsonify({'error': f'Ese nombre se mostraría como «{public_name(username)}», '
                                 'que ya usa otro jugador. Elige otro nombre.'}), 409
    if User.query.filter_by(email=email).first():
        return jsonify({'error': 'El email ya está registrado'}), 409

    pw_hash = bcrypt.generate_password_hash(password).decode('utf-8')
    user = User(username=username, email=email, password_hash=pw_hash, country=country)
    db.session.add(user)
    db.session.commit()

    # Auto-assign new user to the highest division with bots, displacing one
    try:
        from app.bots import assign_new_user_to_division
        assign_new_user_to_division(user.id)
    except Exception as e:
        logger.warning('No se pudo asignar división al usuario %d: %s', user.id, e)

    token = create_access_token(identity=str(user.id))
    return jsonify({'token': token, 'user': user.to_dict(include_email=True)}), 201


@auth_bp.route('/login', methods=['POST'])
def login():
    data = request.get_json()
    identifier = data.get('identifier', '').strip()
    password = data.get('password', '')

    user = User.query.filter(
        (User.email == identifier.lower()) | (User.username == identifier)
    ).first()

    if not user or not bcrypt.check_password_hash(user.password_hash, password):
        return jsonify({'error': 'Credenciales incorrectas'}), 401

    token = create_access_token(identity=str(user.id))
    return jsonify({'token': token, 'user': user.to_dict(include_email=True)}), 200


@auth_bp.route('/me', methods=['GET'])
@jwt_required()
def me():
    user_id = int(get_jwt_identity())
    user = User.query.get_or_404(user_id)
    return jsonify({'user': user.to_dict(include_email=True)}), 200


@auth_bp.route('/forgot-password', methods=['POST'])
def forgot_password():
    data = request.get_json()
    email = data.get('email', '').strip().lower()
    user = User.query.filter_by(email=email).first()
    # Siempre devolvemos 200 para no revelar si el email existe
    if user:
        if not current_app.config.get('SENDGRID_API_KEY'):
            logger.error('Email no configurado: falta SENDGRID_API_KEY en las variables de entorno')
            return jsonify({'error': 'El sistema de email no está configurado. Contacta con el administrador.'}), 500

        s = get_serializer()
        token = s.dumps(email, salt='recover-key')
        reset_url = f"{os.environ.get('FRONTEND_URL', 'https://pickgoal.es')}/#/reset-password?token={token}"

        try:
            import sendgrid
            from sendgrid.helpers.mail import Mail as SGMail

            sg = sendgrid.SendGridAPIClient(api_key=current_app.config.get('SENDGRID_API_KEY'))
            message = SGMail(
                from_email='noreply@pickgoal.es',
                to_emails=email,
                subject='Recupera tu contraseña — PickGoal',
                html_content=f'''
                <h2>Recupera tu contraseña</h2>
                <p>Haz clic en el enlace para restablecer tu contraseña:</p>
                <a href="{reset_url}">Restablecer contraseña</a>
                <p>El enlace expira en 1 hora.</p>
                <p>Si no solicitaste esto, ignora este email.</p>
                '''
            )
            response = sg.send(message)
            logger.info('Email de recuperación enviado a %s — status %s', email, response.status_code)
        except Exception as e:
            logger.error('Error enviando email de recuperación a %s: %s', email, e, exc_info=True)
            return jsonify({'error': 'No se pudo enviar el email. Inténtalo de nuevo más tarde.'}), 500
    return jsonify({'message': 'Si el email existe, recibirás un enlace de recuperación'}), 200


@auth_bp.route('/reset-password', methods=['POST'])
def reset_password():
    data = request.get_json()
    token = data.get('token', '')
    new_password = data.get('password', '')

    if len(new_password) < 6:
        return jsonify({'error': 'La contraseña debe tener al menos 6 caracteres'}), 400

    s = get_serializer()
    try:
        email = s.loads(token, salt='recover-key', max_age=3600)
    except SignatureExpired:
        return jsonify({'error': 'El enlace ha expirado'}), 400
    except BadSignature:
        return jsonify({'error': 'Token inválido'}), 400

    user = User.query.filter_by(email=email).first()
    if not user:
        return jsonify({'error': 'Usuario no encontrado'}), 404

    user.password_hash = bcrypt.generate_password_hash(new_password).decode('utf-8')
    db.session.commit()
    return jsonify({'message': 'Contraseña actualizada correctamente'}), 200


@auth_bp.route('/ranking', methods=['GET'])
def ranking():
    from app.models import Match
    league_id = request.args.get('league_id', type=int)

    if league_id is not None:
        member_ids = [
            m.user_id for m in LeagueMember.query.filter_by(league_id=league_id).all()
        ]
        users = User.query.filter(User.id.in_(member_ids)).all()
    else:
        users = User.query.all()

    finished_match_ids = set(
        row[0] for row in db.session.query(Match.id).filter_by(status='finished').all()
    )
    matches_played = len(finished_match_ids)

    ranking_data = []
    for u in users:
        pred_q = Prediction.query.filter_by(user_id=u.id)
        champ_q = ChampionPrediction.query.filter_by(user_id=u.id)
        if league_id is not None:
            pred_q = pred_q.filter_by(league_id=league_id)
            champ_q = champ_q.filter_by(league_id=league_id)

        preds = pred_q.all()
        champ = champ_q.first()

        total_points = sum(p.total_points for p in preds) + (champ.points_earned if champ else 0)
        correct_results = sum(1 for p in preds if p.pts_result > 0)
        exact_scores = sum(1 for p in preds if p.pts_score > 0)
        predictions_made = sum(1 for p in preds if p.match_id in finished_match_ids)

        ranking_data.append({
            **u.to_dict(),
            'total_points': total_points,
            'correct_results': correct_results,
            'exact_scores': exact_scores,
            'predictions_made': predictions_made,
            'matches_played': matches_played,
        })

    ranking_data.sort(key=lambda x: x['total_points'], reverse=True)
    for i, entry in enumerate(ranking_data):
        entry['position'] = i + 1
    return jsonify({'ranking': ranking_data}), 200


@auth_bp.route('/users/for-mentions', methods=['GET'])
@jwt_required()
def users_for_mentions():
    users = User.query.filter_by(is_bot=False).order_by(User.username).all()
    return jsonify({'users': [{'id': u.id, 'username': public_name(u.username)} for u in users]}), 200


@auth_bp.route('/users', methods=['GET'])
@jwt_required()
def list_users():
    user_id = int(get_jwt_identity())
    admin = User.query.get_or_404(user_id)
    if not admin.is_admin:
        return jsonify({'error': 'Sin permisos'}), 403
    users = User.query.all()
    return jsonify({'users': [u.to_dict(include_email=True) for u in users]}), 200


@auth_bp.route('/account', methods=['DELETE'])
@jwt_required()
def delete_account():
    user_id = int(get_jwt_identity())
    user = User.query.get(user_id)
    if not user or user.is_bot:
        return jsonify({'error': 'No autorizado'}), 403

    try:
        from app.bots import replace_user_with_bot
        replace_user_with_bot(user_id, account_deletion=True)
        _purge_user(user_id)
    except Exception as e:
        logger.error('Error cerrando cuenta de usuario %d: %s', user_id, e)
        db.session.rollback()
        return jsonify({'error': 'Error al cerrar la cuenta'}), 500

    return jsonify({'message': 'Cuenta cerrada'}), 200


def _purge_user(user_id):
    """Delete remaining user data after replace_user_with_bot() has run."""
    LeagueMember.query.filter_by(user_id=user_id).delete()
    Prediction.query.filter_by(user_id=user_id).delete()
    ChampionPrediction.query.filter_by(user_id=user_id).delete()
    PushSubscription.query.filter_by(user_id=user_id).delete()

    # Reassign leagues created by this user to admin (FK is NOT NULL)
    from app.models import League
    admin = User.query.filter_by(is_admin=True).first()
    if admin:
        League.query.filter_by(created_by=user_id).update({'created_by': admin.id})

    user = db.session.get(User, user_id)
    if user:
        db.session.delete(user)
    db.session.commit()
    logger.info('Cuenta de usuario %d eliminada', user_id)


@auth_bp.route('/users/<int:uid>/toggle-admin', methods=['PATCH'])
@jwt_required()
def toggle_admin(uid):
    user_id = int(get_jwt_identity())
    admin = User.query.get_or_404(user_id)
    if not admin.is_admin:
        return jsonify({'error': 'Sin permisos'}), 403
    target = User.query.get_or_404(uid)
    target.is_admin = not target.is_admin
    db.session.commit()
    return jsonify({'user': target.to_dict(include_email=True)}), 200


@auth_bp.route('/users/<int:uid>/toggle-mute', methods=['PATCH'])
@jwt_required()
def toggle_mute(uid):
    user_id = int(get_jwt_identity())
    admin = User.query.get_or_404(user_id)
    if not admin.is_admin:
        return jsonify({'error': 'Sin permisos'}), 403
    target = User.query.get_or_404(uid)
    target.is_muted = not target.is_muted
    db.session.commit()
    return jsonify({'user': target.to_dict(include_email=True)}), 200


@auth_bp.route('/me/email', methods=['PATCH'])
@jwt_required()
def update_email():
    user_id = int(get_jwt_identity())
    user = User.query.get_or_404(user_id)
    data = request.get_json()
    new_email = data.get('email', '').strip().lower()

    if not new_email:
        return jsonify({'error': 'El email no puede estar vacío'}), 400
    if not re.match(r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$', new_email):
        return jsonify({'error': 'Formato de email inválido'}), 400
    if User.query.filter(User.email == new_email, User.id != user_id).first():
        return jsonify({'error': 'El email ya está en uso'}), 409

    user.email = new_email
    db.session.commit()
    return jsonify({'user': user.to_dict(include_email=True)}), 200
