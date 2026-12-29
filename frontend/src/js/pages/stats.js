import { api } from '../api.js';
import { auth } from '../auth.js';
import { displayName } from '../ui.js';

// Stats y Logros: dos pestañas sobre /v2/stats/me y /v2/achievements/me.
// La pestaña activa vive en la URL (#/stats?tab=logros) sin recargar datos.

const TIER = {
  challenger: { label: 'Challenger', cls: 'challenger' },
  master: { label: 'Master', cls: 'master' },
  grand_slam: { label: 'Grand Slam', cls: 'grand-slam' },
};
const DIVISION = { 1: 'Primera', 2: 'Segunda', 3: 'Tercera' };
const ICON = {
  cup: 'M8 21h8M12 17v4M7 4h10v5a5 5 0 0 1-10 0V4zM17 5h3v2a3 3 0 0 1-3 3M7 5H4v2a3 3 0 0 0 3 3',
  lock: 'M5 11h14v10H5zM8 11V7a4 4 0 0 1 8 0v4',
  check: 'M5 12l5 5L20 7',
  dot: 'M12 12h.01',
  star: 'M12 3l2.6 5.6 6.1.7-4.5 4.2 1.2 6L12 16.6 6.6 19.5l1.2-6L3.3 9.3l6.1-.7z',
};

function esc(str) {
  return String(str ?? '').replace(/[&<>"']/g, (c) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
  ));
}
const num = (n, d = 2) => Number(n || 0).toLocaleString('es-ES', { minimumFractionDigits: d, maximumFractionDigits: d });
const smartNum = (n) => (Number.isInteger(Number(n)) ? String(n) : num(n));
const pct = (part, total) => (total > 0 ? Math.min(100, Math.round((part / total) * 100)) : 0);
const shortDate = (iso) => (iso ? new Date(iso).toLocaleDateString('es-ES', { day: 'numeric', month: 'short' }).replace('.', '') : '');
const longDate = (iso) => (iso ? new Date(iso).toLocaleDateString('es-ES', { day: 'numeric', month: 'short', year: 'numeric' }).replace('.', '') : '');
const svg = (d, size = 20, extra = '') => `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" ${extra}><path d="${d}"/></svg>`;

let cache = null; // { stats, ach } del usuario actual

export async function renderStats(el, { query = {} } = {}) {
  const user = auth.getUser();
  if (!user) return;
  const tab = query.tab === 'logros' ? 'logros' : 'stats';

  try {
    if (!cache || cache.userId !== user.id) {
      const [stats, ach] = await Promise.all([api.get('/v2/stats/me'), api.get('/v2/achievements/me')]);
      cache = { userId: user.id, stats, ach };
    }
  } catch (err) {
    cache = null;
    el.innerHTML = `
      <div class="container stats-page">
        <section class="stats-empty">
          ${err?.status === 404
            ? '<h1>Stats y Logros</h1><p>Las estadísticas y los logros son solo para jugadores.</p>'
            : `<h1>Stats y Logros</h1><p>No se han podido cargar tus estadísticas.</p>
               <button class="btn btn--primary" id="statsRetry">Reintentar</button>`}
        </section>
      </div>`;
    el.querySelector('#statsRetry')?.addEventListener('click', () => renderStats(el, { query }));
    return;
  }

  const { stats, ach } = cache;
  el.innerHTML = `
    <div class="container stats-page">
      ${headerHtml(user, ach)}
      <div class="stats-tabs" role="tablist" aria-label="Stats y Logros">
        <button class="stats-tabs__tab" role="tab" id="tab-stats" aria-controls="panel-stats" data-tab="stats">Stats</button>
        <button class="stats-tabs__tab" role="tab" id="tab-logros" aria-controls="panel-logros" data-tab="logros">Logros</button>
      </div>
      <div role="tabpanel" id="panel-stats" aria-labelledby="tab-stats">${statsHtml(stats)}</div>
      <div role="tabpanel" id="panel-logros" aria-labelledby="tab-logros">${logrosHtml(ach)}</div>
    </div>`;

  const show = (name) => {
    el.querySelectorAll('.stats-tabs__tab').forEach((b) => {
      const on = b.dataset.tab === name;
      b.classList.toggle('stats-tabs__tab--active', on);
      b.setAttribute('aria-selected', String(on));
    });
    el.querySelector('#panel-stats').hidden = name !== 'stats';
    el.querySelector('#panel-logros').hidden = name !== 'logros';
  };
  show(tab);

  el.querySelectorAll('.stats-tabs__tab').forEach((b) => b.addEventListener('click', () => {
    show(b.dataset.tab);
    // Cambia la URL sin disparar hashchange (no recarga datos)
    history.replaceState(null, '', b.dataset.tab === 'logros' ? '#/stats?tab=logros' : '#/stats');
  }));

  el.querySelector('#statsAllJornadas')?.addEventListener('click', (e) => {
    el.querySelector('#statsJornadasList').innerHTML = jornadaRows(stats.jornadas.slice().reverse());
    e.currentTarget.remove();
  });
}

// Al cerrar sesión o cambiar de usuario, no reutilizar datos de otro
document.addEventListener('auth:change', () => { cache = null; });

// ─── Cabecera común ──────────────────────────────────────────────────────────

function headerHtml(user, ach) {
  const st = ach.status || { name: 'Rookie', threshold: 0 };
  const pts = ach.rank_points || 0;
  const next = st.next_threshold;
  const progress = next ? pct(pts, next) : 100; // como la etiqueta: 165 / 400
  const trophies = ach.trophy_count || 0;
  return `
    <section class="stats-hero">
      <div class="stats-hero__top">
        <div class="stats-hero__avatar" aria-hidden="true">${esc(displayName(user)[0]?.toUpperCase())}</div>
        <div class="stats-hero__who">
          <h1 class="stats-hero__name">${esc(displayName(user))}</h1>
          <span class="stats-hero__status">${esc(st.name)}</span>
        </div>
        <div class="stats-hero__trophies" aria-label="${trophies} ${trophies === 1 ? 'trofeo' : 'trofeos'}">
          <span class="stats-hero__trophies-n">${svg(ICON.cup, 20)}${trophies}</span>
          <span class="stats-hero__trophies-l">${trophies === 1 ? 'trofeo' : 'trofeos'}</span>
        </div>
      </div>
      <div class="stats-hero__rank">
        <div class="stats-hero__rank-labels">
          <span>${pts} pts de rango</span>
          <span>${next ? `${esc(st.next_name)} · ${next}` : 'Nivel máximo'}</span>
        </div>
        <div class="stats-bar" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${progress}" aria-label="Progreso hacia el siguiente status">
          <div class="stats-bar__fill" style="width: ${progress}%"></div>
        </div>
      </div>
    </section>`;
}

// ─── Pestaña Stats ───────────────────────────────────────────────────────────

function statsHtml(s) {
  const played = s.jornadas_played || 0;
  const matches = (s.jornadas || []).reduce((a, j) => a + (j.matches || 0), 0);
  const d = s.duels || { W: 0, D: 0, L: 0 };
  const dTotal = d.W + d.D + d.L;
  const rc = s.jornada_rank_counts || {};
  const best = s.best_jornada;

  return `
    <section class="stats-section" aria-labelledby="h-resumen">
      <h2 class="stats-section__label" id="h-resumen">Resumen</h2>
      <div class="stats-kpis">
        ${kpi(played, 'Jornadas jugadas')}
        ${kpi(num(s.total_points), 'Puntos totales')}
        ${kpi(num(s.avg_points, 1), 'Media por jornada')}
        ${kpi(`${Math.round((s.hit_rate || 0) * 100)}%`, `Aciertos (${s.total_hits || 0}/${matches})`)}
      </div>
    </section>

    <section class="stats-card" aria-labelledby="h-duelos">
      <h2 class="stats-card__title" id="h-duelos">Duelos</h2>
      <div class="stats-duels__line">
        <span class="stats-duels__score"><span class="is-w">${d.W}V</span> · <span class="is-d">${d.D}E</span> · <span class="is-l">${d.L}D</span></span>
        <span class="stats-muted">${dTotal ? `${pct(d.W, dTotal)}% victorias` : 'Sin duelos todavía'}</span>
      </div>
      <div class="stats-duels__bar" role="img" aria-label="${d.W} victorias, ${d.D} empates, ${d.L} derrotas">
        ${dTotal ? `
          ${d.W ? `<div class="is-w" style="flex: ${d.W}"></div>` : ''}
          ${d.D ? `<div class="is-d" style="flex: ${d.D}"></div>` : ''}
          ${d.L ? `<div class="is-l" style="flex: ${d.L}"></div>` : ''}` : '<div class="is-empty" style="flex: 1"></div>'}
      </div>
      <div class="stats-pair">
        <div class="stats-pair__cell"><strong>${s.duel_streak_current || 0}</strong><span>Racha actual</span></div>
        <div class="stats-pair__cell"><strong>${s.duel_streak_best || 0}</strong><span>Mejor racha</span></div>
      </div>
      <p class="stats-note">Las fases cerradas usan el balance oficial del cierre. Las rachas solo cuentan jornadas con resultado verificado.</p>
    </section>

    <div class="stats-duo">
      <section class="stats-card stats-card--sm" aria-labelledby="h-mejor">
        <h2 class="stats-card__label" id="h-mejor">Mejor jornada</h2>
        ${best ? `
          <div class="stats-big is-accent">${num(best.points)}</div>
          <div class="stats-small">J${best.number} · ${best.hits}/${best.matches} aciertos<br>${best.rank ? `${best.rank}º de ${best.participants}` : ''}</div>`
          : '<div class="stats-small stats-muted">Aún sin jornadas</div>'}
      </section>
      <section class="stats-card stats-card--sm" aria-labelledby="h-podios">
        <h2 class="stats-card__label" id="h-podios">Podios de jornada</h2>
        <div class="stats-podium">
          <div><strong class="is-gold">${rc[1] || 0}</strong><span>1º</span></div>
          <div><strong class="is-silver">${rc[2] || 0}</strong><span>2º</span></div>
          <div><strong class="is-bronze">${rc[3] || 0}</strong><span>3º</span></div>
        </div>
      </section>
    </div>

    ${chartHtml(s)}
    ${fasesHtml(s.fases || [])}

    <section class="stats-section" aria-labelledby="h-ult">
      <h2 class="stats-section__label" id="h-ult">Últimas jornadas</h2>
      ${played ? `
        <div class="stats-list" id="statsJornadasList">${jornadaRows(s.jornadas.slice(-5).reverse())}</div>
        ${played > 5 ? `<button class="btn btn--ghost stats-more" id="statsAllJornadas">Ver las ${played} jornadas</button>` : ''}`
        : '<p class="stats-muted stats-small">Cuando se cierre tu primera jornada aparecerá aquí.</p>'}
    </section>`;
}

function kpi(value, label) {
  return `<div class="stats-kpi"><div class="stats-kpi__value">${value}</div><div class="stats-kpi__label">${esc(label)}</div></div>`;
}

function chartHtml(s) {
  const js = s.jornadas || [];
  if (!js.length) return '';
  const max = Math.max(...js.map((j) => j.points), 1);
  const H = 128;
  const avgBottom = Math.round(((s.avg_points || 0) / max) * H);
  const bestIdx = js.reduce((b, j, i) => (j.points > js[b].points ? i : b), 0);
  const lastFase = js[js.length - 1].fase;
  const bars = js.map((j, i) => {
    const newFase = i > 0 && j.fase !== js[i - 1].fase;
    const cls = i === bestIdx ? 'is-best' : (j.fase === lastFase ? 'is-current' : '');
    return `<div class="stats-chart__bar ${cls} ${newFase ? 'is-new-fase' : ''}" style="height: ${Math.max(3, Math.round((j.points / max) * H))}px" title="J${j.number}: ${num(j.points)} pts"></div>`;
  }).join('');
  const fases = [...new Set(js.map((j) => j.fase))];
  return `
    <section class="stats-card" aria-labelledby="h-evo">
      <div class="stats-card__head">
        <h2 class="stats-card__title" id="h-evo">Puntos por jornada</h2>
        <span class="stats-muted stats-small">media ${num(s.avg_points, 1)}</span>
      </div>
      <div class="stats-chart" role="img" aria-label="Puntos por jornada de J${js[0].number} a J${js[js.length - 1].number}; mejor J${js[bestIdx].number} con ${num(js[bestIdx].points)}">
        <div class="stats-chart__avg" style="bottom: ${avgBottom}px"></div>
        ${bars}
      </div>
      <div class="stats-chart__axis">
        <span>J${js[0].number}</span>
        <span>${fases.map((f) => `Fase ${f}`).join(' │ ')}</span>
        <span>J${js[js.length - 1].number}</span>
      </div>
    </section>`;
}

function fasesHtml(fases) {
  if (!fases.length) return '';
  return `
    <section class="stats-section" aria-labelledby="h-fases">
      <h2 class="stats-section__label" id="h-fases">Histórico por fase</h2>
      ${fases.map((f) => {
        const d = f.duels || { W: 0, D: 0, L: 0 };
        const div = DIVISION[f.division] ? ` · ${DIVISION[f.division]}` : '';
        const state = f.closed
          ? `Cerrada${f.position ? ` · <span class="${f.position === 1 ? 'is-champion' : ''}">${f.position}º${f.position === 1 ? ' · Campeón' : ''}</span>` : ''}`
          : `En curso · ${f.jornadas} ${f.jornadas === 1 ? 'jornada' : 'jornadas'}`;
        return `
          <div class="stats-row-card">
            <div class="stats-row-card__main">
              <div class="stats-row-card__title">Fase ${f.fase}${div}</div>
              <div class="stats-small stats-muted">${state} · ${d.W}V ${d.D}E ${d.L}D</div>
            </div>
            <div class="stats-row-card__pts"><strong>${num(f.points)}</strong><span>pts</span></div>
          </div>`;
      }).join('')}
    </section>`;
}

function jornadaRows(list) {
  const duel = { W: ['V', 'is-w', 'Victoria'], D: ['E', 'is-d', 'Empate'], L: ['D', 'is-l', 'Derrota'], B: ['—', 'is-n', 'Descanso'] };
  return list.map((j) => {
    const [txt, cls, title] = duel[j.duel_result] || ['—', 'is-n', 'Sin resultado de duelo'];
    return `
      <div class="stats-list__row">
        <div class="stats-list__j">J${j.number}</div>
        <div class="stats-list__main">
          <strong>${num(j.points)} pts</strong>
          <span>${j.hits}/${j.matches} aciertos${j.rank ? ` · ${j.rank}º de ${j.participants}` : ''}</span>
        </div>
        <span class="stats-chip ${cls}" title="${title}" aria-label="${title}">${txt}</span>
      </div>`;
  }).join('');
}

// ─── Pestaña Logros ──────────────────────────────────────────────────────────

function logrosHtml(ach) {
  const items = ach.items || [];
  const all = items.flatMap((i) => i.achievements);
  const count = (pred) => all.filter((a) => a.earned && pred(a)).length;
  const trophies = items.find((i) => i.item === 'trofeos');
  const rest = items.filter((i) => i.item !== 'trofeos');
  return `
    <section class="stats-tiers" aria-label="Logros por nivel">
      ${tierCount(count((a) => !a.is_pleno && a.tier === 'challenger'), 'Challenger', 'challenger')}
      ${tierCount(count((a) => !a.is_pleno && a.tier === 'master'), 'Master', 'master')}
      ${tierCount(count((a) => !a.is_pleno && a.tier === 'grand_slam'), 'Grand Slam', 'grand-slam')}
      ${tierCount(count((a) => a.is_pleno), 'Pleno', 'pleno')}
    </section>
    ${trophies ? trophyRoomHtml(trophies, ach.trophy_count || 0) : ''}
    ${rest.map((it) => itemHtml(it, ach.context || {})).join('')}`;
}

function tierCount(n, label, cls) {
  return `<div class="stats-tier"><strong class="tier-text--${cls}">${n}</strong><span>${label}</span></div>`;
}

function plenoHtml(item, big) {
  const pleno = item.achievements.find((a) => a.is_pleno);
  if (!pleno) return '';
  const p = pct(item.earned, item.total);
  if (!big) {
    return `
      <div class="stats-pleno stats-pleno--sm ${pleno.earned ? 'is-earned' : ''}">
        <span>Pleno PickGoal · <em>${esc(item.label)}</em></span>
        <strong>${pleno.earned ? '✓' : `${item.earned}/${item.total}`}</strong>
      </div>`;
  }
  return `
    <div class="stats-pleno ${pleno.earned ? 'is-earned' : ''}">
      <div class="stats-pleno__icon">${svg(ICON.star, 22)}</div>
      <div class="stats-pleno__body">
        <div class="stats-pleno__title">${esc(pleno.name)}</div>
        <div class="stats-pleno__desc">Grand Slam especial · consigue los ${item.total} tipos</div>
        <div class="stats-bar stats-bar--thin stats-bar--pleno"><div class="stats-bar__fill" style="width: ${p}%"></div></div>
      </div>
      <strong class="stats-pleno__n">${item.earned}/${item.total}</strong>
    </div>`;
}

function trophyRoomHtml(item, total) {
  const cards = item.achievements.filter((a) => !a.is_pleno).map((a) => {
    const t = TIER[a.tier];
    return `
      <div class="trophy ${a.earned ? `is-earned tier--${t.cls}` : ''}">
        ${a.earned ? `<span class="trophy__count tier-bg--${t.cls}">×${a.count}</span>` : ''}
        <div class="trophy__icon ${a.earned ? `tier-bg--${t.cls}` : ''}">${svg(a.earned ? ICON.cup : ICON.lock, 28)}</div>
        <div class="trophy__name">${esc(a.name)}</div>
        <div class="trophy__tier tier-text--${t.cls}">${t.label}</div>
        <div class="trophy__foot">${a.earned ? esc(longDate(a.last_earned_at)) : esc(a.description)}</div>
      </div>`;
  }).join('');
  return `
    <section class="stats-section" aria-labelledby="h-sala">
      <div class="stats-section__head">
        <h2 class="stats-section__title" id="h-sala">Sala de Trofeos</h2>
        <span class="stats-small stats-muted"><strong class="tier-text--grand-slam">${total}</strong> ${total === 1 ? 'trofeo' : 'trofeos'} · ${item.earned}/${item.total} tipos</span>
      </div>
      <div class="trophy-grid">${cards}</div>
      ${plenoHtml(item, true)}
    </section>`;
}

function noteFor(a, ctx) {
  if (a.earned && a.slug !== 'record_jornada') return '';
  switch (a.slug) {
    case 'record_jornada':
      return ctx.record ? `Récord actual: ${num(ctx.record.points)} (${esc(ctx.record.username)}, J${ctx.record.jornada}) · tu mejor: ${num(ctx.my_best_points)}` : '';
    case 'record_top3':
      return ctx.top3_cut != null ? `Corte del top 3: ${num(ctx.top3_cut)} · tu mejor: ${num(ctx.my_best_points)}` : '';
    case 'pleno_10':
      return `Tu mejor jornada: ${ctx.my_best_hits || 0}/10`;
    case 'fase_300': case 'fase_450':
      return 'Se otorga al cerrar la fase';
    case 'temporada_550': case 'temporada_800':
      return 'Se otorga al cerrar la temporada';
    default:
      return '';
  }
}

function itemHtml(item, ctx) {
  const rows = item.achievements.filter((a) => !a.is_pleno);
  const track = item.item === 'duelos' ? streakTrack(rows, ctx) : '';
  return `
    <section class="stats-card stats-item" aria-labelledby="h-${item.item}">
      <div>
        <div class="stats-card__head">
          <h2 class="stats-card__title" id="h-${item.item}">${esc(item.label)}</h2>
          <span class="stats-small stats-muted"><strong class="stats-strong">${item.earned}</strong>/${item.total}</span>
        </div>
        <div class="stats-bar stats-bar--hair"><div class="stats-bar__fill" style="width: ${pct(item.earned, item.total)}%"></div></div>
      </div>
      ${track}
      <div class="ach-list">
        ${rows.map((a) => achRow(a, ctx)).join('')}
      </div>
      ${plenoHtml(item, false)}
    </section>`;
}

function streakTrack(rows, ctx) {
  const steps = rows.filter((a) => a.slug.startsWith('racha_duelos_'));
  const cur = ctx.duel_streak_current || 0;
  const target = (a) => a.slug.split('_').pop();
  const next = steps.find((a) => !a.earned);
  return `
    <div class="streak">
      <div class="streak__track">
        ${steps.map((a, i) => `
          ${i ? `<div class="streak__line ${a.earned ? `tier-bg--${TIER[a.tier].cls}` : ''}"></div>` : ''}
          <div class="streak__node tier--${TIER[a.tier].cls} ${a.earned ? `is-earned tier-bg--${TIER[a.tier].cls}` : ''}">${target(a)}</div>`).join('')}
      </div>
      <div class="stats-small stats-muted">Racha actual ${cur} · mejor ${ctx.duel_streak_best || 0}${next ? ` · siguiente objetivo: ${target(next)}` : ' · todas conseguidas'}</div>
    </div>`;
}

function achRow(a, ctx) {
  const t = TIER[a.tier];
  const p = a.progress;
  const right = a.earned
    ? `<span class="ach__right stats-muted">${esc(shortDate(a.earned_at))}</span>`
    : (p ? `<span class="ach__right">${smartNum(p.current)}/${p.target}</span>` : '');
  const bar = !a.earned && p && p.target > 1
    ? `<div class="stats-bar stats-bar--thin"><div class="stats-bar__fill tier-bg--${t.cls}" style="width: ${pct(p.current, p.target)}%"></div></div>`
    : '';
  const note = noteFor(a, ctx);
  return `
    <div class="ach ${a.earned ? 'is-earned' : ''}">
      <div class="ach__medal tier--${t.cls} ${a.earned ? `tier-bg--${t.cls}` : ''}">${svg(a.earned ? ICON.check : ICON.dot, 16, 'stroke-width="2.5"')}</div>
      <div class="ach__body">
        <div class="ach__top"><span class="ach__name">${esc(a.name)}</span>${right}</div>
        <div class="ach__desc"><span class="tier-text--${t.cls}">${t.label}</span> · ${esc(a.description)}</div>
        ${bar}
        ${note ? `<div class="ach__note">${note}</div>` : ''}
      </div>
    </div>`;
}
