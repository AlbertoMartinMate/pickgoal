"""
Borra los pronósticos "huérfanos" de bots en jornadas ya terminadas.

El botón de admin "Generar bots" (_run_bots_generate) también recorría las
jornadas finalizadas, así que entre el 17/11 y el 01/12/2026 creó 624
pronósticos para 18 bots en las jornadas 2, 4, 10 y 12, mucho después de que
se jugaran. Esos bots no tenían duelo en esas jornadas, sus pronósticos se
quedaron sin puntos (points_earned NULL) y a algunos les generaron una fila en
user_jornada_stats que solo existe por ellos.

Criterio (todos a la vez):
  - el usuario es bot;
  - la jornada está finalizada y el partido terminado;
  - points_earned es NULL;
  - el bot no tiene ningún Duelo en esa jornada.

Qué hace, en UNA transacción:
  1. Guarda una copia (JSON) de esos pronósticos y de TODAS las filas de
     user_jornada_stats de las jornadas afectadas en scripts/backups/.
  2. Borra los pronósticos.
  3. Borra la fila de user_jornada_stats de cada bot afectado que se queda sin
     pronósticos ni duelo en esa jornada. No recalcula ni toca ninguna otra
     fila: el historial de los usuarios reales se queda tal cual.

Por defecto SIMULA: hace todo, imprime el antes/después y hace rollback (la
copia de seguridad sí se escribe).
Para escribir:  venv/bin/python scripts/remove_orphan_bot_predictions.py --apply
"""
import argparse
import json
import os
import sys
from datetime import datetime, date, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

EXPECTED_TOTAL = 624
EXPECTED_JORNADA_NUMBERS = {2, 4, 10, 12}
BACKUP_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'backups')


def _row_dict(obj):
    out = {}
    for col in obj.__table__.columns:
        v = getattr(obj, col.name)
        if isinstance(v, (datetime, date)):
            v = v.isoformat()
        out[col.name] = v
    return out


def find_orphans():
    from app import db
    from app.models import PredictionV2, JornadaMatch, Jornada, Match, User, Duelo

    rows = (
        db.session.query(PredictionV2, Jornada)
        .join(JornadaMatch, JornadaMatch.id == PredictionV2.jornada_match_id)
        .join(Jornada, Jornada.id == JornadaMatch.jornada_id)
        .join(Match, Match.id == JornadaMatch.match_id)
        .join(User, User.id == PredictionV2.user_id)
        .filter(
            User.is_bot.is_(True),
            Jornada.status == 'finished',
            Match.status == 'finished',
            PredictionV2.points_earned.is_(None),
        )
        .all()
    )
    in_duel = {
        (d.jornada_id, uid)
        for d in Duelo.query.filter(Duelo.jornada_id.in_({j.id for _, j in rows} or {0})).all()
        for uid in (d.player1_id, d.player2_id)
    }
    return [(p, j) for p, j in rows if (j.id, p.user_id) not in in_duel]


def snapshot(jornadas):
    """Foto por jornada: pronósticos, filas de historial y huella de los reales."""
    from app import db
    from app.models import PredictionV2, JornadaMatch, UserJornadaStats, Duelo, User

    bot_ids = {uid for (uid,) in db.session.query(User.id).filter(User.is_bot.is_(True)).all()}
    out = {}
    for j in jornadas:
        jm_ids = [jm.id for jm in JornadaMatch.query.filter_by(jornada_id=j.id).all()]
        preds = PredictionV2.query.filter(PredictionV2.jornada_match_id.in_(jm_ids)).all()
        stats = UserJornadaStats.query.filter_by(jornada_id=j.id).all()
        real = sorted((s.user_id, round(s.points, 2), s.hits, s.duel_result)
                      for s in stats if s.user_id not in bot_ids)
        duelos = sorted((d.player1_id, d.player2_id, d.points_player1, d.points_player2,
                         d.div_points_p1, d.div_points_p2)
                        for d in Duelo.query.filter_by(jornada_id=j.id).all())
        out[j.number] = {
            'preds_total': len(preds),
            'preds_bots': sum(1 for p in preds if p.user_id in bot_ids),
            'preds_bots_sin_puntos': sum(1 for p in preds if p.user_id in bot_ids
                                         and p.points_earned is None),
            'stats_reales': len(real),
            'stats_bots': sum(1 for s in stats if s.user_id in bot_ids),
            'reales': real,      # para comparar, no se imprime entero
            'duelos': duelos,    # idem
        }
    return out


def standings_snapshot():
    """Clasificaciones de todas las divisiones + caché de DivisionMember + puntos históricos."""
    from app.models import DivisionMember, User
    from app.divisions import get_division_standings

    league_ids = sorted({dm.league_id for dm in DivisionMember.query.all()})
    return {
        'divisiones': {lid: [tuple(sorted((k, v) for k, v in r.items() if not isinstance(v, (dict, list))))
                             for r in get_division_standings(lid)] for lid in league_ids},
        'division_members': sorted((dm.league_id, dm.user_id, dm.position, dm.season_div_points,
                                    dm.season_total_points) for dm in DivisionMember.query.all()),
        'all_time': sorted((u.id, u.total_points_all_time) for u in User.query.all()),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--apply', action='store_true', help='escribe los cambios (por defecto simula)')
    args = parser.parse_args()

    from app import create_app, db
    db.create_all = lambda *a, **k: None  # no tocar el esquema al cargar la app
    app = create_app()

    with app.app_context():
        from app.models import PredictionV2, JornadaMatch, UserJornadaStats, Duelo

        orphans = find_orphans()
        jornadas = sorted({j for _, j in orphans}, key=lambda j: j.number)
        numbers = {j.number for j in jornadas}
        print(f'Pronósticos huérfanos encontrados: {len(orphans)} en jornadas {sorted(numbers)}')
        if len(orphans) != EXPECTED_TOTAL or numbers != EXPECTED_JORNADA_NUMBERS:
            sys.exit(f'ABORTO: se esperaban {EXPECTED_TOTAL} en {sorted(EXPECTED_JORNADA_NUMBERS)}; '
                     'los datos han cambiado, revisa antes de seguir.')

        # 1. Copia de seguridad
        os.makedirs(BACKUP_DIR, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')
        backup_path = os.path.join(BACKUP_DIR, f'pre_remove_orphan_bot_predictions_{stamp}.json')
        backup = {
            'created_at': stamp,
            'jornadas': [{'id': j.id, 'number': j.number} for j in jornadas],
            'predictions_v2': [_row_dict(p) for p, _ in orphans],
            'user_jornada_stats': [
                _row_dict(s) for s in UserJornadaStats.query
                .filter(UserJornadaStats.jornada_id.in_([j.id for j in jornadas])).all()
            ],
        }
        with open(backup_path, 'w') as f:
            json.dump(backup, f, ensure_ascii=False, indent=1)
        print(f'Copia: {backup_path} ({len(backup["predictions_v2"])} pronósticos, '
              f'{len(backup["user_jornada_stats"])} filas de historial)')

        before = snapshot(jornadas)
        standings_before = standings_snapshot()

        # 2. Borrar pronósticos
        affected = {(j.id, p.user_id) for p, j in orphans}
        for p, _ in orphans:
            db.session.delete(p)
        db.session.flush()

        # 3. Filas de historial que solo existían por esos pronósticos
        removed_stats = 0
        for jid, uid in sorted(affected):
            jm_ids = [jm.id for jm in JornadaMatch.query.filter_by(jornada_id=jid).all()]
            still_preds = PredictionV2.query.filter(
                PredictionV2.user_id == uid, PredictionV2.jornada_match_id.in_(jm_ids)).count()
            in_duel = Duelo.query.filter(
                Duelo.jornada_id == jid,
                db.or_(Duelo.player1_id == uid, Duelo.player2_id == uid)).count()
            if still_preds or in_duel:
                continue
            removed_stats += UserJornadaStats.query.filter_by(
                jornada_id=jid, user_id=uid).delete(synchronize_session=False)
        db.session.flush()

        after = snapshot(jornadas)
        standings_after = standings_snapshot()

        print(f'\nFilas de historial de bots borradas: {removed_stats}\n')
        hdr = f'{"Jornada":>7} | {"pronósticos":>17} | {"de bots":>13} | {"bots sin pts":>13} | ' \
              f'{"historial reales":>16} | {"historial bots":>14} | reales y duelos'
        print(hdr)
        print('-' * len(hdr))
        ok = True
        for n in sorted(before):
            b, a = before[n], after[n]
            same = b['reales'] == a['reales'] and b['duelos'] == a['duelos']
            ok &= same
            print(f'{n:>7} | {b["preds_total"]:>7} → {a["preds_total"]:<7} | '
                  f'{b["preds_bots"]:>5} → {a["preds_bots"]:<5} | '
                  f'{b["preds_bots_sin_puntos"]:>5} → {a["preds_bots_sin_puntos"]:<5} | '
                  f'{b["stats_reales"]:>6} → {a["stats_reales"]:<7} | '
                  f'{b["stats_bots"]:>5} → {a["stats_bots"]:<6} | '
                  f'{"sin cambios" if same else "¡CAMBIAN!"}')

        same_standings = standings_before == standings_after
        print(f'\nClasificaciones de {len(standings_before["divisiones"])} divisiones, posiciones '
              f'cacheadas y puntos históricos: {"sin cambios" if same_standings else "¡CAMBIAN!"}')
        ok &= same_standings

        if not ok:
            db.session.rollback()
            sys.exit('ABORTO: cambiaría el historial de usuarios reales, algún duelo o una clasificación. Rollback.')

        if args.apply:
            db.session.commit()
            print('\nAPLICADO.')
        else:
            db.session.rollback()
            print('\nSIMULACIÓN: rollback, no se ha escrito nada (solo la copia de seguridad).')


if __name__ == '__main__':
    main()
