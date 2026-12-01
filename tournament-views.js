/* Dependency-free DOM renderers. See docs/project/tournament-views.md. */
(() => {
  'use strict';

  function crosstableIndex(games) {
    const pairs = new Map();
    const key = (a, b) => JSON.stringify([a, b]);
    for (const game of games) {
      const [a, b] = game.sides;
      if (a === b) continue;
      for (const [row, column, scores] of [[a, b, [...game.scores]], [b, a, [...game.scores].reverse()]]) {
        const id = key(row, column);
        if (!pairs.has(id)) pairs.set(id, []);
        pairs.get(id).push({ ...game, scores });
      }
    }
    return (row, column) => row === column ? null : pairs.get(key(row, column)) || [];
  }

  function bracketEdges(rounds, edges) {
    const entries = new Map(rounds.flatMap(({ series }, round) => series.map(row => [row.ref, { row, round }])));
    return edges.filter(({ from, to, side }) => {
      const start = entries.get(from), end = entries.get(to);
      return start && end && start.round < end.round && [0, 1].includes(start.row.winner?.side) && [0, 1].includes(side);
    });
  }

  function dom(target) {
    const doc = target.ownerDocument;
    return (tag, cls, text) => {
      const node = doc.createElement(tag);
      if (cls) node.className = cls;
      if (text != null) node.textContent = text;
      return node;
    };
  }

  function scrollRegion(make, cls, label) {
    const region = make('div', cls);
    region.tabIndex = 0;
    region.setAttribute('role', 'region');
    region.setAttribute('aria-label', label);
    return region;
  }

  function renderCrosstable(target, { participants, games }, { protocolLink, labels }) {
    const make = dom(target);
    if (!games.length) {
      target.replaceChildren(make('p', 'empty-state', labels.unavailable));
      return;
    }
    const cell = crosstableIndex(games);
    const table = make('table');
    table.append(make('caption', '', labels.caption));
    const header = make('tr');
    const heading = (scope, text) => {
      const th = make('th', '', text);
      th.scope = scope;
      return th;
    };
    header.append(heading('col', labels.rowHeader), ...participants.map(({ label }) => heading('col', label)));
    const head = make('thead'), body = make('tbody');
    head.append(header);
    for (const row of participants) {
      const tr = make('tr');
      tr.append(heading('row', row.label));
      for (const column of participants) {
        const records = cell(row.id, column.id);
        const td = make('td');
        if (records === null) td.append(make('span', 'crosstable-diagonal', labels.diagonal));
        else if (!records.length) td.append(make('span', 'crosstable-unrecorded', labels.unrecorded));
        else {
          const list = make('ul', 'crosstable-games');
          for (const record of records) {
            const item = make('li');
            const text = record.scores.join(':') + (record.marker ? ` · ${record.marker}` : '');
            const link = protocolLink(record.ref, text, 'leg-chip');
            if (link) link.setAttribute('aria-label', `${row.label} — ${column.label}, ${text} · ${labels.protocol} ${list.children.length + 1}`);
            item.append(link || make('span', '', text));
            list.append(item);
          }
          td.append(list);
        }
        tr.append(td);
      }
      body.append(tr);
    }
    table.append(head, body);
    const region = scrollRegion(make, 'crosstable-scroll', labels.caption);
    region.append(table);
    target.replaceChildren(region);
  }

  function renderBracket(target, brackets, { protocolLink, renderSide, labels }) {
    const make = dom(target);
    const doc = target.ownerDocument;
    const observers = [];
    const card = (row, compact) => {
      const article = make('article', 'series-card');
      article.dataset.seriesRef = row.ref;
      const head = make('div', 'series-head');
      head.append(make('span', '', row.round), make('span', '', row.complete ? labels.complete : labels.partial));
      const sides = make('div', 'series-sides');
      row.sides.forEach((side, index) => {
        const sideBox = make('div', `series-side${row.winner?.side === index ? ' winner' : ''}`);
        sideBox.append(renderSide ? renderSide(side) : side.join(' + '), make('b', '', row.wins[index]));
        sides.append(sideBox);
      });
      const legs = make('div', 'series-legs');
      for (const leg of row.legs) {
        const text = `${leg.index}. ${leg.scores.join(':')}`;
        const link = protocolLink(leg.ref, text, 'leg-chip');
        if (link && labels.legLabel) link.setAttribute('aria-label', labels.legLabel(leg));
        legs.append(link || make('span', 'leg-chip', text));
      }
      article.append(head, sides, legs, make('div', 'series-aggregate', labels.aggregate(row)));
      if (!compact && row.league) article.append(make('small', '', row.league));
      return article;
    };
    target.replaceChildren();
    if (!brackets.length) target.append(make('p', 'empty-state', labels.unavailable));
    for (const { name, note, rounds, edges = [] } of brackets) {
      const links = bracketEdges(rounds, edges);
      const group = make('section', 'bracket-group');
      const heading = make('div', 'bracket-group-head');
      heading.append(make('h4', '', name), make('span', '', links.length ? labels.tree : labels.list));
      group.append(heading, make('p', 'bracket-note', note));
      if (labels.protocolHint) group.append(make('p', 'bracket-note', labels.protocolHint));
      const cards = new Map();
      const renderRounds = tree => {
        const container = make('div', tree ? 'bracket-board' : 'series-list');
        for (const round of rounds) {
          const column = make('section', tree ? 'bracket-round' : 'series-round');
          column.append(make('h5', '', round.name));
          for (const row of round.series) {
            const node = card(row, tree);
            if (tree) cards.set(row.ref, node);
            column.append(node);
          }
          container.append(column);
        }
        return container;
      };
      const list = renderRounds(false);
      if (links.length && doc.defaultView?.ResizeObserver) {
        const board = renderRounds(true);
        const scroll = scrollRegion(make, 'bracket-scroll', `${labels.tree}: ${name}`);
        const svgElement = tag => doc.createElementNS('http://www.w3.org/2000/svg', tag);
        const svg = svgElement('svg');
        svg.setAttribute('class', 'bracket-edges');
        svg.setAttribute('aria-hidden', 'true');
        board.append(svg);
        scroll.append(board);
        const observer = new doc.defaultView.ResizeObserver(() => {
          if (!board.clientWidth) return;
          const origin = board.getBoundingClientRect();
          svg.replaceChildren(...links.map(({ from, to, side }) => {
            const a = cards.get(from).querySelector('.series-side.winner').getBoundingClientRect();
            const b = cards.get(to).querySelectorAll('.series-side')[side].getBoundingClientRect();
            const x = cards.get(from).getBoundingClientRect().right - origin.left;
            const targetX = cards.get(to).getBoundingClientRect().left - origin.left;
            const y = a.top + a.height / 2 - origin.top, targetY = b.top + b.height / 2 - origin.top;
            const mid = (x + targetX) / 2;
            const path = svgElement('path');
            path.setAttribute('d', `M ${x} ${y} H ${mid} V ${targetY} H ${targetX}`);
            return path;
          }));
        });
        observer.observe(board);
        observers.push(observer);
        list.hidden = true;
        const toggle = make('button', 'protocol-button bracket-toggle', labels.list);
        toggle.type = 'button';
        const hint = labels.scrollHint && make('p', 'bracket-note', labels.scrollHint);
        if (!labels.showTree) toggle.setAttribute('aria-pressed', 'false');
        toggle.addEventListener('click', () => {
          list.hidden = !list.hidden;
          scroll.hidden = !list.hidden;
          if (labels.showTree) toggle.textContent = list.hidden ? labels.list : labels.showTree;
          else toggle.setAttribute('aria-pressed', String(!list.hidden));
          if (hint) hint.hidden = !list.hidden;
        });
        group.append(toggle);
        if (hint) group.append(hint);
        group.append(scroll);
      }
      group.append(list);
      target.append(group);
    }
    return () => observers.forEach(observer => observer.disconnect());
  }

  const api = { crosstableIndex, bracketEdges, renderBracket, renderCrosstable };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else globalThis.TournamentViews = api;
})();
