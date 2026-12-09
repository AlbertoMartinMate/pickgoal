"""
Repara los huecos de división de los 17 usuarios restaurados el 01/12/2026.

restore-user borró el DivisionMember del bot y creó el del usuario, pero los
Duelo y el DueloCalendar siguieron a nombre del bot. Resultado: los usuarios
restaurados no tenían duelos (J16, J17, J18), ni puntos de división, ni
resultado de duelo en el historial.

Qué hace, en UNA transacción:
  1. transfer_division_slot(bot -> usuario) en las ligas 4 y 5: todos los
     Duelo (player1/2 y winner_id) y el DueloCalendar.
  2. J16: se mantienen los puntos del duelo (el usuario hereda el resultado del
     bot, como en displace_bot). Solo se reescribe el historial de J16 de
     Constantino, cuyos puntos de J16 son suyos.
  3. J17: se recalculan SOLO los restaurados (calculate_jornada_points), así
     que su duelo usa sus propios pronósticos; los puntos del rival no se
     tocan (martin y Emanuel Barrera entraron después de J17 y conservan los
     del bot que heredaron). Después se reescriben posiciones y el historial
     de J17 de los restaurados y de los rivales que ya lo tenían.
  4. J18 (en curso): los duelos pasan a los usuarios; se recalculará al cerrar.

Por defecto SIMULA: hace todo, imprime el antes/después y hace rollback.
Para escribir:  venv/bin/python scripts/repair_restored_division_slots.py --apply
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

J16, J17, J18 = 25, 26, 27
CONSTANTINO = 75

# (liga, bot que sigue en duelos/calendario, usuario real restaurado)
# Los bots sin nombre del usuario se emparejan por total_points_offset heredado
# (= 50 % de fase_points del bot en fase 1, al céntimo).
MAPPING = [
    (5, 103, 75),   # Constant_25.  -> Constantino
    (5, 84, 70),    # Tester_28.    -> Tester
    (5, 86, 73),    # Alejandr_40.  -> Alejandro
    (5, 94, 72),    # Lara Alv_71.  -> Lara Alvarez
    (5, 62, 77),    # Ivan_32.      -> noahknox     (139.26)
    (5, 54, 78),    # Fernando_88.  -> Nekucho      (134.23)
    (5, 67, 79),    # Eduardo_29.   -> Diego        (131.71)
    (5, 59, 80),    # Marcos_71.    -> pupowol21f   (187.16)
    (4, 82, 33),    # pedras_24.    -> pedras
    (4, 87, 76),    # Ruth_32.      -> Ruth
    (4, 88, 25),    # imood736_54.  -> imood736
    (4, 90, 31),    # cesargl8_02.  -> cesargl81
    (4, 96, 91),    # flowzeta_54.  -> flowzeta34
    (4, 97, 92),    # cristian_92.  -> cristian
    (4, 98, 93),    # Charly_36.    -> Charly
    (4, 101, 99),   # droroi00_22.  -> droroi000    (calendario y J18 ya corregidos)
    (4, 102, 100),  # lorenso_98.   -> lorenso      (calendario y J18 ya corregidos)
]
# Restaurados cuyo calendario (y duelo de J18) ya se había corregido a mano
CALENDAR_ALREADY_FIXED = {75, 99, 100}
LEAGUES = sorted({lid for lid, _, _ in MAPPING})


def _res(dp_me):
    return {3: 'G', 1: 'E', 0: 'P'}.get(dp_me, '?')


def snapshot_duelos(jornada_id):
    from app.models import Duelo
    out = {}
    for d in Duelo.query.filter(Duelo.jornada_id == jornada_id,
                                Duelo.division_league_id.in_(LEAGUES)).all():
        out[d.id] = dict(league=d.division_league_id, p1=d.player1_id, p2=d.player2_id,
                         pts1=round(d.points_player1 or 0, 2), pts2=round(d.points_player2 or 0, 2),
                         dp1=d.div_points_p1 or 0, dp2=d.div_points_p2 or 0, winner=d.winner_id)
    return out


def snapshot_standings():
    from app.divisions import get_division_standings
    return {lid: {r['user_id']: r for r in get_division_standings(lid)} for lid in LEAGUES}


def check_preconditions():
    from app.models import User, DivisionMember, Duelo, DueloCalendar
    errors = []
    for lid, bot_id, uid in MAPPING:
        bot, user = User.query.get(bot_id), User.query.get(uid)
        if not bot or not bot.is_bot:
            errors.append(f'{bot_id} no es un bot')
        if not user or user.is_bot:
            errors.append(f'{uid} no es un usuario real')
        if DivisionMember.query.filter_by(user_id=bot_id).first():
            errors.append(f'el bot {bot_id} sigue siendo miembro de una división')
        if not DivisionMember.query.filter_by(league_id=lid, user_id=uid).first():
            errors.append(f'{uid} no es miembro de la liga {lid}')
        for jid in (J16, J17, J18):
            n = Duelo.query.filter(Duelo.jornada_id == jid, Duelo.division_league_id == lid,
                                   (Duelo.player1_id == uid) | (Duelo.player2_id == uid)).count()
            if n and not (uid in CALENDAR_ALREADY_FIXED and jid == J18):
                errors.append(f'{uid} ya tiene duelo en jornada {jid}')
        if uid not in CALENDAR_ALREADY_FIXED and DueloCalendar.query.filter(
                DueloCalendar.league_id == lid,
                (DueloCalendar.player1_id == uid) | (DueloCalendar.player2_id == uid)).count():
            errors.append(f'{uid} ya está en el calendario de la liga {lid}')
    return errors


def print_report(before_d, after_d, before_s, after_s, names, restored):
    print('\n=== J17: duelos de las ligas 4 y 5 que cambian ===')
    print(f"{'liga':>4} {'duelo':>5}  {'ANTES':<52} {'DESPUÉS':<52}")
    for did in sorted(after_d):
        b, a = before_d[did], after_d[did]
        if b == a:
            continue

        def fmt(x):
            return (f"{names[x['p1']][:14]} {x['pts1']:.2f} ({_res(x['dp1'])}) - "
                    f"{names[x['p2']][:14]} {x['pts2']:.2f} ({_res(x['dp2'])})")
        print(f"{a['league']:>4} {did:>5}  {fmt(b):<52} {fmt(a):<52}")

    for lid in LEAGUES:
        print(f'\n=== Clasificación liga {lid}: filas que cambian (pos, pts división, pts generales) ===')
        print(f"{'usuario':<22} {'pos':>9} {'pts div':>9} {'pts gen':>17}")
        b_rows = before_s[lid]
        for uid, a in sorted(after_s[lid].items(), key=lambda kv: kv[1]['pos']):
            b = b_rows.get(uid)
            if b and (b['pos'], b['pts_division'], b['pts_general']) == \
                    (a['pos'], a['pts_division'], a['pts_general']):
                continue
            tag = ' *' if uid in restored else ''
            bp = b['pos'] if b else '-'
            bd = b['pts_division'] if b else '-'
            bg = f"{b['pts_general']:.2f}" if b else '-'
            print(f"{(names[uid] + tag)[:22]:<22} {str(bp):>3} -> {a['pos']:<3} "
                  f"{str(bd):>3} -> {a['pts_division']:<3} {bg:>7} -> {a['pts_general']:<7.2f}")
    print('\n(* = usuario restaurado)')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--apply', action='store_true', help='escribe los cambios (por defecto simula)')
    args = ap.parse_args()

    from app import db, create_app
    db.create_all = lambda *a, **k: None  # no tocar el esquema de producción
    app = create_app()

    with app.app_context():
        from app.models import Jornada, User
        from app.bots import transfer_division_slot
        from app.scheduler import _update_division_positions
        from app.utils import calculate_jornada_points
        from app.models import Duelo, UserJornadaStats
        from app.history import build_jornada_stats, upsert_jornada_stats
        from app.divisions import duelo_problems

        session = db.session
        real_commit = session.commit

        def _no_rollback():
            raise RuntimeError('rollback interno: se aborta toda la reparación')

        # Todo en una sola transacción: los commit internos solo hacen flush.
        session.commit = session.flush
        session.rollback = _no_rollback
        try:
            errors = check_preconditions()
            if errors:
                print('Precondiciones no cumplidas, no se toca nada:')
                for e in errors:
                    print('  -', e)
                return 1

            names = {u.id: u.username for u in User.query.all()}
            restored = {uid for _, _, uid in MAPPING}
            before_d = snapshot_duelos(J17)
            before_s = snapshot_standings()

            for lid, bot_id, uid in MAPPING:
                r = transfer_division_slot(lid, bot_id, uid)
                print(f'liga {lid}: {names[bot_id]} -> {names[uid]}: '
                      f"{r['duelos']} duelos, {r['calendar']} entradas de calendario")
            session.flush()

            # J17: solo los restaurados, con sus propios pronósticos. Resuelve el
            # duelo contra los puntos ya guardados del rival.
            j17 = Jornada.query.get(J17)
            assert j17.status == 'finished', j17.status
            for uid in sorted(restored):
                calculate_jornada_points(uid, J17, commit=False)
            session.flush()
            _update_division_positions(J17)

            # Historial J17: restaurados + rivales que ya tenían fila (cambia su resultado)
            opponents = set()
            for d in Duelo.query.filter_by(jornada_id=J17).all():
                if d.player1_id in restored:
                    opponents.add(d.player2_id)
                if d.player2_id in restored:
                    opponents.add(d.player1_id)
            with_row = {uid for (uid,) in session.query(UserJornadaStats.user_id)
                        .filter_by(jornada_id=J17).all()}
            targets = restored | (opponents & with_row)
            upsert_jornada_stats([r for r in build_jornada_stats(j17) if r['user_id'] in targets])

            # J16: historial solo de Constantino (sus puntos de J16 son suyos)
            j16 = Jornada.query.get(J16)
            rows = [r for r in build_jornada_stats(j16) if r['user_id'] == CONSTANTINO]
            upsert_jornada_stats(rows)
            session.flush()

            after_d = snapshot_duelos(J17)
            after_s = snapshot_standings()
            print_report(before_d, after_d, before_s, after_s, names, restored)

            leftover = {jid: duelo_problems(jid) for jid in (J16, J17, J18)}
            leftover = {jid: {lid: p for lid, p in pr.items() if lid in LEAGUES}
                        for jid, pr in leftover.items()}
            print('\nProblemas de consistencia tras la reparación:',
                  {k: v for k, v in leftover.items() if v} or 'ninguno')
            if any(leftover.values()):
                raise RuntimeError('quedan miembros sin duelo; no se aplica')

            if args.apply:
                del session.rollback
                del session.commit
                real_commit()
                print('\nAPLICADO: cambios guardados en producción.')
            else:
                print('\nSIMULACIÓN: no se ha escrito nada (rollback). Usa --apply para guardar.')
            return 0
        finally:
            for attr in ('commit', 'rollback'):
                session.__dict__.pop(attr, None)
            session.rollback()


if __name__ == '__main__':
    sys.exit(main())
