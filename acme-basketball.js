(() => {
  "use strict";

  const data = typeof ACME !== "undefined" ? ACME : {};
  const archive = data.archive || { tournaments: [], series: [], players: [] };
  const matches = data.matches || [];
  const matchMap = new Map(matches.map((row) => [row.ref, row]));
  const tournamentMap = new Map(archive.tournaments.map((row) => [row.id, row]));
  const matchTournament = new Map(archive.tournaments.flatMap(row => row.match_refs.map(ref => [ref, row])));
  const seriesMap = new Map(archive.series.map((row) => [row.ref, row]));
  const players = archive.players || [];
  const playerMap = new Map(players.map((row) => [row.player, row]));
  const soloMatches = matches.filter(({ format, sides }) => format === "1x1" && sides?.length === 2 &&
    sides.every(side => side.length === 1 && playerMap.has(side[0])) && sides[0][0] !== sides[1][0]);
  const soloPlayers = [...new Set(soloMatches.flatMap(game => game.sides.flat()))].sort((a, b) => a.localeCompare(b, "ru"));
  const canonicalPlayers = new Map();
  players.forEach((row) => {
    if (!row.canonical_player) return;
    if (!canonicalPlayers.has(row.canonical_player)) canonicalPlayers.set(row.canonical_player, []);
    canonicalPlayers.get(row.canonical_player).push(row);
  });
  const standingMap = new Map((data.standings || []).map((row) => [row.ref, row]));
  const byId = (id) => document.getElementById(id);
  const make = (tag, className, text) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = String(text);
    return node;
  };
  const fold = (value) => String(value || "").trim().toLocaleLowerCase("ru");
  const names = (side) => (side || []).join(" + ");
  const formatName = (value) => ({ "1x1": "1×1", "2x2": "2×2", "3x3": "3×3" }[value] || value || "—");
  const kindName = (value) => ({ league: "Лига", team: "Командный", cup: "Кубок", special: "Специальный" }[value] || value || "Матч");
  const effectiveScores = (game) => {
    const score = game.scores || [0, 0];
    if (game.overtime_score && score[0] === score[1]) {
      return [score[0] + game.overtime_score[0], score[1] + game.overtime_score[1]];
    }
    if (game.phase === "overtime" && score[0] === score[1]) {
      const found = String(game.note || "").match(/(\d+):(\d+)\s*(?:ОТ|OT)\b/i);
      if (found) return [score[0] + Number(found[1]), score[1] + Number(found[2])];
    }
    return score;
  };
  const safeExternalUrl = (value) => {
    try {
      const url = new URL(String(value || ""));
      return url.protocol === "https:" || url.protocol === "http:" ? url.href : "";
    } catch (_) {
      return "";
    }
  };
  const primaryLink = (game) => (game.links || []).map(([, url]) => safeExternalUrl(url)).find(Boolean) || "";
  const tournamentHref = (row, view = "overview", match, filters) => {
    const params = new URLSearchParams();
    if (view !== "overview") params.set("view", view);
    if (match) params.set("match", match);
    for (const [key, value] of filters || []) params.set(key, value);
    return `#/tournament/${encodeURIComponent(row.id)}${params.size ? `?${params}` : ""}`;
  };
  const matchLink = (game, view, label, className) => {
    const link = make("a", className, label);
    link.href = tournamentHref(matchTournament.get(game.ref), view, game.ref);
    link.dataset.matchRef = game.ref;
    link.dataset.matchView = view;
    return link;
  };
  const playerHref = (name) => `#/player/${encodeURIComponent(name)}`;
  const duelHref = (first, second, match) => {
    const params = new URLSearchParams();
    if (first) params.set("p1", first);
    if (second) params.set("p2", second);
    if (match) params.set("match", match);
    return `#/h2h${params.size ? `?${params}` : ""}`;
  };
  const findPlayer = (value) => playerMap.get(value);
  const matchingPlayers = (value) => findPlayer(value) ? [findPlayer(value)] : (canonicalPlayers.get(value) || []);
  const fillSelect = (select, values, labels) => {
    values.forEach((value, index) => {
      const option = make("option", "", labels ? labels[index] : value);
      option.value = value;
      select.add(option);
    });
  };
  const button = (text, action, className) => {
    const node = make("button", className || "", text);
    node.type = "button";
    node.addEventListener("click", action);
    return node;
  };
  const playerLink = (name, className) => {
    const link = make("a", className || "", name);
    link.href = playerHref(name);
    return link;
  };
  const catalogLink = (entry, label) => {
    const link = make("a", "inline-player", label);
    link.href = `players.html?${new URLSearchParams({ q: entry.nick })}`;
    return link;
  };
  const nameLine = (side) => {
    const line = make("strong");
    (side || []).forEach((name, index) => {
      if (index) line.append(document.createTextNode(" + "));
      line.append(playerLink(name, "inline-player"));
    });
    return line;
  };
  const matchCard = (game, protocolHref) => {
    const card = make("article", "match-card");
    const scores = effectiveScores(game);
    const meta = make("div", "match-meta");
    meta.append(make("span", "format-badge", formatName(game.format)), make("span", "match-kind", kindName(game.kind)));
    const left = make("div", `match-player${scores[0] > scores[1] ? " winner" : ""}`);
    left.append(make("span", "player-dot"), nameLine(game.sides?.[0]));
    const score = make("div", "match-stage");
    score.append(make("b", "", `${scores[0] ?? "—"}:${scores[1] ?? "—"}`), make("span", "", game.stage || game.league || "Протокол"));
    const tags = make("div", "match-tags");
    if (game.phase === "overtime") tags.append(make("span", "", "ОТ"));
    if (game.technical) tags.append(make("span", "", "ТП"));
    if (game.series_ref) tags.append(make("span", "", `Игра ${game.game_index || 1}`));
    if (tags.children.length) score.append(tags);
    const right = make("div", `match-player match-player-right${scores[1] > scores[0] ? " winner" : ""}`);
    right.append(make("span", "player-dot"), nameLine(game.sides?.[1]));
    const sourceUrl = primaryLink(game);
    const source = make("a", "match-source", sourceUrl ? "Источник ↗" : "Журнал");
    source.href = sourceUrl || "#sources";
    if (sourceUrl) { source.target = "_blank"; source.rel = "noopener"; }
    const protocol = matchLink(game, "matches", "Протокол", "protocol-button");
    if (typeof protocolHref === "string") protocol.href = protocolHref;
    const arrow = make("span", "", " ›");
    arrow.setAttribute("aria-hidden", "true");
    protocol.append(arrow);
    card.append(meta, left, score, right, protocol, source);
    return card;
  };

  const standingCard = (standing) => {
    const details = make("details", "standing-card");
    const summary = make("summary", "", `${standing.tournament} · ${standing.league || standing.stage}`);
    summary.append(make("span", "", standing.season));
    const rows = standing.rows || [];
    const columns = [...new Set(rows.flatMap((row) => Object.keys(row)))];
    const labels = { rank: "#", label: "Игрок", games: "И", wins: "В", overtime_wins: "ВО", overtime_losses: "ПО", losses: "П", point_diff: "РЗН", points: "О" };
    const head = make("thead");
    const headRow = make("tr");
    columns.forEach((key) => headRow.append(make("th", "", labels[key] || key)));
    head.append(headRow);
    const body = make("tbody");
    rows.forEach((row) => {
      const tr = make("tr");
      columns.forEach((key) => {
        const td = make("td", "", row[key] ?? "—");
        if (key === "label" || key === "participant_label") {
          const label = row[key];
          const names = String(label ?? "").split("&").map(name => name.trim());
          if (names.some(name => Object.hasOwn(data.catalog_links || {}, name))) {
            td.replaceChildren();
            names.forEach((name, index) => {
              if (index) td.append(" & ");
              const link = Object.hasOwn(data.catalog_links, name) && data.catalog_links[name];
              td.append(link ? catalogLink(link, name) : name);
            });
          } else if (findPlayer(label)) td.replaceChildren(playerLink(label, "inline-player"));
        }
        tr.append(td);
      });
      body.append(tr);
    });
    const table = make("table");
    table.append(head, body);
    const scroller = make("div", "table-scroll");
    scroller.append(table);
    details.append(summary, scroller, button("Исходная таблица", () => openProtocol({
      ...standing, sides: [[standing.league || standing.stage], [standing.tournament]], scores: ["—", "—"], links: [],
    }), "protocol-button"));
    return details;
  };
  const renderStandings = (target, refs) => {
    const box = byId(target);
    box.replaceChildren();
    const rows = refs || (data.standings || []).map((row) => row.ref);
    rows.forEach((ref) => { const row = standingMap.get(ref); if (row) box.append(standingCard(row)); });
    if (!box.children.length) box.append(make("p", "empty-state", "Для этого турнира исходные таблицы не сохранились."));
  };

  const tournamentViews = globalThis.TournamentViews;
  const protocolFor = view => (ref, label, cls) => {
    const game = matchMap.get(ref);
    return game ? matchLink(game, view, label, cls) : null;
  };
  let disposeBracket = () => {};
  const renderBracket = (tournament) => {
    disposeBracket();
    const groups = tournament.brackets.map(({ name, rounds, edges }) => ({
      name, edges, // Never consume the old winner-matched `links` field.
      note: edges?.length ? "Переходы к финалу восстановлены по сохранённым протоколам полуфиналов и финала." : "Связи между раундами не подтверждены; показаны сохранённые серии.",
      rounds: rounds.map(round => ({ ...round, series: round.series.map(ref => seriesMap.get(ref)).filter(Boolean) })),
    }));
    disposeBracket = tournamentViews.renderBracket(byId("tournamentBracketContent"), groups, {
      protocolLink: protocolFor("bracket"), renderSide: nameLine,
      labels: {
        tree: "Сетка", list: "Список серий", showTree: "Показать сетку",
        protocolHint: "Нажмите на счёт игры, чтобы открыть протокол.",
        scrollHint: "Листайте сетку по горизонтали или откройте список.",
        legLabel: leg => `Протокол: игра ${leg.index}, счёт ${leg.scores.join(":")}`,
        complete: "серия сохранена", partial: "неполная серия",
        unavailable: "Данные плей-офф для этого турнира недоступны.",
        aggregate: row => row.aggregate ? `По серии ${row.aggregate.join(":")}` :
          `По сыгранным матчам ${row.wins.join(":")} · агрегат источника не подтверждён`,
      },
    });
  };
  const renderCrosstable = (target, matches) => {
    const participants = new Map();
    const games = matches.filter(game => game.scores?.length === 2).flatMap(game => {
      const sides = game.sides.map(side => JSON.stringify([...side].sort()));
      if (sides[0] === sides[1]) return [];
      sides.forEach((id, i) => { if (!participants.has(id)) participants.set(id, { id, label: names(game.sides[i]) }); });
      const marker = [game.technical && "тех.", game.phase === "overtime" && "ОТ"].filter(Boolean).join(" · ");
      return [{ ref: game.ref, sides, scores: effectiveScores(game), marker }];
    });
    tournamentViews.renderCrosstable(target, {
      participants: [...participants.values()].sort((a, b) => a.label.localeCompare(b.label, "ru")), games,
    }, {
      protocolLink: protocolFor("tables"),
      labels: {
        caption: "Кросс-таблица: счёт со стороны строки", rowHeader: "Участник / соперник",
        diagonal: "Не применимо", unrecorded: "Нет записи", protocol: "Протокол",
        unavailable: "Сохранённых результатов для кросс-таблицы нет.",
      },
    });
  };

  const playerCard = (row) => {
    const card = make("article", "player-card");
    const head = make("div", "player-card-head");
    head.append(make("span", "player-initialals", String(row.player).replace(/[^\p{L}\p{N}]/gu, "").slice(0, 2).toUpperCase() || "?"));
    const title = make("div");
    title.append(make("h3", "", ""), make("span", "identity-label", row.identity_status));
    title.querySelector("h3").append(playerLink(row.player));
    head.append(title);
    const stats = row.stats;
    const metrics = make("div", "player-card-metrics");
    [["Матчей", stats.matches], ["Побед", stats.wins], ["Очки", stats.points_for], ["±", `${stats.point_diff > 0 ? "+" : ""}${stats.point_diff}`]].forEach(([label, value]) => {
      const cell = make("div"); cell.append(make("strong", "", value), make("span", "", label)); metrics.append(cell);
    });
    const actions = make("div", "player-card-actions");
    actions.append(button("Открыть досье", () => openPlayerQuick(row.player), "primary-action"));
    card.append(head, metrics, make("div", "player-record", `${stats.wins}–${stats.draws}–${stats.losses} · ${Math.round(stats.wins / Math.max(1, stats.matches) * 100)}% побед`));
    if (row.aliases?.length) card.append(make("p", "player-aliases", `Алиасы: ${row.aliases.join(", ")}`));
    card.append(actions);
    return card;
  };
  const visiblePlayers = () => {
    const query = fold(byId("playerSearch").value.trim()), sort = byId("playerSort").value, identity = byId("playerIdentity").value;
    return players.filter((row) => {
      if (query && ![row.player, row.canonical_player, ...(row.aliases || [])].some((value) => fold(value).includes(query))) return false;
      if (identity === "linked" && !row.canonical_player) return false;
      if (identity === "unknown" && row.canonical_player) return false;
      return true;
    }).sort((a, b) => {
      if (sort === "points") return b.stats.points_for - a.stats.points_for || b.stats.matches - a.stats.matches;
      if (sort === "wins") return b.stats.wins - a.stats.wins || b.stats.matches - a.stats.matches;
      if (sort === "name") return a.player.localeCompare(b.player, "ru");
      return b.stats.matches - a.stats.matches || a.player.localeCompare(b.player, "ru");
    });
  };
  const renderPlayers = (target, rows) => {
    const box = byId(target);
    box.replaceChildren(...rows.map(playerCard));
    if (target === "playersGrid") {
      byId("playersEmpty").hidden = rows.length > 0;
      byId("playerCount").textContent = `Показано ${rows.length} из ${players.length} исходных ников`;
    }
  };
  const renderPlayerCatalog = () => renderPlayers("playersGrid", visiblePlayers());


  const renderTournamentHub = () => {
    const query = fold(byId("hubSearch").value.trim()), kind = byId("hubKind").value, season = byId("hubSeason").value, format = byId("hubFormat").value;
    const rows = archive.tournaments.filter((row) => {
      if (kind && row.kind !== kind) return false;
      if (season && row.season !== season) return false;
      if (format && !row.formats.includes(format)) return false;
      return !query || fold(`${row.name} ${row.season} ${row.kind_label}`).includes(query);
    });
    byId("tournamentGrid").replaceChildren(...rows.map((row) => {
      const card = make("article", "tournament-card"), top = make("div", "tournament-card-top");
      top.append(make("span", "format-badge", row.format_label), make("span", "match-kind", row.kind_label));
      const title = make("h3"), link = make("a", "", row.name);
      link.href = tournamentHref(row); title.append(link);
      const facts = make("div", "tournament-card-facts");
      row.facts.slice(0, 4).forEach((fact) => { const cell = make("div"); cell.append(make("strong", "", fact.value), make("span", "", fact.label)); facts.append(cell); });
      card.append(top, title, make("p", "", row.season), facts, make("p", "tournament-card-stages", row.stages.map((stage) => stage.name).slice(0, 4).join(" · ")));
      return card;
    }));
    byId("tournamentCount").textContent = `${rows.length} из ${archive.tournaments.length} турниров`;
    byId("tournamentEmpty").hidden = rows.length > 0;
    byId("tournamentGrid").hidden = rows.length === 0;
  };
  const kinds = [...new Set(archive.tournaments.map((row) => row.kind))];
  const seasons = [...new Set(archive.tournaments.map((row) => row.season))];
  const formats = [...new Set(archive.tournaments.flatMap((row) => row.formats))];
  fillSelect(byId("hubKind"), kinds, kinds.map(kindName));
  fillSelect(byId("hubSeason"), seasons);
  fillSelect(byId("hubFormat"), formats, formats.map(formatName));
  const selectTab = (name) => {
    const matrix = byId("tournamentCrosstable");
    if (name === "tables" && !matrix.children.length) renderCrosstable(matrix, tournamentMatches);
    byId("tournamentTabs").querySelectorAll("button").forEach((tab) => {
      const active = tab.dataset.tab === name;
      tab.classList.toggle("active", active);
      tab.setAttribute("aria-selected", String(active));
      tab.tabIndex = active ? 0 : -1;
    });
    byId("tournamentView").querySelectorAll(".tab-panel").forEach((panel) => {
      const active = panel.dataset.panel === name; panel.hidden = !active; panel.classList.toggle("active", active);
    });
  };
  let activeTournament, tournamentMatches, matchFields, renderedFilters;
  const matchFacets = [
    ["stage", "Стадия", "Все стадии", game => [game.stage]],
    ["player", "Игрок", "Все игроки", game => (game.sides || []).flat()],
    ["format", "Формат", "Все форматы", game => [game.format], formatName],
    ["league", "Лига / группа", "Все лиги / группы", game => [game.league]],
  ];
  const matchFilterParams = () => new URLSearchParams(matchFields
    .filter(({ field }) => field.value).map(({ key, field }) => [key, field.value]));
  const goToTab = tab => { if (activeTournament) location.hash = tournamentHref(activeTournament, tab, null, matchFilterParams()); };
  byId("tournamentTabs").addEventListener("click", (event) => { const tab = event.target.closest("button[data-tab]"); if (tab) goToTab(tab.dataset.tab); });
  byId("tournamentTabs").addEventListener("keydown", (event) => {
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
    const tabs = [...byId("tournamentTabs").querySelectorAll("button[data-tab]")];
    const current = tabs.indexOf(document.activeElement);
    if (current < 0) return;
    event.preventDefault();
    const next = event.key === "Home" ? 0 : event.key === "End" ? tabs.length - 1 : (current + (event.key === "ArrowRight" ? 1 : -1) + tabs.length) % tabs.length;
    selectTab(tabs[next].dataset.tab);
    goToTab(tabs[next].dataset.tab);
    tabs[next].focus();
  });
  const applyMatchFilters = () => {
    const params = matchFilterParams();
    history.replaceState(null, "", tournamentHref(activeTournament, "matches", null, params));
    renderTournamentMatches(activeTournament, params);
    updateShareLink();
  };
  const buildMatchFilters = () => {
    const box = byId("tournamentMatchFilters");
    box.replaceChildren();
    matchFields = [];
    for (const [key, label, all, valuesOf, display] of matchFacets) {
      const values = [...new Set(tournamentMatches.flatMap(valuesOf).filter(Boolean))].sort((a, b) => a.localeCompare(b, "ru"));
      if (!values.length) continue;
      const wrapper = make("label"), field = make("select");
      fillSelect(field, ["", ...values], [all, ...values.map(value => display ? display(value) : value)]);
      wrapper.append(make("span", "", label), field);
      field.addEventListener("change", applyMatchFilters);
      box.append(wrapper);
      matchFields.push({ key, field, valuesOf });
    }
    box.append(button("Сбросить", () => {
      matchFields.forEach(({ field }) => { field.value = ""; });
      applyMatchFilters();
    }, "protocol-button"));
    renderedFilters = undefined;
  };
  const renderTournamentMatches = (row, params) => {
    const signature = params.toString();
    if (signature === renderedFilters) return;
    renderedFilters = signature;
    const shown = new Set(tournamentMatches.filter(game => matchFields.every(({ field, valuesOf }) =>
      !field.value || valuesOf(game).includes(field.value))).map(game => game.ref));
    byId("tournamentMatchCount").textContent = `${shown.size} из ${tournamentMatches.length} матчей`;
    byId("tournamentMatchEmpty").hidden = shown.size !== 0;
    byId("tournamentStageGroups").replaceChildren(...row.stages.flatMap((stage) => {
      const refs = stage.match_refs.filter(ref => shown.has(ref));
      if (!refs.length) return [];
      const section = make("section", "stage-group"), heading = make("div", "section-heading"), copy = make("div");
      copy.append(make("p", "eyebrow", "Стадия турнира"), make("h4", "", stage.name));
      heading.append(copy, make("p", "", `${refs.length} матчей`));
      const feed = make("div", "match-feed compact-feed");
      feed.append(...refs.map(ref => matchCard(matchMap.get(ref))));
      section.append(heading, feed); return [section];
    }));
    byId("tournamentView").querySelectorAll("a[data-match-ref]").forEach(link => {
      link.href = tournamentHref(row, link.dataset.matchView, link.dataset.matchRef, params);
    });
  };
  const renderResearch = (row) => {
    const panel = byId("tournamentResearch");
    const note = data.research?.[row.id];
    panel.replaceChildren();
    panel.hidden = !note && !row.editor_note;
    if (row.editor_note) panel.append(make("p", "panel-note", `Примечание редактора: ${row.editor_note}`));
    if (!note) return;
    const cited = new Map();
    const appendCitations = (node, ids) => {
      for (const id of new Set(ids || [])) {
        if (!Object.hasOwn(note.sources, id)) continue;
        const source = note.sources[id];
        const safeUrl = safeExternalUrl(source.url);
        if (!safeUrl) continue;
        if (!cited.has(id)) cited.set(id, { source, safeUrl, number: cited.size + 1 });
        const link = make("a", "research-citation", `[${cited.get(id).number}]`);
        link.href = safeUrl;
        link.setAttribute("aria-label", `Источник ${cited.get(id).number}: ${source.locator || "оригинальная публикация"}`);
        node.append(" ", link);
      }
    };
    panel.append(make("h3", "", "О турнире и его итогах"));
    const summary = make("p", "", note.summary_ru);
    appendCitations(summary, note.summary_sources);
    panel.append(summary);
    if (note.placements.length) {
      const places = make("ul", "research-placements");
      for (const placement of note.placements) {
        const league = placement.league ? `${placement.league} · ` : "";
        const item = make("li", "", `${league}${placement.place}-е место — ${names(placement.participants)}`);
        appendCitations(item, placement.sources);
        places.append(item);
      }
      panel.append(places);
    }
    if (note.coverage_note_ru) {
      const coverage = make("p", "panel-note", note.coverage_note_ru);
      appendCitations(coverage, note.coverage_sources);
      panel.append(coverage);
    }
    if (cited.size) {
      const details = make("details", "research-sources"), list = make("ol");
      details.append(make("summary", "", "Источники"), list);
      const sourceLabels = {
        group_topic_opening_live: "Анонс или регламент группы VK",
        group_wall_post_cached: "Пост группы VK (архивная копия)",
        archived_vk_match_report: "Протокол VK (архивная копия)",
        vk_match_report_live: "Протокол в обсуждении VK",
        archived_wiki: "Архив вики",
      };
      for (const { source, safeUrl } of cited.values()) {
        const item = make("li");
        const link = make("a", "", sourceLabels[source.type] || "Оригинальная публикация");
        link.href = safeUrl;
        item.append(link);
        if (source.locator) item.append(` — ${source.locator}`);
        if (source.evidence) item.append(make("blockquote", "", source.evidence));
        list.append(item);
      }
      panel.append(details);
    }
  };

  const renderTournament = (row) => {
    tournamentMatches = row.match_refs.map((ref) => matchMap.get(ref)).filter(Boolean);
    buildMatchFilters();
    byId("tournamentEyebrow").textContent = row.kind_label;
    byId("tournamentTitle").textContent = row.name;
    byId("tournamentSeason").textContent = row.season;
    byId("tournamentDescription").textContent = row.description;
    renderResearch(row);
    const facts = byId("tournamentFacts"); facts.replaceChildren();
    row.facts.forEach((fact) => { const cell = make("div"); cell.append(make("dt", "", fact.label), make("dd", "", fact.value)); facts.append(cell); });
    byId("tournamentCoverage").textContent = `${tournamentMatches.length} матчей, ${row.stages.length} стадий и ${row.source_pages.length} исходных страниц. Даты в сохранённых источниках отсутствуют; неизвестные детали не восстанавливаются по догадке.`;
    byId("tournamentStages").replaceChildren(...row.stages.map((stage) => {
      const item = make("div", "stage-summary"); item.append(make("strong", "", stage.name), make("span", "", `${stage.match_refs.length} матчей`)); return item;
    }));
    byId("tournamentRecent").replaceChildren(...tournamentMatches.slice(0, 6).map(matchCard));

    renderStandings("tournamentTablesContent", row.standing_refs);
    byId("tournamentCrosstable").replaceChildren();
    renderBracket(row);
    renderPlayers("tournamentPlayersContent", row.player_names.map(findPlayer).filter(Boolean));
  };

  const metricGrid = (entries) => {
    const grid = make("div", "dossier-metrics");
    entries.forEach(([label, value]) => {
      const cell = make("div"); cell.append(make("strong", "", value), make("span", "", label)); grid.append(cell);
    });
    return grid;
  };
  const duelLink = (first, second, label) => {
    const link = make("a", "dossier-chip", label);
    link.href = duelHref(first, second);
    return link;
  };
  const renderDuel = () => {
    const first = byId("duelFirst").value, second = byId("duelSecond").value;
    const result = byId("duelResult");
    result.replaceChildren();
    const empty = (message) => { result.append(make("p", "empty-state", message)); return []; };
    if (!first || !second) return empty("Выберите два ника из протоколов 1×1.");
    if (first === second) return empty("Выберите два разных ника.");
    const games = soloMatches.filter(game => game.sides.some(side => side[0] === first) && game.sides.some(side => side[0] === second));
    if (!games.length) return empty("В архиве нет очных матчей 1×1 для этой пары.");
    const wins = [0, 0], points = [0, 0];
    let draws = 0, technical = 0, overtime = 0;
    games.forEach(game => {
      const scores = effectiveScores(game);
      const index = game.sides[0][0] === first ? 0 : 1;
      const left = scores[index], right = scores[1 - index];
      points[0] += left; points[1] += right;
      if (left === right) draws++;
      else wins[left > right ? 0 : 1]++;
      technical += Number(Boolean(game.technical));
      overtime += Number(game.phase === "overtime");
    });
    const summary = make("article", "dossier duel-summary"), title = make("h3");
    title.append(playerLink(first), document.createTextNode(" — "), playerLink(second));
    summary.append(title, metricGrid([["Матчей", games.length], ["Победы / ничьи / победы", `${wins[0]}–${draws}–${wins[1]}`],
      ["Очки по протоколам", `${points[0]}:${points[1]}`], ["Овертаймы / технические", `${overtime} / ${technical}`]]));
    const feed = make("div", "match-feed");
    games.forEach(game => feed.append(matchCard(game, duelHref(first, second, game.ref))));
    result.append(summary, feed);
    return games;
  };
  ["duelFirst", "duelSecond"].forEach(id => {
    fillSelect(byId(id), soloPlayers);
    byId(id).addEventListener("change", () => {
      history.replaceState(null, "", duelHref(byId("duelFirst").value, byId("duelSecond").value));
      renderDuel();
      updateShareLink();
    });
  });

  const dossier = (row, full) => {
    const root = make("article", "dossier"), head = make("header", "dossier-head");
    head.append(make("span", "dossier-initials", String(row.player).replace(/[^\p{L}\p{N}]/gu, "").slice(0, 2).toUpperCase() || "?"));
    const title = make("div"), heading = make("h2", "", row.player);
    heading.id = full ? "playerTitle" : "playerModalTitle";
    heading.tabIndex = -1;
    const identity = make("p", "", row.canonical_player ? `Каталог: ${row.canonical_player}` : row.identity_status);
    if (row.catalog_slug) identity.replaceChildren(catalogLink({ nick: row.canonical_player }, `Каталог: ${row.canonical_player}`));
    title.append(heading, identity);
    if (row.aliases?.length) title.append(make("p", "player-aliases", `Алиасы: ${row.aliases.join(", ")}`));
    head.append(title);
    const stats = row.stats;
    root.append(head, metricGrid([["Матчей", stats.matches], ["Побед", stats.wins], ["Ничьих", stats.draws], ["Поражений", stats.losses], ["Очки", stats.points_for], ["Пропущено", stats.points_against], ["±", `${stats.point_diff > 0 ? "+" : ""}${stats.point_diff}`], ["Овертаймы", stats.overtime]]),
      make("p", "panel-note", "Сводка по исходному нику включает технические результаты. В командном матче очки и результат стороны засчитываются каждому её участнику."));
    const tournaments = make("section", "dossier-section"), chips = make("div", "dossier-chips");
    tournaments.append(make("h3", "", "Турниры"));
    row.tournament_ids.forEach((id) => {
      const tournament = tournamentMap.get(id); if (!tournament) return;
      const count = row.match_refs.filter((ref) => tournament.match_refs.includes(ref)).length;
      const chip = make("a", "dossier-chip", `${tournament.name} · ${count}`); chip.href = tournamentHref(tournament); chips.append(chip);
    });
    tournaments.append(chips); root.append(tournaments);
    const rivals = make("section", "dossier-section"), rivalGrid = make("div", "rival-grid");
    const soloRivals = new Map();
    soloMatches.forEach(game => {
      const index = game.sides.findIndex(side => side[0] === row.player);
      if (index < 0) return;
      const opponent = game.sides[1 - index][0];
      soloRivals.set(opponent, (soloRivals.get(opponent) || 0) + 1);
    });
    rivals.append(make("h3", "", "Соперники 1×1"));
    [...soloRivals].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0], "ru"))
      .slice(0, full ? 12 : 4).forEach(([opponent, count]) => {
        const card = make("div", "rival-card");
        card.append(playerLink(opponent), make("span", "", `Матчей: ${count}`), duelLink(row.player, opponent, `Сравнить с ${opponent}`));
        rivalGrid.append(card);
      });
    if (soloRivals.size) rivals.append(rivalGrid, duelLink(row.player, "", "Выбрать соперника"));
    else rivals.append(make("p", "panel-note", "Нет индивидуальных матчей 1×1 в архиве."));
    root.append(rivals);
    const history = make("section", "dossier-section"), feed = make("div", "match-feed compact-feed");
    const historyMatches = row.match_refs.map((ref) => matchMap.get(ref)).filter(Boolean);
    history.append(make("h3", "", full ? "Матчи игрока" : "Матчи из архива"));
    if (full) {
      const filters = make("div", "filter-panel dossier-filters"), label = make("label", "", "Формат матчей"), select = make("select");
      const formats = [...new Set(historyMatches.map(game => game.format))].sort();
      fillSelect(select, ["", ...formats], ["Все форматы", ...formats.map(formatName)]);
      label.append(select); filters.append(label); history.append(filters);
      const renderHistory = () => feed.replaceChildren(...historyMatches.filter(game => !select.value || game.format === select.value).map(matchCard));
      select.addEventListener("change", renderHistory);
      renderHistory();
    } else feed.append(...historyMatches.slice(0, 6).map(matchCard));
    history.append(feed); root.append(history);
    return root;
  };
  const openPlayerQuick = (name) => { const row = findPlayer(name); if (!row) return; byId("playerModalBody").replaceChildren(dossier(row, false)); byId("playerModal").showModal(); };
  const renderPlayerView = (name) => {
    const rows = matchingPlayers(name), box = byId("playerDossier");
    if (rows.length === 1) { box.replaceChildren(dossier(rows[0], true)); return; }
    if (rows.length > 1) {
      const chooser = make("article", "dossier"), title = make("h2", "", name);
      title.id = "playerTitle";
      title.tabIndex = -1;
      chooser.append(title, make("p", "", "В протоколах сохранены несколько исходных ников этого игрока. Выберите досье:"));
      const grid = make("div", "player-grid");
      rows.forEach((row) => grid.append(playerCard(row)));
      chooser.append(grid);
      box.replaceChildren(chooser);
      return;
    }
    box.replaceChildren(make("p", "empty-state", "Игрок с таким ником не найден в архиве ACME."));
  };

  const openProtocol = (game) => {
    const box = byId("protocolBody"), scores = effectiveScores(game), title = make("h2", "", `${names(game.sides?.[0])} — ${names(game.sides?.[1])}`);
    title.id = "protocolTitle";
    box.replaceChildren();
    box.scrollTop = 0;
    byId("protocolModal").scrollTop = 0;
    box.append(title, make("div", "protocol-score", `${scores?.[0] ?? "—"}:${scores?.[1] ?? "—"}`));
    const meta = make("div", "protocol-meta");
    [matchTournament.get(game.ref)?.name || game.tournament, game.season, game.stage, game.league, game.format ? formatName(game.format) : null, game.played_on, game.technical ? "Технический результат" : null, game.phase === "overtime" ? "Овертайм" : null].filter(Boolean).forEach((value) => meta.append(make("span", "", value)));
    box.append(meta);
    if (game.overtime_score) {
      const tied = (game.scores || [0, 0])[0] === (game.scores || [0, 0])[1];
      box.append(make("p", "", `${tied ? "Овертайм" : "Счёт до овертайма"}: ${game.overtime_score[0]}:${game.overtime_score[1]}`));
    }
    if (game.note) box.append(make("p", "", game.note));
    if (game.editor_note) box.append(make("p", "panel-note", `Примечание редактора: ${game.editor_note}`));
    const source = make("section", "protocol-source");
    source.append(make("h3", "", "Сохранённый фрагмент источника"), make("pre", "", game.source_text || "Исходный текст для этого матча не сохранён."));
    if (game.source_locator) source.append(make("p", "", `Позиция: ${game.source_locator}`));
    if (game.source_page) source.append(make("p", "", `Страница источника: ${game.source_page}`));
    box.append(source);
    const links = make("div", "dialog-actions");
    const tournament = matchTournament.get(game.ref);
    if (tournament) {
      const link = make("a", "protocol-button", `Матчи: ${tournament.name}`);
      link.href = tournamentHref(tournament, "matches", null, tournament === activeTournament ? matchFilterParams() : null);
      links.append(link);
    }
    (game.links || []).forEach(([, url]) => {
      const safeUrl = safeExternalUrl(url);
      if (!safeUrl) return;
      const link = make("a", "primary-action", "Открыть источник ↗");
      link.href = safeUrl;
      link.target = "_blank";
      link.rel = "noopener";
      links.append(link);
    });
    if (links.children.length) box.append(links);
    byId("protocolModal").showModal();
  };

  document.querySelectorAll("[data-close]").forEach((node) => node.addEventListener("click", () => byId(node.dataset.close).close()));
  let protocolAddress, protocolOrigin;
  byId("protocolModal").addEventListener("close", () => {
    if (!protocolAddress || location.hash !== protocolAddress || byId("protocolModal").open) return;
    if (history.state?.acmeProtocol) {
      protocolAddress = undefined;
      history.back();
      return;
    }
    const [path, query] = protocolAddress.split("?");
    const params = new URLSearchParams(query);
    params.delete("match");
    history.replaceState(null, "", path + (params.size ? `?${params}` : ""));
    protocolAddress = undefined;
    updateShareLink();
  });
  byId("playerModalBody").addEventListener("click", (event) => {
    if (event.target.closest('a[href^="#/"]')) byId("playerModal").close();
  });
  [byId("protocolModal"), byId("playerModal")].forEach((dialog) => dialog.addEventListener("click", (event) => {
    if (event.target !== dialog) return;
    const rect = dialog.getBoundingClientRect();
    if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) dialog.close();
  }));

  const filters = { search: byId("acmeSearch"), tournament: byId("tournamentFilter"), season: byId("seasonFilter"), format: byId("formatFilter") };
  const matchTournaments = [...new Set(matches.map((row) => row.tournament))], matchSeasons = [...new Set(matches.map((row) => row.season))], matchFormats = [...new Set(matches.map((row) => row.format))];
  fillSelect(filters.tournament, matchTournaments); fillSelect(filters.season, matchSeasons); fillSelect(filters.format, matchFormats, matchFormats.map(formatName));
  const filteredMatches = () => {
    const query = fold(filters.search.value.trim());
    return matches.filter((game) => {
      if (filters.tournament.value && game.tournament !== filters.tournament.value) return false;
      if (filters.season.value && game.season !== filters.season.value) return false;
      if (filters.format.value && game.format !== filters.format.value) return false;
      return !query || fold([game.tournament, game.season, game.stage, game.league, game.note, game.editor_note, matchTournament.get(game.ref)?.name, names(game.sides?.[0]), names(game.sides?.[1])].join(" ")).includes(query);
    });
  };
  const renderFeed = () => {
    const rows = filteredMatches();
    byId("matchFeed").replaceChildren(...rows.map(matchCard));
    byId("matchCount").textContent = `${rows.length} матчей · показаны все`;
    byId("emptyState").hidden = rows.length !== 0; byId("matchFeed").hidden = rows.length === 0;
  };
  const careerButtons = [...document.querySelectorAll("[data-career-sort]")];
  const careerKeys = careerButtons.map(node => node.dataset.careerSort);
  const defaultDirection = key => key === "player" ? "asc" : "desc";
  const careerSort = params => {
    const sort = careerKeys.includes(params.get("sort")) ? params.get("sort") : "points_for";
    const dir = params.get("dir");
    return [sort, ["asc", "desc"].includes(dir) ? dir : defaultDirection(sort)];
  };
  const renderCareer = params => {
    const [sort, dir] = careerSort(params);
    const rows = [...(data.leaders || [])];
    rows.sort((a, b) => (dir === "asc" ? 1 : -1) * (sort === "player"
      ? a.player.localeCompare(b.player, "ru") : a[sort] - b[sort]));
    careerButtons.forEach(node => {
      if (node.dataset.careerSort === sort) node.parentElement.setAttribute("aria-sort", dir === "asc" ? "ascending" : "descending");
      else node.parentElement.removeAttribute("aria-sort");
    });
    byId("careerCount").textContent = `${rows.length} ников`;
    byId("leadersBody").replaceChildren(...rows.map((row, index) => {
      const tr = make("tr");
      const nickname = make("td");
      nickname.append(playerLink(row.player, "inline-player"));
      tr.append(make("td", "leader-rank", index + 1), nickname,
        ...[row.matches, row.wins, row.losses, row.points_for,
          `${row.point_diff > 0 ? "+" : ""}${row.point_diff}`].map(value => make("td", "", value)));
      return tr;
    }));
  };
  careerButtons.forEach(node => node.addEventListener("click", () => {
    const params = new URLSearchParams(location.hash.split("?")[1]);
    const [previous, dir] = careerSort(params);
    const sort = node.dataset.careerSort;
    params.set("sort", sort);
    params.set("dir", previous === sort ? (dir === "asc" ? "desc" : "asc") : defaultDirection(sort));
    history.replaceState(null, "", `#/tables?${params}`);
    renderCareer(params);
    updateShareLink();
  }));

  // Do not infer honors from regular-season ranks, single legs, or bracket labels
  // such as winners/losers finals. Require a recorded, decisive series.
  const finalStages = ["финал", "высшая лига, финал", "финал, вышка", "финал, баскетбол"];
  const thirdStages = ["серия за 3-е место", "матчи за 3-е место"];
  const seenHonors = new Set();
  const honorRows = [];
  archive.tournaments.forEach(tournament => {
    if (!["league", "team", "cup"].includes(tournament.kind)) return;
    tournament.series_refs.map(ref => seriesMap.get(ref)).forEach(series => {
      const stage = fold(series.stage);
      const final = finalStages.includes(stage);
      if ((!final && !thirdStages.includes(stage)) || series.source_type !== "series" ||
          !series.complete || !series.winner || series.wins[series.winner.side] < 3) return;
      const games = series.match_refs.map(ref => matchMap.get(ref));
      const urls = games.map(game => game ? primaryLink(game) : "");
      if (urls.some(url => !url)) return;
      const winner = series.winner.side;
      const orderedSides = [series.sides[winner], series.sides[1 - winner]];
      // Wiki and VK can carry the same season under different tournament names.
      // Compare exact original names and every score, oriented from the winner.
      const signature = JSON.stringify([tournament.season, tournament.kind, final,
        orderedSides.map(side => [...side].sort()), series.legs.map(leg => [leg.scores[winner], leg.scores[1 - winner]])]);
      if (seenHonors.has(signature)) return;
      seenHonors.add(signature);
      for (const [index, side] of (final ? orderedSides : orderedSides.slice(0, 1)).entries()) {
        const tr = make("tr");
        const event = make("td");
        const eventLink = make("a", "inline-player", `${tournament.name} · ${series.stage}`);
        eventLink.href = tournamentHref(tournament, "bracket");
        event.append(eventLink);
        const people = make("td");
        people.append(nameLine(side));
        const proof = make("td");
        proof.append(matchLink(games[0], "matches", "Протокол", "honor-protocol"));
        [...new Set(urls)].forEach((sourceUrl, i) => {
          const link = make("a", "honor-source", i ? `Источник ${i + 1} ↗` : "Источник ↗");
          link.href = sourceUrl;
          link.target = "_blank";
          link.rel = "noopener";
          proof.append(link);
        });
        tr.append(event, make("td", "", final ? index + 1 : 3), people, proof);
        honorRows.push(tr);
      }
    });
  });
  byId("hofBody").replaceChildren(...honorRows);
  byId("honorCount").textContent = `${honorRows.length} призовых мест`;
  byId("hofEmpty").hidden = honorRows.length !== 0;
  byId("hofTable").hidden = honorRows.length === 0;

  const standingsList = byId("standingsList");
  byId("standingsCount").textContent = `${(data.standings || []).length} таблиц`;
  (data.standings || []).forEach((standing) => standingsList.append(standingCard(standing)));
  const icons = { vk: "VK", wiki: "W", api: "SC" };
  (data.sources?.groups || []).forEach((group) => {
    const card = make("article", "source-card");
    card.append(make("span", "source-icon", icons[group.kind] || "SRC"), make("h3", "", group.name), make("p", "", "Матчи с прямой ссылкой на опубликованный протокол."), make("strong", "", group.matches), make("span", "", "матчей в архиве"));
    byId("sourceGroups").append(card);
  });
  (data.sources?.report || []).forEach((source) => {
    const tr = make("tr"), imported = source.status === "imported";
    tr.append(make("td", "", source.source), make("td", "", source.tournament || "—"), make("td", imported ? "status-imported" : "status-unavailable", imported ? "Импортирован" : "Недоступен"), make("td", "", source.matches ?? "—"));
    byId("sourceRows").append(tr);
  });
  byId("unknownPlayers").textContent = data.review?.unknown_players ?? 0;
  byId("sourceConflicts").textContent = data.review?.source_conflicts ?? 0;
  byId("reviewRows").textContent = data.review?.rows ?? 0;
  const featuredLink = primaryLink(data.featured || {});
  if (featuredLink) { byId("featuredSource").href = featuredLink; byId("featuredSource").target = "_blank"; byId("featuredSource").rel = "noopener"; }

  const shelves = {
    tournaments: { nodes: ["tournamentHub"], title: "hubTitle", fields: { search: "hubSearch", kind: "hubKind", season: "hubSeason", format: "hubFormat" }, render: renderTournamentHub, reset: "resetHubFilters" },
    players: { nodes: ["players"], title: "playersTitle", fields: { search: "playerSearch", sort: "playerSort", identity: "playerIdentity" }, defaults: { sort: "matches" }, render: renderPlayerCatalog, reset: "resetPlayerFilters" },
    h2h: { nodes: ["duelView"], title: "duelTitle" },
    matches: { nodes: ["archive"], title: "archiveTitle", fields: { search: "acmeSearch", tournament: "tournamentFilter", season: "seasonFilter", format: "formatFilter" }, render: renderFeed, reset: "resetFilters" },
    tables: { nodes: ["archiveTables"], title: "leadersTitle", render: renderCareer },
    hof: { nodes: ["hof"], title: "hofTitle" },
    sources: { nodes: ["sources", "reviewQueue"], title: "sourcesTitle" },
  };
  const legacy = { archive: ["matches"], players: ["players"], standings: ["tables", "standingsTitle"], sources: ["sources"], reviewQueue: ["sources", "reviewTitle"] };
  const nav = [...document.querySelectorAll(".nav-btn[data-section]")];
  const header = document.querySelector("body > header");
  const updateScrollPadding = () => document.documentElement.style.setProperty("--archive-header-height", `${header.offsetHeight}px`);
  new ResizeObserver(updateScrollPadding).observe(header);
  updateScrollPadding();
  let currentShelf, filterTimer;
  const shelfHref = (section) => {
    const shelf = shelves[section], params = new URLSearchParams();
    Object.entries(shelf.fields || {}).forEach(([key, id]) => {
      const value = byId(id).value;
      if (value && value !== shelf.defaults?.[key]) params.set(key, value);
    });
    return `#/${section}${params.size ? `?${params}` : ""}`;
  };
  const updateShareLink = () => {
    byId("currentViewLink").href = location.hash ? location.href : "#/tournaments";
    byId("copyViewStatus").textContent = "";
  };
  Object.entries(shelves).forEach(([section, shelf]) => {
    if (!shelf.fields) return;
    const fields = Object.values(shelf.fields).map(byId);
    const apply = (delayed = false) => {
      history.replaceState(null, "", shelfHref(section));
      updateShareLink();
      clearTimeout(filterTimer);
      if (delayed) filterTimer = setTimeout(shelf.render, 120);
      else shelf.render();
    };
    fields.forEach((field) => {
      const search = field.type === "search";
      if (search) field.setAttribute("aria-keyshortcuts", "/");
      field.addEventListener(search ? "input" : "change", () => apply(search && section === "matches"));
    });
    byId(shelf.reset).addEventListener("click", () => {
      Object.entries(shelf.fields).forEach(([key, id]) => { byId(id).value = shelf.defaults?.[key] || ""; });
      apply(); byId(shelf.fields.search).focus();
    });
  });
  byId("copyViewLink").addEventListener("click", async () => {
    const url = byId("currentViewLink").href;
    try {
      await navigator.clipboard.writeText(url);
      byId("copyViewStatus").textContent = "Ссылка скопирована.";
    } catch (_) {
      byId("copyViewStatus").textContent = "Скопируйте адрес ссылки вручную.";
    }
  });
  document.addEventListener("keydown", (event) => {
    const search = shelves[currentShelf]?.fields?.search;
    if (event.key !== "/" || event.altKey || event.ctrlKey || event.metaKey || !search ||
        event.target.closest("input,select,textarea,[contenteditable],dialog")) return;
    event.preventDefault();
    byId(search).focus();
  });
  document.querySelector(".skip-link").addEventListener("click", (event) => {
    event.preventDefault();
    reveal("mainContent");
  });

  const reveal = (id) => {
    const element = byId(id);
    if (!element) return;
    element.scrollIntoView({ block: "start", behavior: "instant" });
    element.focus({ preventScroll: true });
  };
  const renderRoute = () => {
    clearTimeout(filterTimer);
    protocolAddress = undefined;
    [byId("protocolModal"), byId("playerModal")].forEach((dialog) => { if (dialog.open) dialog.close(); });
    const hash = location.hash;
    const [route, query] = hash.startsWith("#/") ? hash.slice(2).split("?", 2) : [""];
    const params = new URLSearchParams(query);
    const slash = route.indexOf("/");
    const section = slash < 0 ? route : route.slice(0, slash);
    let value = slash < 0 ? "" : route.slice(slash + 1);
    try { value = decodeURIComponent(value); } catch (_) { value = ""; }
    const tournament = section === "tournament" && tournamentMap.get(value);
    const player = section === "player" && Boolean(value);
    const changed = tournament !== activeTournament || byId("tournamentView").hidden;
    const legacyRoute = Object.hasOwn(legacy, hash.slice(1)) ? legacy[hash.slice(1)] : [];
    currentShelf = tournament || player ? null : legacyRoute[0] || (Object.hasOwn(shelves, section) ? section : "tournaments");
    Object.entries(shelves).forEach(([key, shelf]) => {
      shelf.nodes.forEach(id => { byId(id).hidden = currentShelf !== key; });
    });
    nav.forEach(link => {
      const active = link.dataset.section === (currentShelf || (tournament ? "tournaments" : "players"));
      link.classList.toggle("active", active);
      if (active) link.setAttribute("aria-current", "page");
      else link.removeAttribute("aria-current");
    });
    byId("tournamentView").hidden = !tournament;
    byId("playerView").hidden = !player;
    activeTournament = tournament;
    updateShareLink();
    if (tournament) {
      byId("tournamentView").querySelector(".back-link").href = shelfHref("tournaments");
      if (changed) renderTournament(tournament);
      matchFields.forEach(({ key, field }) => {
        field.value = params.get(key) || "";
        if (field.selectedIndex < 0) field.value = "";
      });
      renderTournamentMatches(tournament, matchFilterParams());
      const view = params.get("view");
      selectTab(["matches", "tables", "bracket", "players"].includes(view) ? view : "overview");
      document.title = `${tournament.name} • ACME Basketball • NST`;
      if (changed) reveal("tournamentTitle");
      const ref = params.get("match");
      if (matchTournament.get(ref) === tournament && matchMap.has(ref)) {
        protocolAddress = hash;
        openProtocol(matchMap.get(ref));
      }
    } else if (player) {
      byId("playerView").querySelector(".back-link").href = shelfHref("players");
      renderPlayerView(value);
      document.title = `${value} • ACME Basketball • NST`;
      reveal("playerTitle");
    } else {
      const shelf = shelves[currentShelf];
      Object.entries(shelf.fields || {}).forEach(([key, id]) => {
        const field = byId(id), fallback = shelf.defaults?.[key] || "";
        field.value = params.get(key) ?? fallback;
        if (field.tagName === "SELECT" && field.selectedIndex < 0) field.value = fallback;
      });
      shelf.render?.(params);
      let duelGame;
      if (currentShelf === "h2h") {
        [["duelFirst", "p1"], ["duelSecond", "p2"]].forEach(([id, key]) => {
          const value = params.get(key);
          byId(id).value = soloPlayers.includes(value) ? value : "";
        });
        duelGame = renderDuel().find(game => game.ref === params.get("match"));
      }
      document.title = "ACME Basketball • Архив турниров • NST";
      if (hash && hash !== "#mainContent") reveal(legacyRoute[1] || shelf.title);
      if (duelGame) {
        protocolAddress = hash;
        openProtocol(duelGame);
      }
    }
  };
  document.addEventListener("click", (event) => {
    const link = event.target.closest("a[data-match-ref]");
    if (!link || event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey ||
        event.shiftKey || event.altKey || link.hash === location.hash) return;
    event.preventDefault();
    // Keep the real href for copying/opening in another tab. Only an in-page
    // activation has a previous view to return to when the dialog closes.
    protocolOrigin = { hash: location.hash, link };
    history.pushState({ acmeProtocol: true }, "", link.hash);
    renderRoute();
  });
  window.addEventListener("hashchange", () => {
    renderRoute();
    if (protocolOrigin && location.hash === protocolOrigin.hash) {
      const { link } = protocolOrigin;
      const replacement = link.isConnected && link.getClientRects().length ? link :
        [...document.querySelectorAll(`a[data-match-ref="${CSS.escape(link.dataset.matchRef)}"]`)]
          .find(candidate => candidate.getClientRects().length);
      replacement?.focus();
      protocolOrigin = undefined;
    }
  });
  renderRoute();
})();

// Сохраняем адрес карточки при переходе между вариантами архива.
if (typeof window !== 'undefined' && typeof document !== 'undefined') {
  const link = document.getElementById('compactArchive');
  if (link) {
    const syncRoute = () => { link.hash = window.location.hash; };
    syncRoute();
    window.addEventListener('hashchange', syncRoute);
  }
}
