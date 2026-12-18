"""
Simulación de creación de División 2 Grupo B.

GARANTÍA: nunca llama a db.session.commit(). Toda la escritura ocurre dentro
de un SAVEPOINT que se deshace en el bloque finally. La base de datos queda
exactamente como estaba antes de ejecutar este script.

Uso (desde backend/):
    python scripts/simulate_group_b.py

Requiere las variables de entorno habituales del backend (DATABASE_URL, etc.).
Muestra el estado ANTES y DESPUÉS (dentro de la transacción) y luego hace ROLLBACK.
"""
import os
import sys
import random

# ---------------------------------------------------------------------------
# Bootstrap — añade el directorio backend/ al path
# ---------------------------------------------------------------------------
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import create_app, db
from app.models import (
    League, User, DivisionMember, Duelo, DueloCalendar, Jornada,
)
from app.divisions import ROTATION_JORNADAS

app = create_app()

# ---------------------------------------------------------------------------
# Parámetros — ajusta si cambias la jornada de lanzamiento
# ---------------------------------------------------------------------------
DIVISION_NUM   = 2
LEAGUE_SIZE    = 16
VUELTA         = 2                 # Fase 2 = vuelta 2
FASE2_FIRST_J  = 16               # J16 = round 1 de vuelta 2
LAUNCH_JORNADA = 19               # última jornada ya cerrada/en curso al crear el grupo

SEP = "─" * 68


def banner(title: str) -> None:
    print(f"\n{SEP}\n  {title}\n{SEP}")


# ---------------------------------------------------------------------------
# Réplica exacta del algoritmo de duelos.py para mantener coherencia
# ---------------------------------------------------------------------------
def _round_robin_schedule(player_ids: list) -> list:
    """Circle method: returns N-1 rounds of (p1, p2) pairs."""
    players = list(player_ids)
    if len(players) % 2 == 1:
        players.append(None)
    n = len(players)
    fixed = players[0]
    rotating = players[1:]
    rounds = []
    for _ in range(n - 1):
        pairs = [(fixed, rotating[-1])]
        half = (n - 2) // 2
        for i in range(half):
            pairs.append((rotating[i], rotating[n - 3 - i]))
        rounds.append(pairs)
        rotating = [rotating[-1]] + rotating[:-1]
    return rounds


def _print_league_summary(label: str) -> None:
    print(f"\n{'':4}{label}")
    rows = (
        db.session.query(
            DivisionMember.league_id,
            League.name,
            db.func.count(DivisionMember.id).label("total"),
            db.func.sum(
                db.case((DivisionMember.is_bot == False, 1), else_=0)  # noqa: E712
            ).label("reals"),
            db.func.sum(
                db.case((DivisionMember.is_bot == True, 1), else_=0)   # noqa: E712
            ).label("bots"),
        )
        .join(League, League.id == DivisionMember.league_id)
        .group_by(DivisionMember.league_id, League.name)
        .order_by(DivisionMember.league_id)
        .all()
    )
    for r in rows:
        div_rows = (
            db.session.query(DivisionMember.division)
            .filter_by(league_id=r.league_id)
            .distinct()
            .all()
        )
        divs = sorted({d[0] for d in div_rows})
        print(
            f"  Liga {r.league_id:4d}  div={divs}  "
            f"reals={r.reals:2d}  bots={r.bots:2d}  total={r.total:2d}  "
            f"'{r.name}'"
        )


with app.app_context():

    # -----------------------------------------------------------------------
    banner("ESTADO ACTUAL (ANTES)")
    # -----------------------------------------------------------------------

    _print_league_summary("Ligas con DivisionMember")

    # Bots libres (sin ningún DivisionMember)
    in_any = {uid for (uid,) in db.session.query(DivisionMember.user_id).all()}
    free_bots = (
        User.query.filter_by(is_bot=True)
        .filter(~User.id.in_(in_any or {0}))
        .order_by(User.id)
        .all()
    )
    bots_to_create = max(0, LEAGUE_SIZE - len(free_bots))

    # Jornadas de Fase 2 ya jugadas / en curso
    past_jornadas = (
        Jornada.query
        .filter(Jornada.number >= FASE2_FIRST_J, Jornada.number <= LAUNCH_JORNADA)
        .order_by(Jornada.number)
        .all()
    )
    rounds_done = len(past_jornadas)   # normalmente 4 (J16-J19)
    rounds_left = (ROTATION_JORNADAS - rounds_done)  # normalmente 11 (J20-J30)

    print(f"\n  Bots libres en el pool :  {len(free_bots)}")
    print(f"  Bots nuevos a crear    :  {bots_to_create}")
    print(f"  Jornada de lanzamiento :  J{LAUNCH_JORNADA}")
    print(f"  Rondas vuelta-2 pasadas:  {rounds_done} (J{FASE2_FIRST_J}–J{LAUNCH_JORNADA})")
    print(f"  Rondas vuelta-2 futuras:  {rounds_left} (J{LAUNCH_JORNADA+1}–J{FASE2_FIRST_J + ROTATION_JORNADAS - 1})")
    print(f"  Duelos phantom a crear :  {rounds_done * (LEAGUE_SIZE // 2)}")
    print(f"  DueloCalendar a crear  :  {rounds_left * (LEAGUE_SIZE // 2)}")

    # Duelos y calendario actuales (para verificar que el rollback funciona)
    duelos_before     = Duelo.query.count()
    calendar_before   = DueloCalendar.query.count()
    dm_before         = DivisionMember.query.count()
    leagues_before    = db.session.query(DivisionMember.league_id).distinct().count()
    print(f"\n  Totales actuales → ligas={leagues_before}  DivisionMembers={dm_before}  "
          f"Duelos={duelos_before}  DueloCalendar={calendar_before}")

    # -----------------------------------------------------------------------
    banner("SIMULACIÓN (SAVEPOINT — siempre ROLLBACK al final)")
    print("  *** Nada de lo siguiente persiste en la base de datos ***\n")
    # -----------------------------------------------------------------------

    sp = db.session.begin_nested()   # SAVEPOINT

    try:
        admin = User.query.filter_by(is_admin=True).first()
        if admin is None:
            raise RuntimeError("No se encontró ningún usuario administrador.")

        # -------------------------------------------------------------------
        # 1. Crear la Liga Grupo B
        # -------------------------------------------------------------------
        group_b = League(
            name="PickGoal División 2 Grupo B",
            description="Grupo B de División 2",
            created_by=admin.id,
            is_public=False,
            is_official=True,
        )
        db.session.add(group_b)
        db.session.flush()
        new_lid = group_b.id
        print(f"  [1] Liga creada: id={new_lid}  '{group_b.name}'")

        # -------------------------------------------------------------------
        # 2. Obtener / crear 16 bots
        # -------------------------------------------------------------------
        from werkzeug.security import generate_password_hash

        in_any_now = {uid for (uid,) in db.session.query(DivisionMember.user_id).all()}
        free_now = (
            User.query.filter_by(is_bot=True)
            .filter(~User.id.in_(in_any_now or {0}))
            .order_by(User.id)
            .limit(LEAGUE_SIZE)
            .all()
        )
        new_bots: list = []
        while len(free_now) + len(new_bots) < LEAGUE_SIZE:
            import string
            suffix = "".join(random.choices(string.digits, k=4))
            name = f"Bot_{suffix}."
            while User.query.filter_by(username=name).first():
                suffix = "".join(random.choices(string.digits, k=4))
                name = f"Bot_{suffix}."
            bot = User(
                username=name,
                email=f"{name.lower().rstrip('.')}@bots.pickgoal.es",
                password_hash=generate_password_hash(os.urandom(24).hex()),
                is_bot=True,
            )
            db.session.add(bot)
            db.session.flush()
            new_bots.append(bot)

        bots_for_b = list(free_now) + new_bots
        print(f"  [2] Bots del pool: {len(free_now)}  |  Bots creados inline: {len(new_bots)}")

        # -------------------------------------------------------------------
        # 3. Crear DivisionMembers
        # -------------------------------------------------------------------
        for bot in bots_for_b:
            db.session.add(DivisionMember(
                league_id=new_lid,
                user_id=bot.id,
                is_bot=True,
                division=DIVISION_NUM,
                season_div_points=0,
                season_total_points=0.0,
                points_offset=0,
                total_points_offset=0.0,
            ))
            bot.current_division = DIVISION_NUM
            bot.current_league_id = new_lid
        db.session.flush()
        print(f"  [3] DivisionMembers creados: {LEAGUE_SIZE} (todos bots, division={DIVISION_NUM})")

        # -------------------------------------------------------------------
        # 4. Generar calendario completo de vuelta 2 (round-robin reproducible)
        #    Usamos semilla fija para que la simulación sea reproducible.
        # -------------------------------------------------------------------
        bot_ids = [b.id for b in bots_for_b]
        rng = random.Random(42)       # semilla fija → salida reproducible
        shuffled_ids = list(bot_ids)
        rng.shuffle(shuffled_ids)
        all_rounds = _round_robin_schedule(shuffled_ids)   # 15 rondas

        # -------------------------------------------------------------------
        # 4a. Duelos "phantom" para rondas 1-N (J16-J{LAUNCH_JORNADA})
        #     Todos 0-0: representan que el grupo no existía / todos bots.
        # -------------------------------------------------------------------
        phantom_count = 0
        for round_idx, pairs in enumerate(all_rounds[:rounds_done]):
            jornada_num = FASE2_FIRST_J + round_idx
            jornada = next(
                (j for j in past_jornadas if j.number == jornada_num), None
            )
            if jornada is None:
                print(f"  AVISO: no se encontró Jornada número {jornada_num} en la BD")
                continue
            for p1, p2 in pairs:
                if p1 is None or p2 is None:
                    continue   # bye — no debería ocurrir con 16 jugadores
                db.session.add(Duelo(
                    jornada_id=jornada.id,
                    division_league_id=new_lid,
                    player1_id=p1,
                    player2_id=p2,
                    points_player1=0.0,
                    points_player2=0.0,
                    winner_id=None,
                    div_points_p1=0,
                    div_points_p2=0,
                ))
                phantom_count += 1
        db.session.flush()
        print(f"  [4a] Duelos phantom J{FASE2_FIRST_J}–J{LAUNCH_JORNADA}: {phantom_count}")

        # -------------------------------------------------------------------
        # 4b. DueloCalendar para rondas futuras (round_number 5-15 → J20-J30)
        # -------------------------------------------------------------------
        calendar_count = 0
        for round_idx, pairs in enumerate(all_rounds[rounds_done:], start=rounds_done):
            round_number = round_idx + 1
            for p1, p2 in pairs:
                if p1 is None:
                    p1, p2 = p2, None
                db.session.add(DueloCalendar(
                    league_id=new_lid,
                    vuelta=VUELTA,
                    round_number=round_number,
                    player1_id=p1,
                    player2_id=p2,
                ))
                calendar_count += 1
        db.session.flush()
        print(f"  [4b] DueloCalendar vuelta {VUELTA} rounds {rounds_done+1}–15: {calendar_count}")

        # -------------------------------------------------------------------
        # Estado DESPUÉS (dentro del SAVEPOINT, antes del rollback)
        # -------------------------------------------------------------------
        banner("ESTADO DESPUÉS (dentro del SAVEPOINT)")

        _print_league_summary("Ligas con DivisionMember")

        duelos_after   = Duelo.query.count()
        calendar_after = DueloCalendar.query.count()
        dm_after       = DivisionMember.query.count()
        leagues_after  = db.session.query(DivisionMember.league_id).distinct().count()
        print(f"\n  Totales → ligas={leagues_after}  DivisionMembers={dm_after}  "
              f"Duelos={duelos_after}  DueloCalendar={calendar_after}")
        print(f"\n  Δ ligas           : +{leagues_after - leagues_before}")
        print(f"  Δ DivisionMembers : +{dm_after - dm_before}")
        print(f"  Δ Duelos          : +{duelos_after - duelos_before}  ({phantom_count} phantom 0-0)")
        print(f"  Δ DueloCalendar   : +{calendar_after - calendar_before}")

        # Muestra los primeros 3 emparejamientos del calendario futuro
        sample = (
            DueloCalendar.query
            .filter_by(league_id=new_lid)
            .order_by(DueloCalendar.round_number)
            .limit(3)
            .all()
        )
        print(f"\n  Muestra DueloCalendar Grupo B (3 primeras entradas):")
        for e in sample:
            u1 = db.session.get(User, e.player1_id)
            u2 = db.session.get(User, e.player2_id) if e.player2_id else None
            print(
                f"    vuelta={e.vuelta}  round={e.round_number:2d}  "
                f"{u1.username if u1 else '?':20s} vs "
                f"{u2.username if u2 else 'BYE':20s}"
            )

        # Equidad: puntos acumulados por todos los miembros del grupo
        all_div_pts = [
            dm.season_div_points
            for dm in DivisionMember.query.filter_by(league_id=new_lid).all()
        ]
        print(f"\n  Equidad de partida:")
        print(f"    season_div_points de los {LEAGUE_SIZE} miembros: "
              f"min={min(all_div_pts)}  max={max(all_div_pts)}  "
              f"(todos iguales = {len(set(all_div_pts)) == 1})")

    finally:
        sp.rollback()   # ← SIEMPRE se ejecuta, haya error o no
        banner("ROLLBACK EJECUTADO — ningún cambio persiste")
        duelos_check   = Duelo.query.count()
        calendar_check = DueloCalendar.query.count()
        dm_check       = DivisionMember.query.count()
        leagues_check  = db.session.query(DivisionMember.league_id).distinct().count()
        print(f"  ligas={leagues_check}  DivisionMembers={dm_check}  "
              f"Duelos={duelos_check}  DueloCalendar={calendar_check}")
        ok = (
            leagues_check  == leagues_before
            and dm_check   == dm_before
            and duelos_check == duelos_before
            and calendar_check == calendar_before
        )
        print(f"\n  Verificación rollback: {'OK — idéntico al estado inicial' if ok else 'ERROR — los contadores difieren'}")
