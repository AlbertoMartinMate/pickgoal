"""
Logros y Sala de Trofeos.

Fuentes: user_jornada_stats (una fila por usuario y jornada cerrada) y
fase_results (clasificación final de cada división al cerrar fase). No se lee
la tabla duelos, que se vacía en cada cierre de fase.

Reglas generales:
- Solo usuarios reales (User.is_bot = False). Los bots no reciben logros ni
  cuentan en las clasificaciones de jornada ni en los récords, igual que en la
  clasificación de jornada de la app.
- Los pronósticos automáticos (is_auto) cuentan: ya están dentro de los puntos
  y aciertos de user_jornada_stats.
- check_achievements recalcula todo desde cero y luego fusiona con lo guardado:
  nunca duplica (uq_user_achievement), nunca quita un logro ni baja un contador.

El catálogo vive aquí (tier y puntos de rango incluidos); la tabla achievements
es un espejo que sync_catalog mantiene al día.
"""
import logging
from collections import defaultdict
from datetime import datetime, timezone

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Catálogo
# ---------------------------------------------------------------------------

TIER_POINTS = {'challenger': 15, 'master': 30, 'grand_slam': 50}
TIER_LABELS = {'challenger': 'Challenger', 'master': 'Master', 'grand_slam': 'Grand Slam'}

ITEMS = [
    ('trofeos', 'Sala de Trofeos'),
    ('duelos', 'Rachas de duelos'),
    ('jornada', 'Rendimiento por jornada'),
    ('records', 'Récords y puntos'),
]

# slug, item, tier, nombre, descripción, umbral, repetible
_CATALOG = [
    # Ítem 1 — Sala de Trofeos (acumulativo, con contador)
    ('campeon_temporada_d1', 'trofeos', 'grand_slam', 'Campeón de Primera', 'Gana la temporada en División 1', None, True),
    ('subcampeon_temporada_d1', 'trofeos', 'master', 'Subcampeón de Primera', 'Termina 2º la temporada en División 1', None, True),
    ('tercero_temporada_d1', 'trofeos', 'challenger', 'Podio de Primera', 'Termina 3º la temporada en División 1', None, True),
    ('campeon_fase_d1', 'trofeos', 'master', 'Campeón de fase en Primera', 'Gana una fase en División 1', None, True),
    ('campeon_temporada_d2', 'trofeos', 'master', 'Campeón de Segunda', 'Gana la temporada en División 2', None, True),
    ('subcampeon_temporada_d2', 'trofeos', 'challenger', 'Subcampeón de Segunda', 'Termina 2º la temporada en División 2', None, True),
    ('campeon_temporada_d3', 'trofeos', 'challenger', 'Campeón de Tercera', 'Gana la temporada en División 3', None, True),
    ('campeon_fase_d2', 'trofeos', 'challenger', 'Campeón de fase en Segunda', 'Gana una fase en División 2', None, True),
    # Ítem 2 — Rachas de duelos
    ('racha_duelos_3', 'duelos', 'challenger', 'En racha', 'Gana 3 duelos seguidos', 3, False),
    ('racha_duelos_5', 'duelos', 'master', 'Imparable', 'Gana 5 duelos seguidos', 5, False),
    ('racha_duelos_10', 'duelos', 'grand_slam', 'Invencible', 'Gana 10 duelos seguidos', 10, False),
    # Ítem 3 — Rendimiento por jornada
    ('aciertos_7_x5', 'jornada', 'challenger', 'Buen ojo', '7 o más aciertos en 5 jornadas', 5, False),
    ('aciertos_8_x3', 'jornada', 'master', 'Ojo de halcón', '8 o más aciertos en 3 jornadas', 3, False),
    ('pleno_10', 'jornada', 'grand_slam', 'Pleno', 'Acierta los 10 partidos de una jornada', 1, False),
    ('jornada_1_x1', 'jornada', 'challenger', 'Ganador de jornada', 'Termina 1º en una jornada', 1, False),
    ('jornada_1_x3', 'jornada', 'master', 'Rey de la jornada', 'Termina 1º en 3 jornadas', 3, False),
    ('jornada_2_x5', 'jornada', 'challenger', 'Siempre ahí', 'Termina 2º en 5 jornadas', 5, False),
    ('jornada_3_x10', 'jornada', 'challenger', 'Fijo en el podio', 'Termina 3º en 10 jornadas', 10, False),
    # Ítem 4 — Récords y puntos
    ('record_top3', 'records', 'challenger', 'Top 3 histórico', 'Entra en el top 3 histórico de puntos en una jornada', None, False),
    ('record_jornada', 'records', 'master', 'Plusmarquista', 'Bate el récord histórico de puntos en una jornada', None, False),
    ('fase_300', 'records', 'challenger', 'Fase de 300', 'Más de 300 puntos en una fase', 300, False),
    ('fase_450', 'records', 'master', 'Fase de 450', 'Más de 450 puntos en una fase', 450, False),
    ('temporada_550', 'records', 'master', 'Temporada de 550', 'Más de 550 puntos generales en una temporada', 550, False),
    ('temporada_800', 'records', 'grand_slam', 'Temporada de 800', 'Más de 800 puntos generales en una temporada', 800, False),
]

PLENO_SLUG = 'pleno_{}'
_PLENO = [
    (PLENO_SLUG.format(item), item, 'grand_slam', f'Pleno PickGoal · {label}',
     f'Consigue todos los logros de {label}', None, False)
    for item, label in ITEMS
]

# Ojo: 'pleno_10' (10/10 aciertos) es un logro normal; los Pleno PickGoal son los de _PLENO.
_PLENO_SLUGS = {p[0] for p in _PLENO}
CATALOG = []
for _i, (_slug, _item, _tier, _name, _desc, _thr, _rep) in enumerate(_CATALOG + _PLENO):
    CATALOG.append({
        'slug': _slug, 'item': _item, 'tier': _tier, 'name': _name, 'description': _desc,
        'threshold': _thr, 'is_repeatable': _rep, 'points': TIER_POINTS[_tier],
        'is_pleno': _slug in _PLENO_SLUGS, 'sort_order': _i,
    })
CATALOG_BY_SLUG = {a['slug']: a for a in CATALOG}

# (división, posición) -> slug, para clasificaciones finales
SEASON_TROPHIES = {
    (1, 1): 'campeon_temporada_d1', (1, 2): 'subcampeon_temporada_d1', (1, 3): 'tercero_temporada_d1',
    (2, 1): 'campeon_temporada_d2', (2, 2): 'subcampeon_temporada_d2',
    (3, 1): 'campeon_temporada_d3',
}
FASE_TROPHIES = {(1, 1): 'campeon_fase_d1', (2, 1): 'campeon_fase_d2'}

STREAK_TIERS = [(3, 'racha_duelos_3'), (5, 'racha_duelos_5'), (10, 'racha_duelos_10')]
HITS_TIERS = [(7, 5, 'aciertos_7_x5'), (8, 3, 'aciertos_8_x3'), (10, 1, 'pleno_10')]  # (aciertos, jornadas, slug)
RANK_TIERS = [(1, 1, 'jornada_1_x1'), (1, 3, 'jornada_1_x3'), (2, 5, 'jornada_2_x5'), (3, 10, 'jornada_3_x10')]
FASE_POINT_TIERS = [(300, 'fase_300'), (450, 'fase_450')]
SEASON_POINT_TIERS = [(550, 'temporada_550'), (800, 'temporada_800')]

# Status por puntos de rango (aprobado 17/12/2026)
RANK_STATUSES = [
    (0, 'Rookie'),
    (15, 'Aficionado'),
    (60, 'Semi-pro'),
    (150, 'Pro'),
    (400, 'Leyenda'),
]


# ---------------------------------------------------------------------------
# Carga de datos
# ---------------------------------------------------------------------------

class HistoryData:
    """Todo lo necesario para calcular logros, cargado una vez."""

    def __init__(self):
        from app import db
        from app.models import User, Jornada, UserJornadaStats, FaseResult, Season, DivisionMember

        self.real_users = {u.id: u for u in User.query.filter_by(is_bot=False).all()}
        self.jornadas = {
            j.id: j for j in Jornada.query.filter_by(status='finished').all()
        }
        # Orden cronológico: temporada, número
        self.jornada_order = sorted(self.jornadas, key=lambda jid: (self.jornadas[jid].season_id,
                                                                     self.jornadas[jid].number))
        self.rows = [
            r for r in UserJornadaStats.query.all()
            if r.user_id in self.real_users and not r.is_bot and r.jornada_id in self.jornadas
        ]
        self.rows_by_user = defaultdict(list)
        self.rows_by_jornada = defaultdict(list)
        for r in self.rows:
            self.rows_by_user[r.user_id].append(r)
            self.rows_by_jornada[r.jornada_id].append(r)
        pos = {jid: i for i, jid in enumerate(self.jornada_order)}
        for lst in self.rows_by_user.values():
            lst.sort(key=lambda r: pos[r.jornada_id])

        self.fase_results = FaseResult.query.all()
        self.seasons = {s.id: s for s in Season.query.all()}
        # fases cerradas por temporada: {(season_id, fase): last_jornada_number}
        self.closed_fases = {}
        for fr in self.fase_results:
            self.closed_fases[(fr.season_id, fr.fase)] = fr.last_jornada_number

        # Carry-over general vigente (total_points_offset) de los usuarios reales
        self.current_offset = defaultdict(float)
        for dm in DivisionMember.query.filter(DivisionMember.user_id.in_(list(self.real_users) or [0])).all():
            self.current_offset[dm.user_id] += dm.total_points_offset or 0.0

        self._jornada_ranks = None
        self._record_events = None

    def jornada_date(self, jornada_id):
        j = self.jornadas.get(jornada_id)
        return j.date_end if j else None

    def jornada_by_number(self, season_id, number):
        for j in self.jornadas.values():
            if j.season_id == season_id and j.number == number:
                return j
        return None

    def jornada_ranks(self):
        """{jornada_id: {user_id: posición}} entre usuarios reales, empates comparten puesto."""
        if self._jornada_ranks is None:
            self._jornada_ranks = {}
            for jid, rows in self.rows_by_jornada.items():
                ranks = {}
                ordered = sorted(rows, key=lambda r: -r.points)
                for r in ordered:
                    ranks[r.user_id] = 1 + sum(1 for o in ordered if o.points > r.points)
                self._jornada_ranks[jid] = ranks
        return self._jornada_ranks

    def record_events(self):
        """
        Repaso cronológico de los récords de jornada (usuarios reales). Tras
        cada jornada, una puntuación nueva entra en el top 3 histórico si hay
        menos de 3 puntuaciones estrictamente mayores, y es récord si no hay
        ninguna mayor (los empates comparten). Devuelve
        {user_id: {'top3': [(jornada_id, pts)], 'record': [(jornada_id, pts)]}}.
        """
        if self._record_events is None:
            events = defaultdict(lambda: {'top3': [], 'record': []})
            seen = []  # puntuaciones de jornadas anteriores
            for jid in self.jornada_order:
                new = [(r.user_id, r.points) for r in self.rows_by_jornada.get(jid, []) if r.points > 0]
                pool = seen + [p for _, p in new]
                for uid, pts in new:
                    higher = sum(1 for p in pool if p > pts)
                    if higher < 3:
                        events[uid]['top3'].append((jid, pts))
                    if higher == 0:
                        events[uid]['record'].append((jid, pts))
                seen = pool
            self._record_events = events
        return self._record_events


# ---------------------------------------------------------------------------
# Cálculo puro
# ---------------------------------------------------------------------------

def _earn(out, slug, when, context=None, count=1):
    out[slug] = {'count': count, 'earned_at': when, 'last_earned_at': when, 'context': context}


def _when_nth(dates, n):
    """Fecha en la que se alcanza la n-ésima ocurrencia (dates en orden)."""
    return dates[n - 1] if len(dates) >= n else None


def compute_user(user_id, data):
    """
    Logros calculados desde cero para un usuario.
    Devuelve (earned, progress):
      earned:   {slug: {count, earned_at, last_earned_at, context}}
      progress: métricas para barras de progreso y para /stats.
    """
    earned = {}
    rows = data.rows_by_user.get(user_id, [])

    # --- Ítem 1: trofeos ---------------------------------------------------
    trophy_hits = defaultdict(list)  # slug -> [(fecha, contexto)]
    for fr in data.fase_results:
        if fr.user_id != user_id or fr.is_bot:
            continue
        j = data.jornada_by_number(fr.season_id, fr.last_jornada_number)
        when = j.date_end if j else fr.created_at
        slug = FASE_TROPHIES.get((fr.division, fr.position))
        if slug:
            trophy_hits[slug].append((when, {'season_id': fr.season_id, 'fase': fr.fase}))
    for slug, pos_ctx in _season_final_positions(user_id, data):
        trophy_hits[slug].append(pos_ctx)
    for slug, hits in trophy_hits.items():
        hits.sort(key=lambda h: h[0])
        earned[slug] = {
            'count': len(hits), 'earned_at': hits[0][0], 'last_earned_at': hits[-1][0],
            'context': [c for _, c in hits],
        }

    # --- Ítem 2: rachas de duelos -----------------------------------------
    # Secuencia continua de jornadas (no se reinicia al cerrar fase ni
    # temporada). W suma; D, L y jornada sin resultado (NULL) rompen; el
    # descanso (B) ni suma ni rompe. Una jornada sin fila del usuario (p. ej.
    # fuera de división) también rompe. NULL rompe porque en la fase 1 se
    # perdieron los resultados de 11 de las 15 jornadas (el cierre de fase
    # borró los Duelo antes de que existiera el historial): solo cuentan
    # victorias consecutivas constatadas.
    by_jornada = {r.jornada_id: r for r in rows}
    sequence = []
    if rows:
        first = data.jornada_order.index(rows[0].jornada_id)
        sequence = [by_jornada.get(jid) for jid in data.jornada_order[first:]]
    streak = best = 0
    for r in sequence:
        if r is None:
            streak = 0
        elif r.duel_result == 'W':
            streak += 1
            best = max(best, streak)
            for target, slug in STREAK_TIERS:
                if streak == target and slug not in earned:
                    _earn(earned, slug, data.jornada_date(r.jornada_id), {'jornada_id': r.jornada_id})
        elif r.duel_result != 'B':
            streak = 0
    # Balance: en una fase cerrada mandan los G/E/P oficiales de fase_results
    # (en la fase 1 faltan resultados por jornada); el resto, por jornada. La
    # racha sigue usando solo resultados verificados jornada a jornada.
    official_fases = {(fr.season_id, fr.fase): fr for fr in data.fase_results
                      if fr.user_id == user_id and not fr.is_bot}
    duels = {'W': 0, 'D': 0, 'L': 0}
    for fr in official_fases.values():
        duels['W'] += fr.g
        duels['D'] += fr.e
        duels['L'] += fr.p
    for r in rows:
        if (r.season_id, r.fase) not in official_fases and r.duel_result in duels:
            duels[r.duel_result] += 1

    # --- Ítem 3: rendimiento por jornada -----------------------------------
    hit_dates = {t: [] for t, _, _ in HITS_TIERS}
    for r in rows:
        for t in hit_dates:
            if r.hits >= t:
                hit_dates[t].append(data.jornada_date(r.jornada_id))
    for t, n, slug in HITS_TIERS:
        when = _when_nth(hit_dates[t], n)
        if when:
            _earn(earned, slug, when, {'jornadas': len(hit_dates[t])})

    ranks = data.jornada_ranks()
    rank_dates = {1: [], 2: [], 3: []}
    for r in rows:
        pos = ranks.get(r.jornada_id, {}).get(user_id)
        if pos in rank_dates:
            rank_dates[pos].append(data.jornada_date(r.jornada_id))
    for pos, n, slug in RANK_TIERS:
        when = _when_nth(rank_dates[pos], n)
        if when:
            _earn(earned, slug, when, {'veces': len(rank_dates[pos])})

    # --- Ítem 4: récords y puntos -----------------------------------------
    ev = data.record_events().get(user_id, {'top3': [], 'record': []})
    for key, slug in (('top3', 'record_top3'), ('record', 'record_jornada')):
        if ev[key]:
            first = ev[key][0]
            _earn(earned, slug, data.jornada_date(first[0]),
                  [{'jornada_id': jid, 'points': pts} for jid, pts in ev[key]])

    # Puntos de fase y de temporada: solo al cierre (fase_results / temporada
    # 'finished'). El acumulado de la fase en curso es solo progreso.
    fase_totals, season_awards, current_fase, current_general = _points_by_fase_and_season(user_id, rows, data)
    for target, slug in FASE_POINT_TIERS:
        closed = sorted((v for v in fase_totals.values() if v['closed'] and v['points'] > target),
                        key=lambda v: (v['season_id'], v['fase']))
        if closed:
            _earn(earned, slug, closed[0]['closed_at'],
                  {'season_id': closed[0]['season_id'], 'fase': closed[0]['fase']})
    for target, slug in SEASON_POINT_TIERS:
        done = sorted((a for a in season_awards if a['points'] > target), key=lambda a: a['season_id'])
        if done:
            _earn(earned, slug, done[0]['closed_at'], {'season_id': done[0]['season_id']})
    # --- Pleno PickGoal por ítem ------------------------------------------
    for item, _ in ITEMS:
        members = [a['slug'] for a in CATALOG if a['item'] == item and not a['is_pleno']]
        if all(s in earned for s in members):
            when = max(earned[s]['earned_at'] for s in members)
            _earn(earned, PLENO_SLUG.format(item), when)

    progress = {
        'duel_streak_current': streak,
        'duel_streak_best': best,
        'duels': duels,
        'jornadas_7plus': len(hit_dates[7]),
        'jornadas_8plus': len(hit_dates[8]),
        'jornadas_10': len(hit_dates[10]),
        'jornada_rank_counts': {pos: len(d) for pos, d in rank_dates.items()},
        'current_fase_points': round(current_fase, 2),
        'current_season_points': round(current_general, 2),
        'fase_totals': fase_totals,
    }
    return earned, progress


def _season_final_positions(user_id, data):
    """
    Trofeos de temporada: solo para temporadas con status 'finished'. La
    clasificación final de cada división es la de su última fase, ordenada por
    puntos generales (fase_points ya incluye el carry-over de fases anteriores).
    """
    out = []
    for sid, season in data.seasons.items():
        if season.status != 'finished':
            continue
        fases = [f for (s, f) in data.closed_fases if s == sid]
        if not fases:
            continue
        last = max(fases)
        by_div = defaultdict(list)
        for fr in data.fase_results:
            if fr.season_id == sid and fr.fase == last:
                by_div[fr.division].append(fr)
        for div, frs in by_div.items():
            frs.sort(key=lambda fr: -fr.fase_points)
            for pos, fr in enumerate(frs, 1):
                slug = SEASON_TROPHIES.get((div, pos))
                if slug and fr.user_id == user_id and not fr.is_bot:
                    j = data.jornada_by_number(sid, fr.last_jornada_number)
                    out.append((slug, (j.date_end if j else fr.created_at, {'season_id': sid, 'position': pos})))
    return out


def _points_by_fase_and_season(user_id, rows, data):
    """
    Devuelve (fases, season_awards, current_fase_points, current_general).

    - fases: {'season-fase': {..., points, closed, closed_at}}. En una fase
      cerrada manda fase_results (puntos, división, puesto y G/E/P oficiales
      del cierre); en la fase en curso, la suma de user_jornada_stats.
    - season_awards: una entrada por temporada 'finished' en la que el usuario
      está en la clasificación de la última fase: sus puntos generales finales
      (fase_points de la última fase ya incluye el carry-over del 50%).
    - current_fase_points: acumulado de la fase en curso (barra de progreso).
    - current_general: puntos generales actuales de la temporada en curso
      (offset de su división + fase en curso), para la barra de progreso.
    """
    mine = {(fr.season_id, fr.fase): fr for fr in data.fase_results
            if fr.user_id == user_id and not fr.is_bot}
    official = {k: fr.fase_points for k, fr in mine.items()}

    def _closed_at(season_id, fase):
        j = data.jornada_by_number(season_id, data.closed_fases[(season_id, fase)])
        return j.date_end if j else None

    fases = {}
    for r in rows:
        key = (r.season_id, r.fase)
        f = fases.setdefault(key, {'season_id': r.season_id, 'fase': r.fase, 'points': 0.0,
                                   'jornadas': 0, 'closed': False, 'closed_at': None})
        f['points'] = round(f['points'] + r.points, 2)
        f['jornadas'] += 1
    for key, pts in official.items():
        f = fases.setdefault(key, {'season_id': key[0], 'fase': key[1], 'points': 0.0, 'jornadas': 0})
        fr = mine[key]
        f.update(points=round(pts, 2), closed=True, closed_at=_closed_at(*key),
                 division=fr.division, position=fr.position,
                 duels={'W': fr.g, 'D': fr.e, 'L': fr.p})

    season_awards = []
    for sid, season in data.seasons.items():
        if season.status != 'finished':
            continue
        season_fases = [f for (s, f) in data.closed_fases if s == sid]
        if not season_fases:
            continue
        last = max(season_fases)
        if (sid, last) in official:
            season_awards.append({'season_id': sid, 'points': round(official[(sid, last)], 2),
                                  'closed_at': _closed_at(sid, last)})

    # Fase en curso (la última abierta de una temporada no cerrada)
    current_fase_points = current_general = 0.0
    open_fases = [f for f in fases.values() if not f['closed']
                  and data.seasons.get(f['season_id']) and data.seasons[f['season_id']].status != 'finished']
    if open_fases:
        f = max(open_fases, key=lambda f: (f['season_id'], f['fase']))
        current_fase_points = f['points']
        current_general = round(data.current_offset.get(user_id, 0.0) + f['points'], 2)

    return ({f'{k[0]}-{k[1]}': v for k, v in sorted(fases.items())}, season_awards,
            current_fase_points, current_general)


def rank_points(earned):
    return sum(CATALOG_BY_SLUG[s]['points'] * v['count'] for s, v in earned.items() if s in CATALOG_BY_SLUG)


def rank_status(points):
    """Status por puntos de rango."""
    idx = 0
    for i, (t, _) in enumerate(RANK_STATUSES):
        if points >= t:
            idx = i
    nxt = RANK_STATUSES[idx + 1] if idx + 1 < len(RANK_STATUSES) else None
    return {
        'name': RANK_STATUSES[idx][1], 'threshold': RANK_STATUSES[idx][0],
        'next_name': nxt[1] if nxt else None, 'next_threshold': nxt[0] if nxt else None,
    }


# ---------------------------------------------------------------------------
# Persistencia
# ---------------------------------------------------------------------------

def sync_catalog():
    """Inserta/actualiza la tabla achievements según CATALOG. No hace commit."""
    from app import db
    from app.models import Achievement

    existing = {a.slug: a for a in Achievement.query.all()}
    for a in CATALOG:
        obj = existing.get(a['slug'])
        if obj is None:
            obj = Achievement(slug=a['slug'])
            db.session.add(obj)
        obj.name = a['name']
        obj.description = a['description']
        obj.category = a['item']
        obj.icon = a['tier']
        obj.threshold = a['threshold']
        obj.is_repeatable = a['is_repeatable']
        obj.sort_order = a['sort_order']
        obj.is_active = True
    db.session.flush()
    return {a.slug: a for a in Achievement.query.all()}


def _merge(user_id, earned, achievements_by_slug):
    """Fusiona lo calculado con lo guardado sin quitar ni bajar nada. Devuelve slugs nuevos."""
    from app import db
    from app.models import UserAchievement

    stored = {ua.achievement_id: ua for ua in UserAchievement.query.filter_by(user_id=user_id).all()}
    new = []
    for slug, v in earned.items():
        ach = achievements_by_slug[slug]
        ua = stored.get(ach.id)
        if ua is None:
            db.session.add(UserAchievement(
                user_id=user_id, achievement_id=ach.id, count=v['count'],
                earned_at=v['earned_at'] or datetime.now(timezone.utc),
                last_earned_at=v['last_earned_at'] or v['earned_at'] or datetime.now(timezone.utc),
                context=v['context'],
            ))
            new.append(slug)
        elif v['count'] > ua.count:
            ua.count = v['count']
            ua.last_earned_at = v['last_earned_at'] or ua.last_earned_at
            ua.context = v['context']
    return new


def check_achievements(user_id, data=None, commit=True):
    """
    Recalcula desde cero los logros de un usuario real y los fusiona con los
    guardados. Idempotente. Devuelve la lista de slugs recién conseguidos.
    """
    from app import db

    data = data or HistoryData()
    if user_id not in data.real_users:
        return []
    by_slug = sync_catalog()
    earned, _ = compute_user(user_id, data)
    new = _merge(user_id, earned, by_slug)
    if commit:
        db.session.commit()
    return new


def check_all_achievements(commit=True):
    """check_achievements para todos los usuarios reales con historial. {user_id: [nuevos]}."""
    from app import db

    data = HistoryData()
    by_slug = sync_catalog()
    result = {}
    for uid in data.rows_by_user:
        earned, _ = compute_user(uid, data)
        new = _merge(uid, earned, by_slug)
        if new:
            result[uid] = new
    if commit:
        db.session.commit()
    logger.info('[achievements] %d usuarios con logros nuevos', len(result))
    return result
