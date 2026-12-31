let toastTimeout = null;

// Usuario real sin división (no quedaba ningún bot al registrarse). Se detecta
// con league_id null en /v2/clasificacion/division; nunca con current_division
// ni current_league_id, que pueden estar desactualizados.
export const WAITING_LIST_TEXT =
  'Estás en lista de espera para entrar en una división. Te daremos puesto en cuanto haya hueco. ' +
  'Mientras tanto puedes pronosticar la jornada, y tus aciertos cuentan para tus estadísticas.';

export function showToast(message, type = 'success') {
  let toast = document.getElementById('toast');
  if (!toast) {
    toast = document.createElement('div');
    toast.id = 'toast';
    document.body.appendChild(toast);
  }

  toast.textContent = message;
  toast.className = `toast toast--${type} toast--visible`;

  if (toastTimeout) clearTimeout(toastTimeout);
  toastTimeout = setTimeout(() => {
    toast.classList.remove('toast--visible');
  }, 3000);
}

export function leagueGateHtml() {
  return `
    <div class="container">
      <div class="league-gate">
        <div class="league-gate__icon">⚽</div>
        <h2 class="league-gate__title">¡Inicia tu Liga!</h2>
        <p class="league-gate__text">Únete a una liga para empezar a predecir</p>
        <a href="#/ligas" class="btn btn--primary">Ver ligas disponibles</a>
      </div>
    </div>
  `;
}

export function pointsModalHtml() {
  return `
    <div class="points-modal" id="pointsModal" aria-hidden="true">
      <div class="points-modal__overlay" id="pointsOverlay"></div>
      <div class="points-modal__box" role="dialog" aria-modal="true" aria-label="Cómo funciona PickGoal">
        <button class="points-modal__close" id="pointsClose" aria-label="Cerrar">✕</button>

        <h2 class="points-modal__heading">¿Cómo funciona PickGoal?</h2>

        <div class="points-modal__section">
          <h3 class="points-modal__subheading">⚽ Pronósticos</h3>
          <ul class="points-modal__list">
            <li>Cada jornada tienes <strong>20 unidades</strong> para repartir entre los partidos.</li>
            <li>Por cada partido puedes apostar entre <strong>1 y 5 unidades</strong>.</li>
            <li>Si aciertas el resultado (1X2), ganas <strong>unidades × cuota</strong> del partido.</li>
            <li>Las unidades que no uses se convierten directamente en puntos.</li>
            <li class="points-modal__note">Si un partido se cancela, sus unidades van al bote de "no usadas".</li>
            <li class="points-modal__note">Los partidos sin pronosticar reciben un pronóstico aleatorio de hasta 2 unidades, poco antes del inicio de cada uno. Cuando se agotan las 20 unidades (puede ocurrir a mitad de jornada) o si estás en lista de espera, cada partido sin pronosticar da <strong>−1 pt</strong>.</li>
            <li>🎯 <strong>Bonificación por aciertos:</strong>
              <ul class="points-modal__list points-modal__list--inner">
                <li>8/10 → <strong>+2 pts</strong></li>
                <li>9/10 → <strong>+5 pts</strong></li>
                <li>10/10 → <strong>+10 pts</strong> (¡Pleno!)</li>
              </ul>
            </li>
          </ul>
        </div>

        <div class="points-modal__section">
          <h3 class="points-modal__subheading">🤝 Duelos 1vs1</h3>
          <ul class="points-modal__list">
            <li>Cada jornada te enfrentas a otro jugador de tu división.</li>
            <li>Gana quien consiga más puntos en esa jornada.</li>
            <li><span class="pts-tag pts-tag--win">Victoria</span> 3 pts de duelo &nbsp; <span class="pts-tag pts-tag--draw">Empate</span> 1 pt &nbsp; <span class="pts-tag pts-tag--loss">Derrota</span> 0 pts</li>
            <li>Los puntos de duelo determinan tu posición en la clasificación divisional.</li>
          </ul>
        </div>

        <div class="points-modal__section">
          <h3 class="points-modal__subheading">🏆 Clasificación divisional</h3>
          <ul class="points-modal__list">
            <li>Cada liga está formada por <strong>16 jugadores</strong>.</li>
            <li>Al final de cada vuelta (15 jornadas) se producen ascensos y descensos:
              <ul class="points-modal__list points-modal__list--inner">
                <li>División 1: los 4 últimos → bajan a División 2</li>
                <li>División 2: los 2 primeros de cada grupo → suben a División 1</li>
              </ul>
            </li>
          </ul>
        </div>

        <div class="points-modal__section">
          <h3 class="points-modal__subheading">📊 Clasificación general</h3>
          <ul class="points-modal__list">
            <li>Suma total de puntos de todas las jornadas.</li>
            <li>Al final de la temporada (45 jornadas / 3 vueltas) se entregan los premios a los mejores de la clasificación general.</li>
            <li>🏆 Premio: camiseta de tu equipo favorito</li>
          </ul>
        </div>
      </div>
    </div>
  `;
}

export function attachPointsModal(el) {
  const modal   = el.querySelector('#pointsModal');
  const btnOpen = el.querySelector('#btnPointsInfo');
  const btnClose = el.querySelector('#pointsClose');
  const overlay = el.querySelector('#pointsOverlay');

  function open()  { modal.classList.add('points-modal--open'); document.body.style.overflow = 'hidden'; }
  function close() { modal.classList.remove('points-modal--open'); document.body.style.overflow = ''; }

  btnOpen?.addEventListener('click', open);
  btnClose?.addEventListener('click', close);
  overlay?.addEventListener('click', close);
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') close(); }, { once: false });

  return open;
}

export function fmtPts(x) {
  const n = parseFloat(x);
  if (isNaN(n) || x == null) return '—';
  return parseFloat(n.toFixed(2)).toString();
}

export function formatDate(isoString) {
  if (!isoString) return '—';
  const date = new Date(isoString);
  return date.toLocaleString('es-ES', {
    day: '2-digit',
    month: '2-digit',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

// Team crest from football-data; grey circle when missing or the image fails to load
const TEAM_LOGO_EMPTY = '<span class="team-logo team-logo--empty" aria-hidden="true"></span>';

export function teamLogoHtml(url, size = '') {
  const sizeCls = size ? ` team-logo--${size}` : '';
  if (!url) return TEAM_LOGO_EMPTY.replace('team-logo ', `team-logo${sizeCls} `);
  return `<img class="team-logo${sizeCls}" src="${url}" alt="" loading="lazy" onerror="this.outerHTML='${TEAM_LOGO_EMPTY.replace('team-logo ', `team-logo${sizeCls} `).replace(/"/g, '&quot;')}'" />`;
}

/**
 * Nombre que se muestra de un usuario. Si el nombre es un correo, solo lo
 * anterior a la '@' (el backend ya lo hace para los demás; esto cubre el
 * propio usuario, cuyo /auth/me trae el nombre completo). No toca el login.
 */
export function displayName(user) {
  const name = user?.display_name ?? user?.username ?? '';
  if (!name.includes('@')) return name;
  return name.split('@')[0].trim() || 'Usuario';
}
