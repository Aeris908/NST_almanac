(() => {
  "use strict";

  const data = typeof ACME !== "undefined" ? ACME : {};
  const archive = data.archive || { tournaments: [], series: [], players: [] };
  const matches = data.matches || [];
  const matchMap = new Map(matches.map((row) => [row.ref, row]));
  const tournamentMap = new Map(archive.tournaments.map((row) => [row.id, row]));
  const seriesMap = new Map(archive.series.map((row) => [row.ref, row]));
  const players = archive.players || [];
  const playerMap = new Map(players.map((row) => [row.player, row]));
  const canonicalPlayers = new Map();
  players.forEach((row) => {
    if (!row.canonical_player) return;
    if (!canonicalPlayers.has(row.canonical_player)) canonicalPlayers.set(row.canonical_player, []);
    canonicalPlayers.get(row.canonical_player).push(row);
  });
  const standingMap = new Map((data.standings || []).map((row) => [row.ref, row]));
  const rememberMatch = (row) => {
    const existing = matchMap.get(row.ref);
    if (!existing) { matchMap.set(row.ref, row); return row; }
    const loaded = !existing.lazy_url;
    Object.assign(existing, row);
    if (loaded) delete existing.lazy_url;
    return existing;
  };
  const rememberDetails = (row) => {
    (row.matches || []).forEach(rememberMatch);
    (row.series || []).forEach((item) => seriesMap.set(item.ref, item));
  };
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
    if (game.scores_final) return game.scores || [0, 0];
    if (game.display_scores) return game.display_scores;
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
  const tournamentHref = (row) => `#/tournament/${encodeURIComponent(row.id)}`;
  const playerHref = (name) => `#/player/${encodeURIComponent(name)}`;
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
  const record = (value) => value !== null && typeof value === "object" && !Array.isArray(value)
    && !["__proto__", "prototype", "constructor"].some((key) => Object.hasOwn(value, key));
  const text = (value) => typeof value === "string";
  const texts = (value) => Array.isArray(value) && value.every(text);
  const number = (value) => typeof value === "number" && Number.isFinite(value);
  const pair = (value) => Array.isArray(value) && value.length === 2 && value.every((cell) => cell === null || number(cell));
  const sides = (value) => Array.isArray(value) && value.length === 2 && value.every(texts);
  const optional = (row, key, check) => !Object.hasOwn(row, key) || row[key] === null || check(row[key]);
  const matchShape = (row) => record(row) && text(row.ref) && row.ref.length > 0
    && sides(row.sides) && pair(row.scores)
    && optional(row, "display_scores", pair) && optional(row, "overtime_score", pair)
    && (!Object.hasOwn(row, "scores_final") || typeof row.scores_final === "boolean")
    && optional(row, "links", (value) => Array.isArray(value)
      && value.every((link) => Array.isArray(link) && link.length === 2 && link.every(text)));
  const rowsShape = (rows, check) => Array.isArray(rows) && rows.every(check);
  const sameRefs = (refs, rows) => texts(refs) && new Set(refs).size === refs.length
    && rows.length === refs.length && new Set(rows.map((row) => row.ref)).size === refs.length
    && rows.every((row) => refs.includes(row.ref));
  const historyShape = (row) => rowsShape(row.matches, matchShape) && sameRefs(row.match_refs, row.matches);
  const winnerShape = (winner) => record(winner) && [0, 1].includes(winner.side) && texts(winner.names);
  const seriesShape = (row) => record(row) && text(row.ref) && row.ref.length > 0
    && text(row.round) && typeof row.complete === "boolean" && sides(row.sides) && pair(row.wins)
    && optional(row, "stage", text) && optional(row, "league", text)
    && optional(row, "winner", winnerShape) && optional(row, "aggregate", pair)
    && rowsShape(row.legs, (leg) => record(leg) && text(leg.ref) && leg.ref.length > 0
      && number(leg.index) && Number.isInteger(leg.index) && leg.index > 0 && pair(leg.scores));
  const bracketShape = (bracket, seriesRefs) => record(bracket) && text(bracket.name)
    && text(bracket.note) && ["tree", "list"].includes(bracket.mode)
    && rowsShape(bracket.rounds, (round) => record(round) && text(round.name) && texts(round.series)
      && round.series.every((ref) => seriesRefs.has(ref)))
    && rowsShape(bracket.links, (link) => record(link) && text(link.from) && text(link.to)
      && [0, 1].includes(link.side) && seriesRefs.has(link.from) && seriesRefs.has(link.to));
  const fullText = (row) => Object.hasOwn(row, "source_text") && (row.source_text === null || text(row.source_text));
  const statsShape = (row, keys) => record(row) && keys.every((key) => number(row[key]));
  const chunkShape = (row, kind, item) => {
    if (!record(row) || Object.hasOwn(row, "lazy_url")) return false;
    if (kind === "index") return rowsShape(row.matches, matchShape)
      && new Set(row.matches.map((game) => game.ref)).size === row.matches.length
      && (!number(item.count) || row.matches.length === item.count);
    if (kind === "protocol") return matchShape(row) && row.ref === item.ref && fullText(row);
    if (kind === "standing") return row.ref === item.ref && rowsShape(row.rows, record) && fullText(row);
    if (!historyShape(row)) return false;
    if (kind === "tournament") {
      if (row.id !== item.id || ![row.name, row.season, row.kind, row.kind_label, row.format_label, row.description].every(text)
          || ![row.formats, row.source_pages, row.standing_refs, row.player_names].every(texts)
          || !rowsShape(row.facts, (fact) => record(fact) && text(fact.label)
            && (text(fact.value) || number(fact.value)))
          || !rowsShape(row.stages, (stage) => record(stage) && text(stage.name) && texts(stage.match_refs)
            && stage.match_refs.every((ref) => row.match_refs.includes(ref)))
          || !rowsShape(row.series, seriesShape) || !sameRefs(row.series_refs, row.series)) return false;
      // Игра серии должна быть в этом чанке, а не случайно в общем matchMap.
      const matchRefs = new Set(row.match_refs);
      if (!row.series.every((series) => series.legs.every((leg) => matchRefs.has(leg.ref)))) return false;
      const seriesRefs = new Set(row.series_refs);
      return rowsShape(row.brackets, (bracket) => bracketShape(bracket, seriesRefs));
    }
    if (kind === "dossier") return row.player === item.player && texts(row.tournament_ids)
      && optional(row, "aliases", texts) && record(row.tournament_counts)
      && Object.values(row.tournament_counts).every(number)
      && statsShape(row.stats, ["matches", "wins", "draws", "losses", "points_for", "points_against", "point_diff", "overtime"])
      && rowsShape(row.rivals, (rival) => record(rival) && text(rival.player)
        && statsShape(rival, ["matches", "wins", "draws", "losses"]));
    return false;
  };
  // Общий NSTData проверяет лишь объект и не умеет сбрасывать уже успешный {}.
  // ACME хранит обещание отдельно: форма проверяется до кэширования и слияния.
  const chunkRequests = new Map();
  const loadChunk = async (item, kind) => {
    const url = item.lazy_url, key = `${kind}:${url}`;
    let request = chunkRequests.get(key);
    if (!request) {
      request = fetch(url).then((response) => {
        if (!response.ok) throw Error("Ошибка загрузки чанка ACME");
        return response.json();
      }).then((row) => {
        if (!chunkShape(row, kind, item)) throw Error("Неверный формат чанка ACME");
        return row;
      });
      chunkRequests.set(key, request);
    }
    let row;
    try {
      row = await request;
      if (!chunkShape(row, kind, item)) throw Error("Неверный формат чанка ACME");
    } catch (error) {
      if (chunkRequests.get(key) === request) chunkRequests.delete(key);
      throw error;
    }
    Object.assign(item, row);
    delete item.lazy_url;
  };
  let loadGeneration = 0;
  const lazyReady = (item, kind, host, render, current = () => true, title) => {
    if (!item?.lazy_url) { delete host.dataset.loadKey; return true; }
    const key = String(++loadGeneration);
    host.dataset.loadKey = key;
    const active = () => host.isConnected && host.dataset.loadKey === key && current();
    const status = make("p", "data-status", "Загружаем протоколы…");
    status.setAttribute("role", "status");
    host.replaceChildren(status);
    loadChunk(item, kind).then(() => { if (active()) render(); }).catch(() => {
      if (!active()) return;
      status.textContent = "Протоколы не загрузились. Повторите запрос или обновите страницу.";
      host.append(button("Повторить загрузку", () => { if (active()) render(); }, "filter-btn"));
    });
    if (title) {
      const heading = make("h2", "", title.text);
      heading.id = title.id;
      heading.tabIndex = -1;
      host.prepend(heading);
    }
    return false;
  };
  const playerLink = (name, className) => {
    const link = make("a", className || "", name);
    link.href = playerHref(name);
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
  const matchCard = (game) => {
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
    card.append(meta, left, score, right, button("Протокол", () => openProtocol(game), "protocol-button"), source);
    return card;
  };

  const standingCard = (standing) => {
    const details = make("details", "standing-card");
    const summary = make("summary", "", `${standing.tournament} · ${standing.league || standing.stage}`);
    summary.append(make("span", "", standing.season));
    const content = make("div", "standing-content");
    const render = () => {
      if (!lazyReady(standing, "standing", content, render, () => details.open)) return;
      content.replaceChildren(standingTable(standing), button("Исходная таблица", () => openProtocol({
        ...standing, sides: [[standing.league || standing.stage], [standing.tournament]], scores: ["—", "—"], links: [],
      }), "protocol-button"));
    };
    details.append(summary, content);
    details.addEventListener("toggle", () => { if (details.open) render(); });
    if (!standing.lazy_url) render();
    return details;
  };
  const standingTable = (standing) => {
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
        if (key === "label") td.replaceChildren(findPlayer(row[key]) ? playerLink(row[key], "inline-player") : document.createTextNode(row[key]));
        tr.append(td);
      });
      body.append(tr);
    });
    const table = make("table");
    table.append(head, body);
    const scroller = make("div", "table-scroll");
    scroller.append(table);
    return scroller;
  };
  const renderStandings = (target, refs) => {
    const box = byId(target);
    box.replaceChildren();
    const rows = refs || (data.standings || []).map((row) => row.ref);
    rows.forEach((ref) => { const row = standingMap.get(ref); if (row) box.append(standingCard(row)); });
    if (!box.children.length) box.append(make("p", "empty-state", "Для этого турнира исходные таблицы не сохранились."));
  };

  const seriesCard = (row, compact) => {
    const card = make("article", "series-card");
    card.dataset.seriesRef = row.ref;
    const head = make("div", "series-head");
    head.append(make("span", "", row.round), make("span", "", row.complete ? "серия сохранена" : "неполная серия"));
    const sides = make("div", "series-sides");
    row.sides.forEach((side, index) => {
      const sideBox = make("div", `series-side${row.winner?.side === index ? " winner" : ""}`);
      sideBox.append(nameLine(side), make("b", "", row.wins[index]));
      sides.append(sideBox);
    });
    const legs = make("div", "series-legs");
    row.legs.forEach((leg) => {
      const game = matchMap.get(leg.ref) || { ref: leg.ref, sides: row.sides, scores: leg.scores, stage: row.stage, source_text: "", source_locator: leg.ref, source_page: "", links: [] };
      legs.append(button(`${leg.index}. ${leg.scores?.[0] ?? "—"}:${leg.scores?.[1] ?? "—"}`, () => openProtocol(game), "leg-chip"));
    });
    const aggregateText = row.aggregate ? `По серии ${row.aggregate[0]}:${row.aggregate[1]}` : `По сыгранным матчам ${row.wins[0]}:${row.wins[1]} · агрегат источника не подтверждён`;
    card.append(head, sides, legs, make("div", "series-aggregate", aggregateText));
    if (!compact && row.league) card.append(make("small", "", row.league));
    return card;
  };
  const renderBracket = (tournament) => {
    const box = byId("tournamentBracketContent");
    box.replaceChildren();
    if (!tournament.brackets.length) { box.append(make("p", "empty-state", "В сохранённых протоколах нет плей-офф.")); return; }
    tournament.brackets.forEach((bracket) => {
      const group = make("section", "bracket-group");
      const heading = make("div", "bracket-group-head");
      heading.append(make("h4", "", bracket.name), make("span", "", bracket.mode === "tree" ? "Сетка" : "Список серий"));
      group.append(heading, make("p", "bracket-note", bracket.note));
      const rounds = make("div", bracket.mode === "tree" ? "bracket-board" : "series-list");
      bracket.rounds.forEach((round) => {
        const column = make("section", bracket.mode === "tree" ? "bracket-round" : "series-round");
        column.append(make("h5", "", round.name));
        round.series.forEach((ref) => { const row = seriesMap.get(ref); if (row) column.append(seriesCard(row, bracket.mode === "tree")); });
        rounds.append(column);
      });
      group.append(rounds);
      if (bracket.mode === "tree") {
        group.append(make("p", "bracket-connections", bracket.links.map((link) => {
          const from = seriesMap.get(link.from), to = seriesMap.get(link.to);
          return `${names(from?.winner?.names || from?.sides?.[0])} → ${names(to?.sides?.[link.side])}`;
        }).join(" · ")));
      }
      box.append(group);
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
  // Tournament participants still show the complete team. Only the global catalog is paged.
  const renderPlayers = (target, rows) => byId(target).replaceChildren(...rows.map(playerCard));
  const PLAYER_BATCH = 12;
  let catalogRows = [];
  let catalogShown = 0;
  const appendPlayerBatch = (moveFocus = false) => {
    const next = catalogRows.slice(catalogShown, catalogShown + PLAYER_BATCH).map(playerCard);
    if (!next.length && catalogShown) return;
    byId("playersGrid").append(...next);
    catalogShown += next.length;
    const remaining = catalogRows.length - catalogShown;
    byId("playerCount").textContent = `Показано ${catalogShown} из ${catalogRows.length} · всего ников: ${players.length}`;
    byId("playersEmpty").hidden = catalogRows.length !== 0;
    const more = byId("morePlayers");
    more.hidden = remaining === 0;
    more.textContent = `Показать ещё ${Math.min(PLAYER_BATCH, remaining)}`;
    if (moveFocus && next.length) next[0].querySelector("a")?.focus({preventScroll: false});
  };
  const renderPlayerCatalog = () => {
    catalogRows = visiblePlayers();  // Always filter and sort the full archive.
    catalogShown = 0;
    byId("playersGrid").replaceChildren();
    appendPlayerBatch();
  };
  byId("morePlayers").addEventListener("click", () => appendPlayerBatch(document.activeElement === byId("morePlayers")));
  ["playerSearch", "playerSort", "playerIdentity"].forEach((id) => byId(id).addEventListener(byId(id).tagName === "INPUT" ? "input" : "change", renderPlayerCatalog));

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
  ["hubSearch", "hubKind", "hubSeason", "hubFormat"].forEach((id) => byId(id).addEventListener(byId(id).tagName === "INPUT" ? "input" : "change", renderTournamentHub));
  byId("resetHubFilters").addEventListener("click", () => {
    ["hubSearch", "hubKind", "hubSeason", "hubFormat"].forEach((id) => { byId(id).value = ""; });
    renderTournamentHub(); byId("hubSearch").focus();
  });

  const selectTab = (name) => {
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
  byId("tournamentTabs").addEventListener("click", (event) => { const tab = event.target.closest("button[data-tab]"); if (tab) selectTab(tab.dataset.tab); });
  byId("tournamentTabs").addEventListener("keydown", (event) => {
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
    const tabs = [...byId("tournamentTabs").querySelectorAll("button[data-tab]")];
    const current = tabs.indexOf(document.activeElement);
    if (current < 0) return;
    event.preventDefault();
    const next = event.key === "Home" ? 0 : event.key === "End" ? tabs.length - 1 : (current + (event.key === "ArrowRight" ? 1 : -1) + tabs.length) % tabs.length;
    selectTab(tabs[next].dataset.tab);
    tabs[next].focus();
  });
  const renderTournament = (row) => {
    rememberDetails(row);
    const tournamentMatches = row.match_refs.map((ref) => matchMap.get(ref)).filter(Boolean);
    byId("tournamentEyebrow").textContent = row.kind_label;
    byId("tournamentTitle").textContent = row.name;
    byId("tournamentSeason").textContent = row.season;
    byId("tournamentDescription").textContent = row.description;
    const facts = byId("tournamentFacts"); facts.replaceChildren();
    row.facts.forEach((fact) => { const cell = make("div"); cell.append(make("dt", "", fact.label), make("dd", "", fact.value)); facts.append(cell); });
    byId("tournamentCoverage").textContent = `${tournamentMatches.length} матчей, ${row.stages.length} стадий и ${row.source_pages.length} исходных страниц. Даты в сохранённых источниках отсутствуют; неизвестные детали не восстанавливаются по догадке.`;
    byId("tournamentStages").replaceChildren(...row.stages.map((stage) => {
      const item = make("div", "stage-summary"); item.append(make("strong", "", stage.name), make("span", "", `${stage.match_refs.length} матчей`)); return item;
    }));
    byId("tournamentRecent").replaceChildren(...tournamentMatches.slice(0, 6).map(matchCard));
    byId("tournamentMatchCount").textContent = `${tournamentMatches.length} матчей · полная выборка`;
    byId("tournamentStageGroups").replaceChildren(...row.stages.map((stage) => {
      const section = make("section", "stage-group"), heading = make("div", "section-heading"), copy = make("div");
      copy.append(make("p", "eyebrow", "Стадия турнира"), make("h4", "", stage.name));
      heading.append(copy, make("p", "", `${stage.match_refs.length} матчей`));
      const feed = make("div", "match-feed compact-feed");
      feed.append(...stage.match_refs.map((ref) => matchMap.get(ref)).filter(Boolean).map(matchCard));
      section.append(heading, feed); return section;
    }));
    renderStandings("tournamentTablesContainer", row.standing_refs);
    renderBracket(row);
    renderPlayers("tournamentPlayersGrid", row.player_names.map(findPlayer).filter(Boolean));
    selectTab("overview");
  };

  const dossier = (row, full) => {
    const root = make("article", "dossier"), head = make("header", "dossier-head");
    head.append(make("span", "dossier-initials", String(row.player).replace(/[^\p{L}\p{N}]/gu, "").slice(0, 2).toUpperCase() || "?"));
    const title = make("div"), heading = make("h2", "", row.player);
    heading.id = full ? "playerTitle" : "playerModalTitle";
    heading.tabIndex = -1;
    title.append(heading, make("p", "", row.canonical_player ? `Каталог: ${row.canonical_player}` : row.identity_status));
    if (row.aliases?.length) title.append(make("p", "player-aliases", `Алиасы: ${row.aliases.join(", ")}`));
    // Чанк не может перенаправить читателя на другой сайт или за пределы player/.
    if (typeof row.archive_profile === "string" && /^player\/(?:[A-Za-z0-9_-]|%[A-F0-9]{2})+\.html$/.test(row.archive_profile)) {
      let filename = "";
      try { filename = decodeURIComponent(row.archive_profile.slice(7)); } catch (_) { /* Неверный URL: ссылки не будет. */ }
      if (/^[\p{L}\p{N}_-]+\.html$/u.test(filename)) {
        const profile = make("a", "dossier-chip", "Карьера и источники игрока →");
        profile.href = row.archive_profile;
        title.append(profile);
      }
    }
    head.append(title);
    const stats = row.stats, metrics = make("div", "dossier-metrics");
    [["Матчей", stats.matches], ["Побед", stats.wins], ["Ничьих", stats.draws], ["Поражений", stats.losses], ["Очки", stats.points_for], ["Пропущено", stats.points_against], ["±", `${stats.point_diff > 0 ? "+" : ""}${stats.point_diff}`], ["Овертаймы", stats.overtime]].forEach(([label, value]) => {
      const cell = make("div"); cell.append(make("strong", "", value), make("span", "", label)); metrics.append(cell);
    });
    root.append(head, metrics);
    const tournaments = make("section", "dossier-section"), chips = make("div", "dossier-chips");
    tournaments.append(make("h3", "", "Турниры"));
    row.tournament_ids.forEach((id) => {
      const tournament = tournamentMap.get(id); if (!tournament) return;
      const count = row.tournament_counts?.[id] ?? row.match_refs.filter((ref) => tournament.match_refs?.includes(ref)).length;
      const chip = make("a", "dossier-chip", `${tournament.name} · ${count}`); chip.href = tournamentHref(tournament); chips.append(chip);
    });
    tournaments.append(chips); root.append(tournaments);
    const rivals = make("section", "dossier-section"), rivalGrid = make("div", "rival-grid");
    rivals.append(make("h3", "", "Соперники"));
    row.rivals.slice(0, full ? 12 : 4).forEach((rival) => {
      const card = make("div", "rival-card"), link = playerLink(rival.player);
      link.addEventListener("click", () => byId("playerModal").close());
      card.append(link, make("span", "", `${rival.matches} встреч · ${rival.wins}–${rival.draws}–${rival.losses}`)); rivalGrid.append(card);
    });
    rivals.append(rivalGrid); root.append(rivals);
    const history = make("section", "dossier-section"), feed = make("div", "match-feed compact-feed");
    const historyMatches = row.match_refs.map((ref) => matchMap.get(ref)).filter(Boolean);
    history.append(make("h3", "", full ? "Все матчи игрока" : "Последние матчи"));
    feed.append(...(full ? historyMatches : historyMatches.slice(0, 6)).map(matchCard)); history.append(feed); root.append(history);
    return root;
  };
  const openPlayerQuick = (name) => {
    const row = findPlayer(name); if (!row) return;
    const dialog = byId("playerModal"), box = byId("playerModalBody");
    if (!dialog.open) dialog.showModal();
    if (!lazyReady(row, "dossier", box, () => openPlayerQuick(name), () => dialog.open, { id: "playerModalTitle", text: name })) return;
    rememberDetails(row);
    box.replaceChildren(dossier(row, false));
  };
  const renderPlayerView = (name) => {
    const rows = matchingPlayers(name), box = byId("playerDossier");
    if (rows.length === 1) {
      const route = location.hash;
      if (!lazyReady(rows[0], "dossier", box, () => { renderPlayerView(name); reveal("playerTitle"); }, () => location.hash === route, { id: "playerTitle", text: name })) return;
      rememberDetails(rows[0]);
      box.replaceChildren(dossier(rows[0], true)); return;
    }
    delete box.dataset.loadKey;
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
    const dialog = byId("protocolModal"), protocolBox = byId("protocolBody");
    if (!dialog.open) dialog.showModal();
    if (!lazyReady(game, "protocol", protocolBox, () => openProtocol(game), () => dialog.open, {
      id: "protocolTitle", text: `${names(game.sides?.[0])} — ${names(game.sides?.[1])}`,
    })) return;
    const box = byId("protocolBody"), scores = effectiveScores(game), title = make("h2", "", `${names(game.sides?.[0])} — ${names(game.sides?.[1])}`);
    title.id = "protocolTitle";
    box.replaceChildren();
    box.scrollTop = 0;
    byId("protocolModal").scrollTop = 0;
    box.append(title, make("div", "protocol-score", `${scores?.[0] ?? "—"}:${scores?.[1] ?? "—"}`));
    const meta = make("div", "protocol-meta");
    [game.tournament, game.season, game.stage, game.league, game.format ? formatName(game.format) : null, game.played_on, game.technical ? "Технический результат" : null, game.phase === "overtime" ? "Овертайм" : null].filter(Boolean).forEach((value) => meta.append(make("span", "", value)));
    box.append(meta);
    if (game.overtime_score) {
      const tied = (game.scores || [0, 0])[0] === (game.scores || [0, 0])[1];
      box.append(make("p", "", `${tied ? "Овертайм" : "Счёт до овертайма"}: ${game.overtime_score[0]}:${game.overtime_score[1]}`));
    }
    if (game.note) box.append(make("p", "", game.note));
    const source = make("section", "protocol-source");
    source.append(make("h3", "", "Сохранённый фрагмент источника"), make("pre", "", game.source_text || "Исходный текст для этого матча не сохранён."));
    if (game.source_locator) source.append(make("p", "", `Позиция: ${game.source_locator}`));
    if (game.source_page) source.append(make("p", "", `Страница источника: ${game.source_page}`));
    box.append(source);
    const links = make("div", "dialog-actions");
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
  };

  document.querySelectorAll("[data-close]").forEach((node) => node.addEventListener("click", () => byId(node.dataset.close).close()));
  byId("playerModalBody").addEventListener("click", (event) => {
    if (event.target.closest('a[href^="#/"]')) byId("playerModal").close();
  });
  [byId("protocolModal"), byId("playerModal")].forEach((dialog) => dialog.addEventListener("click", (event) => {
    if (event.target !== dialog) return;
    const rect = dialog.getBoundingClientRect();
    if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) dialog.close();
  }));

  const filters = { search: byId("acmeSearch"), tournament: byId("tournamentFilter"), season: byId("seasonFilter"), format: byId("formatFilter") };
  const matchTournaments = [...new Set(archive.tournaments.map((row) => row.name))], matchSeasons = data.seasons || [...new Set(matches.map((row) => row.season))], matchFormats = data.formats ? data.formats.map((row) => row.value) : [...new Set(matches.map((row) => row.format))];
  fillSelect(filters.tournament, matchTournaments); fillSelect(filters.season, matchSeasons); fillSelect(filters.format, matchFormats, matchFormats.map(formatName));
  const filteredMatches = () => {
    const query = fold(filters.search.value.trim());
    return matches.filter((game) => {
      if (filters.tournament.value && game.tournament !== filters.tournament.value) return false;
      if (filters.season.value && game.season !== filters.season.value) return false;
      if (filters.format.value && game.format !== filters.format.value) return false;
      return !query || fold([game.tournament, game.season, game.stage, game.league, game.search_note ?? game.note, names(game.sides?.[0]), names(game.sides?.[1])].join(" ")).includes(query);
    });
  };
  const feedStep = 24;
  let feedRows = [], shownMatches = 0;
  let feedLoaded = !data.match_index, feedStarted = !data.match_index;
  const renderFeed = () => {
    feedStarted = true;
    byId("loadMore").hidden = true;
    byId("emptyState").hidden = true;
    byId("matchFeed").hidden = false;
    if (!feedLoaded) {
      if (!lazyReady(data.match_index, "index", byId("matchFeed"), renderFeed)) return;
      matches.splice(0, matches.length, ...(data.match_index.matches || []).map(rememberMatch));
      feedLoaded = true;
    }
    feedRows = filteredMatches();
    shownMatches = 0;
    byId("matchFeed").replaceChildren();
    appendMatches(feedStep, false);
  };
  function appendMatches(step, focusNew) {
    const first = shownMatches, end = Math.min(first + step, feedRows.length);
    const cards = feedRows.slice(first, end).map(matchCard);
    const host = byId("matchFeed");
    host.append(...cards); shownMatches = end;
    const remaining = feedRows.length - end;
    byId("matchCount").textContent = `Матчей найдено: ${feedRows.length} · показано: ${end}`;
    byId("emptyState").hidden = feedRows.length !== 0; host.hidden = feedRows.length === 0;
    byId("loadMore").hidden = remaining === 0;
    byId("loadMore").textContent = `Показать ещё ${Math.min(feedStep, remaining)}`;
    const all = byId("showFullFeed");
    if (all) all.hidden = remaining <= feedStep;
    if (focusNew && cards[0]) cards[0].querySelector(".protocol-button")?.focus();
  }
  let feedTimer;
  Object.values(filters).forEach((control) => control.addEventListener(control.tagName === "INPUT" ? "input" : "change", () => {
    if (control.tagName !== "INPUT") { renderFeed(); return; }
    clearTimeout(feedTimer);
    feedTimer = setTimeout(renderFeed, 120);
  }));
  byId("resetFilters").addEventListener("click", () => {
    clearTimeout(feedTimer);
    Object.values(filters).forEach((control) => { control.value = ""; });
    renderFeed(); filters.search.focus();
  });
  byId("loadMore").addEventListener("click", () => feedLoaded ? appendMatches(feedStep, true) : renderFeed());
  byId("showFullFeed")?.addEventListener("click", () => appendMatches(feedRows.length, true));
  if (!feedStarted) {
    byId("matchCount").textContent = `${data.match_index.count} матчей · список загружается при открытии`;
    byId("loadMore").hidden = false;
    if ("IntersectionObserver" in window) {
      const observer = new IntersectionObserver((entries) => {
        if (!entries.some((entry) => entry.isIntersecting)) return;
        observer.disconnect();
        if (!feedStarted) renderFeed();
      });
      observer.observe(byId("archive"));
    }
  }

  const leaders = byId("leadersBody");
  (data.leaders || []).slice(0, 12).forEach((row, index) => {
    const tr = make("tr");
    [index + 1, row.player, row.matches, row.wins, row.losses, row.points_for, `${row.point_diff > 0 ? "+" : ""}${row.point_diff}`].forEach((value, cellIndex) => {
      const td = make("td", cellIndex === 0 ? "leader-rank" : "", value);
      if (cellIndex === 1) td.replaceChildren(playerLink(value, "inline-player"));
      tr.append(td);
    });
    leaders.append(tr);
  });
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

  const reveal = (id) => {
    const element = byId(id);
    if (!element) return;
    const previous = document.documentElement.style.scrollBehavior;
    document.documentElement.style.scrollBehavior = "auto";
    element.scrollIntoView({ block: "start", behavior: "auto" });
    document.documentElement.style.scrollBehavior = previous;
    element.focus({ preventScroll: true });
  };
  const renderRoute = () => {
    const expectedHash = location.hash;
    if (!expectedHash.startsWith("#/")) {
      byId("tournamentHub").hidden = false;
      byId("tournamentView").hidden = true;
      byId("playerView").hidden = true;
      if (expectedHash === "#archive" && !feedStarted) renderFeed();
      return;
    }
    [byId("protocolModal"), byId("playerModal")].forEach((dialog) => { if (dialog.open) dialog.close(); });
    const route = location.hash.slice(2), slash = route.indexOf("/");
    const section = slash < 0 ? route : route.slice(0, slash);
    let value = slash < 0 ? "" : route.slice(slash + 1);
    try { value = decodeURIComponent(value); } catch (_) { value = ""; }
    byId("tournamentHub").hidden = section !== "tournaments";
    byId("tournamentView").hidden = section !== "tournament";
    byId("playerView").hidden = section !== "player";
    if (section === "tournament") {
      const row = tournamentMap.get(value);
      if (row) {
        document.title = `${row.name} • ACME Basketball • NST`;
        const content = byId("tournamentContent"), status = byId("tournamentLoad");
        const show = () => {
          if (location.hash !== expectedHash) return;
          if (!lazyReady(row, "tournament", status, show, () => location.hash === expectedHash, { id: "tournamentLoadingTitle", text: row.name })) {
            content.hidden = true;
            status.hidden = false;
            reveal("tournamentLoadingTitle");
            return;
          }
          renderTournament(row);
          content.hidden = false;
          status.hidden = true;
          reveal("tournamentTitle");
        };
        show();
      } else {
        byId("tournamentView").hidden = true;
        byId("tournamentHub").hidden = false;
        reveal("hubTitle");
      }
    } else if (section === "player") {
      renderPlayerView(value);
      document.title = `${value} • ACME Basketball • NST`;
      reveal("playerTitle");
    } else {
      document.title = "ACME Basketball • Архив турниров • NST";
      if (section === "players") reveal("playersTitle");
      else if (section === "tournaments") reveal("hubTitle");
      else if (section === "archive") { renderFeed(); reveal("archiveTitle"); }
    }
  };
  window.addEventListener("hashchange", renderRoute);
  renderTournamentHub(); renderPlayerCatalog();
  if (feedStarted) renderFeed();
  renderRoute();
})();

// Сохраняем адрес карточки при переходе между вариантами архива.
if (typeof window !== 'undefined' && typeof document !== 'undefined') {
  const link = document.getElementById('fullArchive');
  if (link) {
    const syncRoute = () => { link.hash = window.location.hash; };
    syncRoute();
    window.addEventListener('hashchange', syncRoute);
  }
}
