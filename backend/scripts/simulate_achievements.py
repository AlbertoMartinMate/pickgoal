"""Simula (por defecto) o aplica (--apply) los logros de todos los usuarios reales.

Uso (desde backend/):
    PYTHONPATH=. venv/bin/python scripts/simulate_achievements.py           # solo lectura
    PYTHONPATH=. venv/bin/python scripts/simulate_achievements.py --apply   # escribe

La simulación no escribe nada: carga el historial, calcula y hace rollback.
"""
import sys

from app import db
db.create_all = lambda *a, **k: None  # noqa: E305 — nunca crear tablas desde un script
from app import create_app  # noqa: E402


def main(apply=False):
    app = create_app()
    with app.app_context():
        from app.achievements import (HistoryData, compute_user, rank_points, CATALOG,
                                      CATALOG_BY_SLUG, TIER_LABELS, check_all_achievements)

        data = HistoryData()
        jn = {jid: data.jornadas[jid].number for jid in data.jornadas}
        print(f'Jornadas finalizadas: J{min(jn.values())}–J{max(jn.values())} · '
              f'fases cerradas: {sorted(data.closed_fases)} · usuarios reales con historial: {len(data.rows_by_user)}')
        print()

        results = []
        for uid in data.rows_by_user:
            earned, prog = compute_user(uid, data)
            results.append((rank_points(earned), data.real_users[uid].username, earned, prog))
        results.sort(key=lambda r: (-r[0], r[1].lower()))

        print(f'{"Usuario":<24}{"Pts":>5}{"J":>4}  {"Racha":>6}  {"7+/8+/10":>9}  {"1º/2º/3º":>9}  {"FaseAct":>9}  Logros')
        for pts, name, earned, prog in results:
            n_j = len(data.rows_by_user[[k for k, u in data.real_users.items() if u.username == name][0]])
            rc = prog['jornada_rank_counts']
            logros = ', '.join(
                f'{CATALOG_BY_SLUG[s]["name"]} ({TIER_LABELS[CATALOG_BY_SLUG[s]["tier"]][0]}'
                f'{"×" + str(v["count"]) if v["count"] > 1 else ""})'
                for s, v in sorted(earned.items(), key=lambda kv: CATALOG_BY_SLUG[kv[0]]['sort_order'])
            ) or '—'
            print(f'{name[:23]:<24}{pts:>5}{n_j:>4}  {prog["duel_streak_best"]:>6}  '
                  f'{prog["jornadas_7plus"]:>3}/{prog["jornadas_8plus"]}/{prog["jornadas_10"]:<3}  '
                  f'{rc[1]:>3}/{rc[2]}/{rc[3]:<3}  {prog["current_fase_points"]:>9.2f}  {logros}')

        print()
        print('Reparto por logro:')
        for a in CATALOG:
            who = [name for _, name, earned, _ in results if a['slug'] in earned]
            print(f'  {a["name"]:<38}{TIER_LABELS[a["tier"]]:<12}{len(who):>3}  {", ".join(who)}')

        print()
        print('Récords de jornada (cronológico):')
        for uid, ev in data.record_events().items():
            name = data.real_users[uid].username
            for jid, p in ev['record']:
                print(f'  récord  J{jn[jid]:<3}{p:>7.2f}  {name}')
        top = sorted(data.rows, key=lambda r: -r.points)[:5]
        print('Top 5 actual de puntos en una jornada:',
              ', '.join(f'{data.real_users[r.user_id].username} J{jn[r.jornada_id]} {r.points}' for r in top))

        print()
        print('Status actual (total_points_all_time) frente al nuevo (puntos de rango), todos los usuarios reales:')
        from app.models import get_user_status, STATUSES
        from app.achievements import rank_status, RANK_STATUSES
        pts_by_uid = {uid: 0 for uid in data.real_users}
        for uid in data.rows_by_user:
            pts_by_uid[uid] = rank_points(compute_user(uid, data)[0])
        old_names = [n for _, n, _ in STATUSES]
        new_names = [n for _, n in RANK_STATUSES]
        rows = []
        for uid, u in data.real_users.items():
            old = get_user_status(u.total_points_all_time or 0)['name']
            new = rank_status(pts_by_uid[uid])['name']
            # Comparación por posición relativa en su escala (0 = más bajo, 1 = más alto)
            o = old_names.index(old) / (len(old_names) - 1)
            n = new_names.index(new) / (len(new_names) - 1)
            flag = 'BAJA' if n < o else ('sube' if n > o else '=')
            rows.append((pts_by_uid[uid], u.username, u.total_points_all_time or 0, old, new, flag))
        rows.sort(key=lambda r: (-r[0], -r[2], r[1].lower()))
        print(f'  {"Usuario":<24}{"Pts totales":>12}  {"Actual":<12}{"Pts rango":>10}  {"Nuevo":<12}')
        for pts, name, tot, old, new, flag in rows:
            print(f'  {name[:23]:<24}{tot:>12}  {old:<12}{pts:>10}  {new:<12}{flag}')

        if apply:
            new = check_all_achievements(commit=True)
            print(f'\nAPLICADO: {sum(len(v) for v in new.values())} logros nuevos para {len(new)} usuarios')
        else:
            db.session.rollback()
            print('\nSimulación: no se ha escrito nada.')


if __name__ == '__main__':
    main(apply='--apply' in sys.argv)
