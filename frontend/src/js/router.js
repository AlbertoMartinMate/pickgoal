import { auth } from './auth.js';
import { renderHome } from './pages/home.js';
import { renderLogin } from './pages/login.js';
import { renderRegister } from './pages/register.js';
import { renderQuiniela } from './pages/quiniela.js';
import { renderRanking } from './pages/ranking.js';
import { renderTablon } from './pages/tablon.js';
import { renderLigas } from './pages/ligas.js';
import { renderLigaDetalle } from './pages/liga-detalle.js';
import { renderPerfil } from './pages/perfil.js';
import { renderCampeon } from './pages/campeon.js';
import { renderAdmin } from './pages/admin.js';
import { renderForgotPassword } from './pages/forgot-password.js';
import { renderResetPassword } from './pages/reset-password.js';
import { renderResultados } from './pages/resultados.js';
import { renderUnirse } from './pages/unirse.js';
import { renderJugador } from './pages/jugador.js';
import { renderJornada } from './pages/jornada.js';
import { renderDuelo } from './pages/duelo.js';
import { renderTablaV2 } from './pages/tabla-v2.js';
import { renderMensajes } from './pages/mensajes.js';
import { renderStats } from './pages/stats.js';

const _redirect = (to) => () => { window.location.hash = to; };

const routes = {
  '/': renderHome,
  '/login': renderLogin,
  '/register': renderRegister,
  '/quiniela': _redirect('/jornada'),
  '/resultados': _redirect('/tabla-v2'),
  '/ranking': renderRanking,
  '/tablon': renderTablon,
  '/ligas': renderLigas,
  '/ligas/:id': renderLigaDetalle,
  '/perfil': renderPerfil,
  '/campeon': renderCampeon,
  '/admin': renderAdmin,
  '/forgot-password': renderForgotPassword,
  '/reset-password': renderResetPassword,
  '/unirse': renderUnirse,
  '/jugador/:id': renderJugador,
  '/jornada': renderJornada,
  '/duelo': renderDuelo,
  '/tabla-v2': renderTablaV2,
  '/mensajes': renderMensajes,
  '/mensajes/:userId': renderMensajes,
  '/stats': renderStats,
};

function matchRoute(path) {
  for (const [pattern, handler] of Object.entries(routes)) {
    const paramNames = [];
    const regex = new RegExp(
      '^' + pattern.replace(/:([^/]+)/g, (_, name) => {
        paramNames.push(name);
        return '([^/]+)';
      }) + '$'
    );
    const match = path.match(regex);
    if (match) {
      const params = {};
      paramNames.forEach((name, i) => { params[name] = match[i + 1]; });
      return { handler, params };
    }
  }
  return null;
}

const container = () => document.getElementById('mainContent');

export const router = {
  init() {
    window.addEventListener('hashchange', () => this.resolve());
    this.resolve();
  },

  navigate(path) {
    window.location.hash = path;
  },

  resolve() {
    const hash = window.location.hash.slice(1) || '/';
    const [path, queryStr] = hash.split('?');
    const query = Object.fromEntries(new URLSearchParams(queryStr || ''));

    const matched = matchRoute(path);
    if (!matched) {
      container().innerHTML = '<div class="error-page"><h2>Página no encontrada</h2><a href="#/">Volver al inicio</a></div>';
      return;
    }

    const { handler, params } = matched;

    // Rutas protegidas
    const protectedRoutes = ['/perfil', '/admin', '/jornada', '/duelo', '/tabla-v2', '/mensajes', '/stats'];
    if (protectedRoutes.includes(path) && !auth.isLoggedIn()) {
      this.navigate('/login');
      return;
    }
    if (path === '/admin' && !auth.isAdmin()) {
      this.navigate('/');
      return;
    }

    // Cada navegación pinta en su propio contenedor: si una página anterior
    // termina de cargar tarde, escribe en un nodo que ya no está en pantalla
    // en vez de tapar la página actual.
    const el = document.createElement('div');
    el.className = 'route-view';
    el.innerHTML = '<div class="loading"><div class="loading__spinner"></div></div>';
    container().replaceChildren(el);
    handler(el, { params, query });
  },
};
