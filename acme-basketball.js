(() => {
  "use strict";

  const data = typeof ACME !== "undefined" ? ACME : {};
  const matches = data.matches || [];
  const byId = (id) => document.getElementById(id);
  const make = (tag, className, text) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = String(text);
    return node;
  };
  const names = (side) => (side || []).join(" + ");
  const formatName = (value) => ({ "1x1": "1×1", "2x2": "2×2", "3x3": "3×3" }[value] || value || "—");
  const kindName = (value) => ({ league: "Лига", team: "Командный", cup: "Кубок", special: "Специальный" }[value] || value || "Матч");
  const primaryLink = (game) => ((game.links || []).find((link) => link[1]) || [])[1];

  const filters = {
    search: byId("acmeSearch"),
    tournament: byId("tournamentFilter"),
    season: byId("seasonFilter"),
    format: byId("formatFilter"),
  };
  const feed = byId("matchFeed");
  const loadMore = byId("loadMore");
  const emptyState = byId("emptyState");
  const pageSize = 60;
  let visible = pageSize;

  const fillSelect = (select, values) => {
    values.forEach((value) => {
      const option = make("option", "", value);
      option.value = value;
      select.add(option);
    });
  };
  fillSelect(filters.tournament, (data.tournaments || []).map((row) => row.name));
  fillSelect(filters.season, data.seasons || []);
  (data.formats || []).forEach((row) => {
    const option = make("option", "", `${row.label} · ${row.count}`);
    option.value = row.value;
    filters.format.add(option);
  });

  const filteredMatches = () => {
    const query = filters.search.value.trim().toLocaleLowerCase("ru");
    return matches.filter((game) => {
      if (filters.tournament.value && game.tournament !== filters.tournament.value) return false;
      if (filters.season.value && game.season !== filters.season.value) return false;
      if (filters.format.value && game.format !== filters.format.value) return false;
      if (!query) return true;
      const haystack = [game.tournament, game.season, game.stage, game.league, game.note,
        names(game.sides?.[0]), names(game.sides?.[1])].join(" ").toLocaleLowerCase("ru");
      return haystack.includes(query);
    });
  };

  const matchCard = (game) => {
    const card = make("article", "match-card");
    const meta = make("div", "match-meta");
    meta.append(make("span", "format-badge", formatName(game.format)), make("span", "match-kind", kindName(game.kind)));
    const left = make("div", `match-player${game.scores[0] > game.scores[1] ? " winner" : ""}`);
    left.append(make("span", "player-dot"), make("strong", "", names(game.sides?.[0]) || "—"));
    const score = make("div", "match-stage");
    score.append(make("b", "", `${game.scores?.[0] ?? "—"}:${game.scores?.[1] ?? "—"}`),
      make("span", "", game.stage || game.league || "Протокол"));
    const tags = make("div", "match-tags");
    if (game.phase === "overtime") tags.append(make("span", "", "ОТ"));
    if (game.technical) tags.append(make("span", "", "ТП"));
    if (tags.children.length) score.append(tags);
    const right = make("div", `match-player${game.scores[1] > game.scores[0] ? " winner" : ""}`);
    right.append(make("span", "player-dot"), make("strong", "", names(game.sides?.[1]) || "—"));
    const link = primaryLink(game);
    const source = make("a", "match-source", link ? "Протокол ↗" : "Источник");
    if (link) {
      source.href = link;
      source.target = "_blank";
      source.rel = "noopener";
      source.setAttribute("aria-label", `Открыть источник матча ${names(game.sides?.[0])} — ${names(game.sides?.[1])}`);
    } else {
      source.href = "#sources";
    }
    card.append(meta, left, score, right, source);
    return card;
  };

  const renderFeed = () => {
    const rows = filteredMatches();
    feed.replaceChildren(...rows.slice(0, visible).map(matchCard));
    byId("matchCount").textContent = `Показано ${Math.min(visible, rows.length)} из ${rows.length} матчей`;
    loadMore.hidden = visible >= rows.length;
    emptyState.hidden = rows.length !== 0;
    feed.hidden = rows.length === 0;
  };

  Object.values(filters).forEach((control) => control.addEventListener(control.tagName === "INPUT" ? "input" : "change", () => {
    visible = pageSize;
    renderFeed();
  }));
  byId("resetFilters").addEventListener("click", () => {
    Object.values(filters).forEach((control) => { control.value = ""; });
    visible = pageSize;
    filters.search.focus();
    renderFeed();
  });
  loadMore.addEventListener("click", () => {
    visible += pageSize;
    renderFeed();
  });

  const leaders = byId("leadersBody");
  (data.leaders || []).slice(0, 12).forEach((row, index) => {
    const tr = make("tr");
    const cells = [index + 1, row.player, row.matches, row.wins, row.losses, row.points_for,
      `${row.point_diff > 0 ? "+" : ""}${row.point_diff}`];
    cells.forEach((value, cellIndex) => {
      const td = make("td", cellIndex === 0 ? "leader-rank" : "", value);
      if (cellIndex === 1) {
        const link = make("a", "", value);
        link.href = "players.html";
        link.setAttribute("aria-label", `Открыть каталог игрока ${row.player}`);
        td.replaceChildren(link);
      }
      tr.append(td);
    });
    leaders.append(tr);
  });

  const standingsList = byId("standingsList");
  byId("standingsCount").textContent = `${(data.standings || []).length} таблиц`;
  (data.standings || []).forEach((standing) => {
    const details = make("details", "standing-card");
    const summary = make("summary", "", `${standing.tournament} · ${standing.league || standing.stage}`);
    summary.append(make("span", "", standing.season));
    const scroller = make("div", "table-scroll");
    const table = make("table");
    const rows = standing.rows || [];
    const columns = [...new Set(rows.flatMap((row) => Object.keys(row)))];
    const labels = { rank: "#", label: "Игрок", games: "И", wins: "В", overtime_wins: "ВО",
      overtime_losses: "ПО", losses: "П", point_diff: "РЗН", points: "О" };
    const head = make("thead");
    const headRow = make("tr");
    columns.forEach((key) => headRow.append(make("th", "", labels[key] || key)));
    head.append(headRow);
    const body = make("tbody");
    rows.forEach((row) => {
      const tr = make("tr");
      columns.forEach((key) => tr.append(make("td", "", row[key] ?? "—")));
      body.append(tr);
    });
    table.append(head, body);
    scroller.append(table);
    details.append(summary, scroller);
    standingsList.append(details);
  });

  const icons = { vk: "VK", wiki: "W", api: "SC" };
  (data.sources?.groups || []).forEach((group) => {
    const card = make("article", "source-card");
    card.append(make("span", "source-icon", icons[group.kind] || "SRC"), make("h3", "", group.name),
      make("p", "", "Матчи с прямой ссылкой на опубликованный протокол."),
      make("strong", "", group.matches), make("span", "", "матчей в архиве"));
    byId("sourceGroups").append(card);
  });
  (data.sources?.report || []).forEach((source) => {
    const tr = make("tr");
    const status = source.status === "imported" ? "Импортирован" : "Недоступен";
    tr.append(make("td", "", source.source), make("td", "", source.tournament || "—"),
      make("td", status === "Импортирован" ? "status-imported" : "status-unavailable", status),
      make("td", "", source.matches ?? "—"));
    byId("sourceRows").append(tr);
  });

  byId("unknownPlayers").textContent = data.review?.unknown_players ?? 0;
  byId("sourceConflicts").textContent = data.review?.source_conflicts ?? 0;
  byId("reviewRows").textContent = data.review?.rows ?? 0;
  const featuredLink = primaryLink(data.featured || {});
  if (featuredLink) {
    byId("featuredSource").href = featuredLink;
    byId("featuredSource").target = "_blank";
    byId("featuredSource").rel = "noopener";
  }
  renderFeed();
})();
