"""
Creación de División 2 · Grupo B: simulación (por defecto) o creación real (--apply).

Decisiones del 19/12/2026:
  - J16-J19 son neutras para el grupo B: no se crean duelos ni pronósticos.
    El grupo empieza de verdad en la J20.
  - Solo se crea con la J19 cerrada.
  - Duelos de la J20 con assign_duelos, calendario completo de la vuelta 2 y
    pronósticos de los bots solo para la J20 (create_division_group).

SIMULACIÓN (por defecto)
  - Solo contra una base LOCAL (salvo --permitir-remoto: en Postgres las
    secuencias de ids avanzan aunque haya rollback).
  - Todo dentro de un SAVEPOINT; Session.commit se convierte en flush; al
    final, rollback y comprobación de conteos.
  - Muestra el balance del cierre de fase (regla simétrica) y, con
    --simular-altas N, dónde entrarían N usuarios nuevos.
  - --ignorar-j19-abierta (solo simulación): da la J19 por cerrada DENTRO del
    savepoint para poder simular antes de su cierre.

CREACIÓN REAL (--apply --confirmar-host HOST)
  - Se niega si el grupo B ya existe o si la J19 no está cerrada.
  - Una sola transacción: mientras se crea, cualquier commit intermedio
    aborta; al final, un único commit.
  - Antes del commit guarda en scripts/backups/ un registro JSON con los ids
    creados o modificados (liga, bots y su estado anterior, miembros,
    calendario, duelos, pronósticos) por si hay que deshacerlo; tras el
    commit lo marca como confirmado.

USUARIOS EN ESPERA (--colocar-espera, en simulación o con --apply)
  - Tras crear el grupo, coloca a los usuarios reales sin división registrados
    desde el 20/12/2026 (WAITING_SINCE) con la misma lógica que el registro
    (mejor puesto de bot, displace_bot): heredan el hueco del bot, con su duelo
    de la J20 y su calendario. Excluidos siempre: WAITING_EXCLUDE.
  - Los pronósticos de la J20 que se acaban de crear para el bot desplazado se
    borran (quedan en el registro). En la misma transacción que la creación.
  - --simular-espera N (solo simulación): crea N usuarios en espera ficticios.

No arranca el scheduler (no importa run.py).

Uso (desde backend/):
    DATABASE_URL=<copia local> python scripts/simulate_group_b.py [--simular-altas 18]
    DATABASE_URL=<base> python scripts/simulate_group_b.py --apply --confirmar-host <host> [--colocar-espera]
"""
import argparse
import json
import os
import sys
from datetime import datetime, timezone
from urllib.parse import urlparse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

DIVISION_NUM = 2
LAUNCH_AFTER_J = 19
FIRST_J = 20
GROUP_B_NAME = 'PickGoal División 2 Grupo B'
LOCAL_HOSTS = {'localhost', '127.0.0.1', '::1'}
# Usuarios en espera: reales sin división registrados desde esta fecha (UTC),
# salvo los excluidos a propósito (decisión del usuario, 20/12/2026).
WAITING_SINCE = datetime(2026, 12, 20)
WAITING_EXCLUDE = ('PG Admin', 'Nené', 'Jaime Gallego', 'Jhon')
BACKUP_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'backups')

SEP = '─' * 72


def banner(title):
    print(f'\n{SEP}\n  {title}\n{SEP}')


def parse_args():
    p = argparse.ArgumentParser()
    p.add_argument('--apply', action='store_true', help='crea el grupo B de verdad (una transacción)')
    p.add_argument('--confirmar-host', help='con --apply: host de la base, para no equivocarse de base')
    p.add_argument('--simular-altas', type=int, default=0,
                   help='(simulación) N altas de usuarios nuevos tras crear el grupo B')
    p.add_argument('--ignorar-j19-abierta', action='store_true',
                   help='(simulación) da la J19 por cerrada dentro del savepoint')
    p.add_argument('--colocar-espera', action='store_true',
                   help='tras crear el grupo, coloca a los usuarios en espera (ver WAITING_SINCE)')
    p.add_argument('--simular-espera', type=int, default=0,
                   help='(simulación) crea N usuarios en espera ficticios antes de colocarlos')
    p.add_argument('--permitir-remoto', action='store_true',
                   help='(simulación) permite una base no local (deja huecos en las secuencias)')
    return p.parse_args()


class UnexpectedCommit(RuntimeError):
    pass


def main():
    args = parse_args()
    url = os.environ.get('DATABASE_URL', '')
    u = urlparse(url)
    host = u.hostname or ''
    print(f'Base de datos: host={host!r} puerto={u.port} base={u.path.lstrip("/")!r}  '
          f'modo={"CREACIÓN REAL (--apply)" if args.apply else "simulación"}')

    if args.apply:
        if args.ignorar_j19_abierta or args.simular_altas or args.permitir_remoto or args.simular_espera:
            sys.exit('ABORTO: --apply no admite opciones de simulación.')
        if args.confirmar_host != host:
            sys.exit(f'ABORTO: con --apply hay que pasar --confirmar-host {host}')
    if args.simular_espera and not args.colocar_espera:
        sys.exit('ABORTO: --simular-espera necesita --colocar-espera.')
    if not args.apply and host not in LOCAL_HOSTS and not args.permitir_remoto:
        sys.exit('ABORTO: la simulación solo se ejecuta contra una base local (o --permitir-remoto).')

    from sqlalchemy.orm import Session
    real_commit = Session.commit
    if args.apply:
        def _no_commit(self):
            raise UnexpectedCommit('commit intermedio durante la creación: se aborta todo')
        Session.commit = _no_commit
    else:
        Session.commit = lambda self: self.flush()

    from app import create_app, db
    db.create_all = lambda *a, **k: None   # no tocar el esquema
    app = create_app()

    with app.app_context():
        from app.models import League, User, DivisionMember, Duelo, DueloCalendar, Jornada, PredictionV2
        from app.divisions import (create_division_group, _standings_with_tiebreaker,
                                   plan_fase_close_groups, leagues_by_division)
        from app.bots import assign_new_user_to_division, best_bot_slot, waiting_users, place_waiting_users

        def counts():
            return {
                'League': League.query.count(),
                'DivisionMember': DivisionMember.query.count(),
                'Duelo': Duelo.query.count(),
                'DueloCalendar': DueloCalendar.query.count(),
                'User': User.query.count(),
                'PredictionV2': PredictionV2.query.count(),
            }

        def leagues_summary():
            for division, lids in leagues_by_division().items():
                for lid in lids:
                    dms = DivisionMember.query.filter_by(league_id=lid).all()
                    reals, bots = sum(not d.is_bot for d in dms), sum(d.is_bot for d in dms)
                    print(f'  Liga {lid:3d}  división={division}  reales={reals:2d}  bots={bots:2d}  '
                          f'total={len(dms):2d}  {db.session.get(League, lid).name!r}')

        # ── Comprobaciones previas ──────────────────────────────────────────
        banner('ESTADO ACTUAL (ANTES)')
        j_prev = Jornada.query.filter_by(number=LAUNCH_AFTER_J).one()
        j_first = Jornada.query.filter_by(number=FIRST_J).one()
        print(f'  J{LAUNCH_AFTER_J}: estado={j_prev.status}   J{FIRST_J}: estado={j_first.status}')
        if League.query.filter_by(name=GROUP_B_NAME).first():
            sys.exit('ABORTO: el grupo B ya existe.')
        if len(leagues_by_division().get(DIVISION_NUM, [])) != 1:
            sys.exit(f'ABORTO: la División {DIVISION_NUM} no tiene exactamente un grupo.')
        if j_prev.status != 'finished' and not args.ignorar_j19_abierta:
            sys.exit(f'ABORTO: la J{LAUNCH_AFTER_J} no está cerrada.')
        leagues_summary()
        free_bots = User.query.filter_by(is_bot=True).filter(
            ~User.id.in_(db.session.query(DivisionMember.user_id))).count()
        print(f'\n  Bots libres en el pool: {free_bots}')
        before = counts()
        print('  Conteos:', '  '.join(f'{k}={v}' for k, v in before.items()))
        admin = User.query.filter_by(is_admin=True).order_by(User.id).first()
        if admin is None:
            sys.exit('ABORTO: no hay ningún usuario administrador')
        print_waiting(User, DivisionMember, waiting_users)

        def place_waiting(rec):
            res = place_waiting_users(WAITING_SINCE, WAITING_EXCLUDE,
                                      removable_bot_prediction_ids=rec['prediction_ids'])
            print_placed(res, rec['league_id'])
            return res

        if args.apply:
            run_apply(db, real_commit, create_division_group, admin, counts, before, leagues_summary,
                      Jornada, place_waiting if args.colocar_espera else None)
            return

        # ── Simulación ──────────────────────────────────────────────────────
        banner('SIMULACIÓN (SAVEPOINT + commits anulados; rollback al final)')
        sp = db.session.begin_nested()
        try:
            if j_prev.status != 'finished':
                print(f'  ⚠ J{LAUNCH_AFTER_J} abierta: se da por cerrada SOLO dentro de la simulación '
                      '(--ignorar-j19-abierta). Con --apply se exige cerrada de verdad.')
                j_prev.status = 'finished'
                db.session.flush()
            rec = create_division_group(GROUP_B_NAME, DIVISION_NUM, FIRST_J, admin.id,
                                        description='Grupo B de División 2')
            print_record(rec)

            if args.colocar_espera:
                banner('USUARIOS EN ESPERA → GRUPO B')
                for i in range(1, args.simular_espera + 1):
                    db.session.add(User(username=f'sim_espera_{i}', email=f'sim_espera_{i}@example.invalid',
                                        password_hash='x', is_bot=False))
                    db.session.flush()
                if args.simular_espera:
                    print(f'  (+{args.simular_espera} usuarios en espera ficticios: sim_espera_N)')
                place_waiting(rec)
                from app.divisions import assert_duelos_consistent
                assert_duelos_consistent(rec['first_jornada']['id'], FIRST_J)
                print(f'  Consistencia J{FIRST_J} tras colocarlos: todos los miembros tienen duelo ✓')

            banner('ESTADO DESPUÉS (dentro del savepoint)')
            leagues_summary()
            after = counts()
            print('\n  Conteos:', '  '.join(f'{k}={v}' for k, v in after.items()))
            print('  Δ:      ', '  '.join(f'{k}={after[k] - before[k]:+d}' for k in before))

            names, label = print_fase_balance(_standings_with_tiebreaker, plan_fase_close_groups,
                                              leagues_by_division)

            if args.simular_altas:
                banner(f'ALTAS SIMULADAS: {args.simular_altas} usuarios nuevos '
                       '(mejor puesto de bot en División 2)')
                for i in range(1, args.simular_altas + 1):
                    slot = best_bot_slot()
                    nu = User(username=f'sim_alta_{i}', email=f'sim_alta_{i}@example.invalid',
                              password_hash='x', is_bot=False)
                    db.session.add(nu)
                    db.session.flush()
                    res = assign_new_user_to_division(nu.id)
                    if not res or not slot:
                        print(f'  alta {i:2d}: sin hueco de bot en División 2 → quedaría sin división')
                        continue
                    print(f'  alta {i:2d}: {label[slot["league_id"]]}, puesto {slot["pos"]:2d}.º '
                          f'(bot {names.get(slot["bot_user_id"], slot["bot_user_id"])}, '
                          f'reales en el grupo antes: {slot["reals"]})')
        finally:
            sp.rollback()
            db.session.rollback()
            banner('ROLLBACK EJECUTADO')
            check = counts()
            print('  Conteos:', '  '.join(f'{k}={v}' for k, v in check.items()))
            same = check == before
            print(f'\n  Verificación: {"OK — idéntico al estado inicial" if same else "ERROR — los conteos difieren"}')
            if not same:
                sys.exit(1)


def print_record(rec):
    first = rec['first_jornada']['number']
    print(f'  [1] Liga creada: id={rec["league_id"]}  {rec["league_name"]!r}')
    print(f'  [2] Miembros (bots): {len(rec["division_member_ids"])}')
    print(f'  [3] Calendario vuelta {rec["vuelta"]}: {len(rec["calendar_ids"])} entradas '
          f'(solo se usarán las rondas {(first - 1) % 15 + 1}–15)')
    print(f'  [4] Duelos: {len(rec["duelo_ids"])}, todos de la J{first} '
          f'(J16–J{first - 1} neutras, sin duelos); consistencia J{first} ✓')
    print(f'  [5] Pronósticos nuevos: {len(rec["prediction_ids"])} (solo J{first}; '
          f'de usuarios que no son del grupo B: {len(rec["prediction_ids_other_users"])})')


def print_waiting(User, DivisionMember, waiting_users):
    print(f'\n  Usuarios en espera (reales sin división, alta desde {WAITING_SINCE:%d/%m/%Y}):')
    ws = waiting_users(WAITING_SINCE, WAITING_EXCLUDE)
    for u in ws:
        print(f'    id={u.id:<4} {u.username:<22} alta {u.created_at:%d/%m %H:%M} UTC')
    if not ws:
        print('    ninguno')
    print('  Excluidos a propósito:')
    for name in WAITING_EXCLUDE:
        u = User.query.filter_by(username=name).first()
        if not u:
            print(f'    {name:<22} ⚠ no existe con ese nombre')
            continue
        dm = DivisionMember.query.filter_by(user_id=u.id).first()
        print(f'    {name:<22} id={u.id:<4} {"con división" if dm else "sin división"}  '
              f'alta {u.created_at:%d/%m/%Y}')


def print_placed(res, group_b_id):
    if not res:
        print('  No hay usuarios en espera: no se coloca a nadie.')
    for r in res:
        if not r['placed']:
            print(f'  {r["username"]:<22} ⚠ sin hueco de bot: sigue en espera')
            continue
        where = 'Grupo B' if r['league_id'] == group_b_id else f'liga {r["league_id"]}'
        print(f'  {r["username"]:<22} → {where}, puesto {r["pos"]:2d}.º en lugar de '
              f'{r["bot_before"]["username"]}: {len(r["duelo_ids"])} duelo(s) y '
              f'{len(r["calendar_ids"])} entradas de calendario heredadas; '
              f'{len(r["dropped_bot_predictions"])} pronósticos del bot borrados')


def print_fase_balance(standings_fn, plan_fn, leagues_by_division):
    banner('BALANCE DEL CIERRE DE FASE (regla simétrica, clasificación actual)')
    lbd = leagues_by_division()
    primera_rows = standings_fn(lbd[1][0])
    seg_lids = lbd[DIVISION_NUM]
    groups = [(lid, standings_fn(lid)) for lid in seg_lids]
    plan = plan_fn(primera_rows, groups)
    names = {r['user_id']: r['username'] for rows in [primera_rows] + [g[1] for g in groups] for r in rows}
    label = {lid: f'Grupo {chr(65 + i)}' for i, lid in enumerate(seg_lids)}

    print('  Bajan de Primera (serpentina):')
    for r in plan['relegated']:
        print(f'    {r["pos"]:2d}.º {names[r["user_id"]]:<22} → División 2 · {label[r["to_league_id"]]}'
              f'{"  (bot)" if r["is_bot"] else ""}')
    print('  Suben a Primera (solo reales, máx. 2 por grupo):')
    for lid in seg_lids:
        txt = ', '.join('%s (%d.º)' % (names[x['user_id']], x['pos']) for x in plan['promoted'][lid])
        print(f'    {label[lid]}: {txt or "nadie (no hay reales)"}')
    print('  Bots eliminados de Segunda:')
    for lid in seg_lids:
        txt = ', '.join('%s (%d.º)' % (names[x['user_id']], x['pos']) for x in plan['eliminated_bots'][lid])
        print(f'    {label[lid]}: {txt or "ninguno"}')
    p = plan['primera']
    print(f'\n  {"Liga":<22} {"antes":>5} {"bajan":>6} {"suben":>6} {"llegan":>7} {"bots +":>7} '
          f'{"bots −":>7} {"después":>8}')
    print(f'  {"Primera":<22} {p["before"]:>5} {p["relegated"]:>6} {"":>6} {p["promoted_in"]:>7} '
          f'{p["bots_added"]:>7} {0:>7} {p["after"]:>8}')
    for g in plan['groups']:
        print(f'  {"División 2 · " + label[g["league_id"]]:<22} {g["before"]:>5} {"":>6} '
              f'{g["promoted"]:>6} {g["incoming"]:>7} {g["bots_added"]:>7} {g["eliminated_bots"]:>7} '
              f'{g["after"]:>8}')
    return names, label


def _write_json(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as f:
        json.dump(data, f, ensure_ascii=False, indent=1, default=str)


def run_apply(db, real_commit, create_division_group, admin, counts, before, leagues_summary, Jornada,
              place_waiting=None):
    from app.divisions import assert_duelos_consistent

    banner('CREACIÓN REAL (una sola transacción)')
    os.makedirs(BACKUP_DIR, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')
    log_path = os.path.join(BACKUP_DIR, f'group_b_created_{stamp}.json')
    rec = None
    try:
        rec = create_division_group(GROUP_B_NAME, DIVISION_NUM, FIRST_J, admin.id,
                                    description='Grupo B de División 2')
        print_record(rec)
        if place_waiting:
            banner('USUARIOS EN ESPERA → GRUPO B (misma transacción)')
            rec['waiting_users'] = place_waiting(rec)
        rec.update({'status': 'pendiente_commit', 'created_at': stamp, 'counts_before': before})
        _write_json(log_path, rec)
        print(f'  Registro de ids: {log_path}')
        real_commit(db.session())
    except Exception as e:
        db.session.rollback()
        if rec is not None:
            rec['status'] = f'rollback: {e}'
            _write_json(log_path, rec)
        sys.exit(f'ABORTO: {e}\nRollback hecho: no se ha creado nada.')

    rec['status'] = 'confirmado'
    rec['committed_at'] = datetime.now(timezone.utc).isoformat()
    _write_json(log_path, rec)

    banner('DESPUÉS DEL COMMIT')
    leagues_summary()
    after = counts()
    print('\n  Conteos:', '  '.join(f'{k}={v}' for k, v in after.items()))
    print('  Δ:      ', '  '.join(f'{k}={after[k] - before[k]:+d}' for k in before))
    j_first = db.session.get(Jornada, rec['first_jornada']['id'])
    assert_duelos_consistent(j_first.id, j_first.number)
    placed = [r for r in rec.get('waiting_users', []) if r['placed']]
    if placed:
        print(f'  Usuarios en espera colocados: {len(placed)} '
              f'({", ".join(r["username"] for r in placed)})')
    print(f'  Consistencia J{j_first.number} tras el commit: todos los miembros tienen duelo ✓')
    print(f'\n  CREADO. Registro: {log_path}')


if __name__ == '__main__':
    main()
