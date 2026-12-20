"""
Deshace la creación de División 2 · Grupo B a partir del registro JSON que
deja simulate_group_b.py --apply (scripts/backups/group_b_created_*.json).

Por defecto SIMULA: lo hace todo en una transacción y al final rollback.
Con --apply --confirmar-host HOST hace un único commit.

Orden de borrado (de hijos a padre):
  1. predictions_v2   los pronósticos creados para el grupo (ids del registro)
                      y los que los bots del grupo hayan recibido después en la
                      J20 o posteriores (creados tras el commit del grupo).
                      Los anteriores al grupo (p. ej. los 10 huérfanos de
                      Victor_87. en la J20) NO se tocan.
  2. duelos           los del grupo (ids del registro)
  3. duelo_calendar   los del grupo (ids del registro)
  4. division_members los del grupo (ids del registro, todos bots)
  5. users            se restauran current_division / current_league_id de
                      los 16 bots al valor que tenían antes (registro)
  6. leagues          la liga del grupo

Se niega (no toca nada) si el estado ya no es el que dejó la creación:
  - el grupo tiene algún usuario REAL (alguien se dio de alta y ocupó un
    hueco de bot): deshacer le dejaría sin división; hay que decidirlo a mano;
  - miembros, duelos o calendario del grupo distintos de los del registro;
  - el registro coloca usuarios en espera (no soportado aquí);
  - la primera jornada del grupo ya está cerrada (habría estadísticas y
    posiciones que dependen del grupo);
  - cualquier otra fila que apunte a la liga (league_members, mensajes,
    predicciones antiguas, estadísticas, resultados de fase...).

Antes de borrar guarda en scripts/backups/ (permisos 600) una copia JSON de
todas las filas que borra o modifica.

Uso (desde backend/):
    DATABASE_URL=<base> python scripts/undo_group_b.py --registro <json>
    DATABASE_URL=<base> python scripts/undo_group_b.py --registro <json> --apply --confirmar-host <host>
"""
import argparse
import json
import os
import sys
from datetime import datetime, timezone
from urllib.parse import urlparse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

BACKUP_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'backups')


class Refuse(Exception):
    pass


def row_dict(obj):
    return {c.name: getattr(obj, c.key if hasattr(c, 'key') else c.name) for c in obj.__table__.columns}


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--registro', required=True, help='JSON group_b_created_*.json')
    p.add_argument('--apply', action='store_true')
    p.add_argument('--confirmar-host')
    args = p.parse_args()

    u = urlparse(os.environ.get('DATABASE_URL', ''))
    host = u.hostname or ''
    print(f'Base de datos: host={host!r} puerto={u.port} base={u.path.lstrip("/")!r}  '
          f'modo={"DESHACER REAL (--apply)" if args.apply else "simulación (rollback)"}')
    if args.apply and args.confirmar_host != host:
        sys.exit(f'ABORTO: con --apply hay que pasar --confirmar-host {host}')

    rec = json.load(open(args.registro))
    if rec.get('status') != 'confirmado':
        sys.exit(f'ABORTO: el registro no está confirmado (status={rec.get("status")!r})')

    from sqlalchemy.orm import Session
    real_commit = Session.commit

    def _no_commit(self):
        raise RuntimeError('commit intermedio inesperado')
    Session.commit = _no_commit

    from app import create_app, db
    db.create_all = lambda *a, **k: None
    app = create_app()

    with app.app_context():
        from sqlalchemy import text, or_
        from app.models import (League, User, DivisionMember, Duelo, DueloCalendar, PredictionV2,
                                Jornada, JornadaMatch)
        s = db.session

        def counts():
            return {m.__name__: s.query(m).count()
                    for m in (League, DivisionMember, Duelo, DueloCalendar, User, PredictionV2)}

        before = counts()
        lid = rec['league_id']
        try:
            league = s.get(League, lid)
            if league is None or league.name != rec['league_name']:
                raise Refuse(f'la liga {lid} no existe o no se llama {rec["league_name"]!r}')
            if any(w.get('placed') for w in rec.get('waiting_users', [])):
                raise Refuse('el registro colocó usuarios en espera: deshacer a mano')
            first = s.get(Jornada, rec['first_jornada']['id'])
            if first.status == 'finished':
                raise Refuse(f'la J{first.number} ya está cerrada')

            dms = DivisionMember.query.filter_by(league_id=lid).all()
            reales = [dm for dm in dms if not dm.is_bot]
            if reales:
                names = ', '.join(s.get(User, dm.user_id).username for dm in reales)
                raise Refuse(f'el grupo tiene usuarios reales ({names}): deshacer les dejaría sin división')
            if sorted(dm.id for dm in dms) != sorted(rec['division_member_ids']):
                raise Refuse('los miembros del grupo no coinciden con el registro')
            duelos = Duelo.query.filter_by(division_league_id=lid).all()
            if sorted(d.id for d in duelos) != sorted(rec['duelo_ids']):
                raise Refuse('los duelos del grupo no coinciden con el registro')
            cal = DueloCalendar.query.filter_by(league_id=lid).all()
            if sorted(c.id for c in cal) != sorted(rec['calendar_ids']):
                raise Refuse('el calendario del grupo no coincide con el registro')

            others = {
                'league_members': 'select count(*) from league_members where league_id=:l',
                'board_messages': 'select count(*) from board_messages where league_id=:l',
                'predictions': 'select count(*) from predictions where league_id=:l',
                'champion_predictions': 'select count(*) from champion_predictions where league_id=:l',
                'predictions_v2.league_id': 'select count(*) from predictions_v2 where league_id=:l',
                'user_jornada_stats': 'select count(*) from user_jornada_stats where division_league_id=:l',
                'fase_results': 'select count(*) from fase_results where league_id=:l',
                'users (no del grupo)': 'select count(*) from users where current_league_id=:l and id <> all(:b)',
            }
            bot_ids = [b['user_id'] for b in rec['bots']]
            for name, sql in others.items():
                n = s.execute(text(sql), {'l': lid, 'b': bot_ids}).scalar()
                if n:
                    raise Refuse(f'{n} fila(s) de {name} apuntan a la liga {lid}')

            # 1. pronósticos: los del registro + los recibidos por los bots del grupo después del commit
            committed_at = datetime.fromisoformat(rec['committed_at']).replace(tzinfo=None)
            later_jm = [jm.id for jm in JornadaMatch.query.join(Jornada)
                        .filter(Jornada.season_id == first.season_id, Jornada.number >= first.number)]
            preds = PredictionV2.query.filter(or_(
                PredictionV2.id.in_(rec['prediction_ids'] or [0]),
                (PredictionV2.user_id.in_(bot_ids)) & (PredictionV2.jornada_match_id.in_(later_jm or [0]))
                & (PredictionV2.created_at >= committed_at),
            )).all()
            missing = set(rec['prediction_ids']) - {pr.id for pr in preds}
            extra = [pr for pr in preds if pr.id not in set(rec['prediction_ids'])]
            kept_old = PredictionV2.query.filter(
                PredictionV2.user_id.in_(bot_ids), PredictionV2.jornada_match_id.in_(later_jm or [0]),
                PredictionV2.created_at < committed_at).count()

            bots = {b['user_id']: s.get(User, b['user_id']) for b in rec['bots']}
            backup = {
                'undone_from': os.path.basename(args.registro), 'league': row_dict(league),
                'predictions_v2': [row_dict(x) for x in preds], 'duelos': [row_dict(x) for x in duelos],
                'duelo_calendar': [row_dict(x) for x in cal], 'division_members': [row_dict(x) for x in dms],
                'users_before_restore': [{'id': b.id, 'current_division': b.current_division,
                                          'current_league_id': b.current_league_id} for b in bots.values()],
                'counts_before': before,
            }

            print('\n  Filas a borrar / restaurar:')
            print(f'    1. predictions_v2: {len(preds)} (registro {len(rec["prediction_ids"])}, '
                  f'ya no existían {len(missing)}, posteriores al grupo {len(extra)}); '
                  f'anteriores al grupo que se conservan: {kept_old}')
            for pr in preds:
                s.delete(pr)
            s.flush()
            print(f'    2. duelos: {len(duelos)}')
            for d in duelos:
                s.delete(d)
            s.flush()
            print(f'    3. duelo_calendar: {len(cal)}')
            for c in cal:
                s.delete(c)
            s.flush()
            print(f'    4. division_members: {len(dms)}')
            for dm in dms:
                s.delete(dm)
            s.flush()
            changed = 0
            for b in rec['bots']:
                bot = bots[b['user_id']]
                if (bot.current_division, bot.current_league_id) != (b['current_division'], b['current_league_id']):
                    bot.current_division = b['current_division']
                    bot.current_league_id = b['current_league_id']
                    changed += 1
            s.flush()
            print(f'    5. users (bots) restaurados: {changed} de {len(rec["bots"])}')
            s.delete(league)
            s.flush()
            print(f'    6. leagues: 1 (id={lid})')

            after = counts()
            print('\n  Conteos antes: ', '  '.join(f'{k}={v}' for k, v in before.items()))
            print('  Conteos después:', '  '.join(f'{k}={v}' for k, v in after.items()))
            cb = rec.get('counts_before') or {}
            diff = {k: after[k] - cb[k] for k in after if k in cb and after[k] != cb[k]}
            print('  Frente a los conteos previos a la creación:',
                  'idénticos' if not diff else diff)
        except Refuse as e:
            s.rollback()
            sys.exit(f'\nSE NIEGA: {e}\nNo se ha tocado nada.')
        except Exception:
            s.rollback()
            raise

        if not args.apply:
            s.rollback()
            print('\n  SIMULACIÓN: rollback hecho; no se ha tocado nada.')
            print('  Conteos tras el rollback:', '  '.join(f'{k}={v}' for k, v in counts().items()))
            return

        os.makedirs(BACKUP_DIR, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')
        path = os.path.join(BACKUP_DIR, f'group_b_undone_{stamp}.json')
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'w') as f:
            json.dump(backup, f, ensure_ascii=False, indent=1, default=str)
        print(f'\n  Copia de lo borrado: {path}')
        real_commit(s())
        print('  DESHECHO (commit hecho).')


if __name__ == '__main__':
    main()
