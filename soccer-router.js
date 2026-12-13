/* Маршруты и адреса футбольной страницы; реальное подключение — в initPortal soccer.js.
 * create({window, document, data, state, ui}) не читает глобальные DATA/let.
 * state — живые get/set к переменным soccer.js, а не копия состояния.
 * ui — существующие обработчики профиля, уведомлений и отрисовки.
 * installGlobals() сохраняет имена для inline-обработчиков и editor.js.
 * start() только подписывает события; первоначальный handleRouting() вызывает initPortal.
 */
(function (root) {
  'use strict';

  const validTabs = ['leaderboard', 'players', 'seasons', 'teams', 'special', 'h2h', 'clutch'];
  const validViews = ['matches', 'tables', 'playoff', 'about'];
  const validFilters = ['all', 'calibration', 'active', 'inactive', 'hof', 'all_inactive', 'Высшая', 'Средняя', 'Дворовая'];

  function create({window: win, document: doc, data, state, ui}) {
    let listening = false;
    let navigationTimer = null;

    function cancelNavigation() {
      if (navigationTimer === null) return;
      win.clearTimeout(navigationTimer);
      navigationTimer = null;
    }

    function handleRouting() {
      cancelNavigation();
      const [hash, query = ''] = (win.location.hash || '#/leaderboard').split('?');
      const params = new URLSearchParams(query);
      if (hash.startsWith('#/player/')) {
        let name;
        try { name = decodeURIComponent(hash.slice(9)); } catch (_) { name = ''; }
        if (!data.profiles.some(p => p.player.toLowerCase() === name.toLowerCase())) {
          ui.hidePlayerModal();
          switchTab('leaderboard', false);
          win.history.replaceState(null, '', '#/leaderboard');
          ui.routeNotice('Игрок не найден. Выберите игрока в каталоге.');
          return;
        }
        ui.openPlayerModal(name);
        return;
      }

      ui.hidePlayerModal();
      const season = hash.match(/^#\/season\/(.+)$/);
      if (season && data.seasons.some(s => String(s.id) === season[1])) {
        state.selectedSeasonId = season[1];
        state.seasonPlayerFilter = params.get('player') || 'all';
        state.seasonLeagueFilter = params.get('league') || 'all';
        state.seasonSubTab = validViews.includes(params.get('view')) ? params.get('view') : 'matches';
        ui.renderSeasonsBar();
        switchTab('seasons', false);
        return;
      }

      const tournament = hash.match(/^#\/(team|special)\/(.+)$/);
      if (tournament) {
        const team = tournament[1] === 'team';
        const list = team ? data.team_tournaments : data.special_tournaments;
        let id;
        try { id = decodeURIComponent(tournament[2]); } catch (_) { id = ''; }
        if ((list || []).some(t => t.id === id)) {
          const view = validViews.includes(params.get('view')) ? params.get('view') : 'matches';
          if (team) {
            state.selectedTeamTournId = id;
            state.teamSubTab = view;
            state.teamPairFilter = params.get('pair') || 'all';
          } else {
            state.selectedSpecialTournId = id;
            state.specialSubTab = view;
            state.specialPlayerFilter = params.get('player') || 'all';
          }
          switchTab(team ? 'teams' : 'special', false);
          return;
        }
      }

      const tab = hash.replace('#/', '');
      if (!validTabs.includes(tab)) {
        switchTab('leaderboard', false);
        win.history.replaceState(null, '', '#/leaderboard');
        ui.routeNotice('Раздел не найден. Открыт рейтинг.');
        return;
      }
      if (tab === 'leaderboard' || tab === 'players') {
        const input = doc.getElementById(tab === 'leaderboard' ? 'tableSearch' : 'cardsSearch');
        input.value = params.get('q') || '';
        const filter = validFilters.includes(params.get('filter'))
          ? params.get('filter') : (tab === 'leaderboard' ? 'active' : 'all');
        if (tab === 'leaderboard') state.currentDivisionFilter = filter;
        else state.playerCardFilter = filter;
      }
      switchTab(tab, false);
    }

    function switchTab(tabId, updateRoute = true) {
      cancelNavigation();
      if (!validTabs.includes(tabId)) tabId = 'leaderboard';
      doc.querySelectorAll('.view-content').forEach(section => {
        section.classList.toggle('active', section.id === 'tab-' + tabId);
      });
      doc.querySelectorAll('.nav-btn').forEach(button => {
        const selected = (button.getAttribute('onclick') || '').includes("'" + tabId + "'");
        button.classList.toggle('active', selected);
        button.setAttribute('aria-pressed', String(selected));
        // При входе по ссылке прокручиваем только полосу вкладок, не всю страницу.
        const bar = button.parentElement;
        if (selected && bar && (tabId !== 'leaderboard' || bar.scrollLeft) && bar.scrollWidth > bar.clientWidth) {
          const tab = button.getBoundingClientRect();
          const bounds = bar.getBoundingClientRect();
          if (tab.left < bounds.left || tab.right > bounds.right) {
            bar.scrollLeft += tab.left - bounds.left - (bar.clientWidth - tab.width) / 2;
          }
        }
      });
      if (updateRoute) {
        const notice = doc.getElementById('routeNotice');
        if (notice) notice.textContent = '';
        ui.hidePlayerModal();
        const target = tabId === 'seasons' ? '#/season/' + state.selectedSeasonId
          : tabId === 'teams' ? '#/team/' + state.selectedTeamTournId
          : tabId === 'special' ? '#/special/' + state.selectedSpecialTournId : '#/' + tabId;
        if (win.location.hash !== target) win.history.pushState(null, '', target);
      }
      if (tabId === 'seasons' && state.seasonSubTab === 'playoff') {
        win.setTimeout(() => ui.drawBracketConnectors(), 60);
      }
      if (tabId === 'teams' && state.teamSubTab === 'playoff') {
        win.setTimeout(() => ui.drawBracketConnectors('teamBracketWrapper', 'teamBracketContainer', 'teamBracketSvg'), 60);
      }
      if (tabId === 'special' && state.specialSubTab === 'playoff') {
        win.setTimeout(() => ui.drawBracketConnectors('specialBracketWrapper', 'specialBracketContainer', 'specialBracketSvg'), 60);
      }
      if (tabId === 'seasons') ui.renderSeasonDetails(state.selectedSeasonId);
      if (tabId === 'teams') ui.renderTeamTournaments();
      if (tabId === 'special') ui.renderSpecialTournaments();
      if (tabId === 'h2h') ui.renderH2H();
      if (tabId === 'clutch') ui.renderClutch();
      if (tabId === 'leaderboard') ui.renderTable();
      if (tabId === 'players') ui.renderCards();
    }

    function viewAddress(kind, id) {
      const tab = kind === 'season' ? 'seasons' : kind === 'team' ? 'teams' : 'special';
      if (!doc.getElementById('tab-' + tab)?.classList.contains('active')) return;
      const params = new URLSearchParams();
      params.set('view', kind === 'season' ? state.seasonSubTab : kind === 'team' ? state.teamSubTab : state.specialSubTab);
      const filters = kind === 'season' ? {player: state.seasonPlayerFilter, league: state.seasonLeagueFilter}
        : kind === 'team' ? {pair: state.teamPairFilter} : {player: state.specialPlayerFilter};
      for (const [key, value] of Object.entries(filters)) {
        if (value && value !== 'all') params.set(key, value);
      }
      const base = '#/' + kind + '/' + encodeURIComponent(id);
      const old = win.location.hash.split('?');
      const match = new URLSearchParams(old[1] || '').get('match');
      if (old[0] === base && match) params.set('match', match);
      win.history.replaceState(null, '', base + '?' + params);
      const link = doc.getElementById('currentViewLink');
      if (link) link.href = win.location.href;
    }

    function clearMatchAddress() {
      const [hash, query = ''] = win.location.hash.split('?');
      const params = new URLSearchParams(query);
      params.delete('match');
      win.history.replaceState(null, '', hash + (params.size ? '?' + params : ''));
    }

    function searchAddress(tab, inputId, filter) {
      const route = win.location.hash.split('?')[0] || '#/leaderboard';
      if (route !== '#/' + tab) return;
      const params = new URLSearchParams();
      const query = doc.getElementById(inputId).value;
      if (query) params.set('q', query);
      params.set('filter', filter);
      win.history.replaceState(null, '', '#/' + tab + '?' + params);
      doc.querySelectorAll('#tab-' + tab + ' .filter-tabs .filter-btn').forEach(button => {
        button.classList.toggle('active', !!button.getAttribute('onclick')?.includes("('" + filter + "',"));
      });
    }

    function onHistoryChange() {
      // Один обход истории может дать и popstate, и hashchange. Рендерим один раз,
      // но не кешируем hash: профиль и выбор турнира пока тоже пишут history напрямую.
      if (navigationTimer === null) navigationTimer = win.setTimeout(handleRouting, 0);
    }

    function start() {
      if (listening) return;
      listening = true;
      win.addEventListener('popstate', onHistoryChange);
      win.addEventListener('hashchange', onHistoryChange);
    }

    function stop() {
      cancelNavigation();
      if (!listening) return;
      listening = false;
      win.removeEventListener('popstate', onHistoryChange);
      win.removeEventListener('hashchange', onHistoryChange);
    }

    const globals = {handleRouting, switchTab, viewAddress, clearMatchAddress, searchAddress};
    function installGlobals(target = win) {
      Object.assign(target, globals);
    }
    return {...globals, installGlobals, start, stop};
  }

  const exported = {create};
  if (typeof module === 'object' && module.exports) module.exports = exported;
  else root.NSTSoccerRouter = exported;
})(typeof window === 'undefined' ? globalThis : window);
