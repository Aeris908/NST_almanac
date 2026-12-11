// Изолированные сценарии настоящих ACME/site-data скриптов без сервера и сети.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const ROOT = path.resolve(__dirname, '..');
const template = fs.readFileSync(path.join(ROOT, 'templates/acme_basketball_page.html'), 'utf8');
const script = fs.readFileSync(path.join(ROOT, 'acme-basketball.js'), 'utf8');
const loader = fs.readFileSync(path.join(ROOT, 'site-data.js'), 'utf8');
const clone = value => JSON.parse(JSON.stringify(value));

function example() {
  const chunks = {};
  let sequence = 0;
  const save = value => {
    const url = `site-data/${String(++sequence).padStart(20, '0')}.json`;
    chunks[url] = clone(value);
    return url;
  };
  const games = [
    {ref:'m1', tournament:'Кубок & ACME', kind:'cup', sides:[['A'],['B']], scores:[78,78], overtime_score:[12,24], note:'заметка-игла'},
    {ref:'m2', tournament:'Кубок & ACME', kind:'cup', sides:[['a'],['B']], scores:[90,80]},
    {ref:'m3', tournament:'Командный', kind:'team', sides:[['A','B'],['a','Игрок / Я']], scores:[60,50]},
  ].map(row => ({season:'Сезон 1', stage:'Финал', league:'Лига', format:row.kind === 'team' ? '2x2' : '1x1',
    phase:row.ref === 'm1' ? 'overtime' : 'regular', note:'', links:[['vk_post','https://vk.com/topic-66162180_1']],
    source_text:`Полный исходник ${row.ref}: </script><img src=x onerror=alert(1)>`, ...row}));
  const previews = games.map(game => {
    const {source_text, note, ...row} = game;
    return {...row, display_scores:game.ref === 'm1' ? [90,102] : game.scores,
      tournament_id:game.kind === 'team' ? 't2' : 't1', lazy_url:save(game)};
  });
  const standings = [{ref:'table1', tournament:'Кубок & ACME', season:'Сезон 1', stage:'Финал', league:'Лига',
    source_text:'Исходная таблица, а не пересчёт', rows:[{rank:'1',label:'B',points:'4'}]}];
  const series = previews.map(game => {
    const side = game.ref === 'm1' ? 1 : 0;
    return {ref:`s-${game.ref}`, tournament_id:game.tournament_id, stage:'Финал', round:'Финал',
      sides:game.sides, wins:side ? [0,1] : [1,0], complete:true, match_refs:[game.ref],
      legs:[{ref:game.ref,index:1,scores:game.display_scores}], winner:{side,names:game.sides[side]}};
  });
  const tournaments = ['t1','t2'].map(id => {
    const rows = previews.filter(row => row.tournament_id === id);
    const tournamentSeries = series.filter(row => row.tournament_id === id);
    const hasTree = id === 't1' && tournamentSeries.length > 1;
    return {id, name:rows[0].tournament, season:'Сезон 1', kind:rows[0].kind, kind_label:'Кубок',
      formats:[rows[0].format], format_label:rows[0].format, facts:[{label:'Матчей',value:rows.length}],
      description:'Сохранённый турнир', match_refs:rows.map(row => row.ref), source_pages:['topic-1'],
      stages:[{name:'Финал',match_refs:rows.map(row => row.ref)}], standing_refs:id === 't1' ? ['table1'] : [],
      series_refs:series.filter(row => row.tournament_id === id).map(row => row.ref),
      player_names:[...new Set(rows.flatMap(row => row.sides.flat()))],
      brackets:[{name:'Лига', mode:hasTree ? 'tree' : 'list', note:'Сохранённая сетка',
        links:hasTree ? [{from:tournamentSeries[0].ref,to:tournamentSeries[1].ref,side:1}] : [],
        rounds:hasTree ? [{name:'Полуфинал',series:[tournamentSeries[0].ref]},
          {name:'Финал',series:[tournamentSeries[1].ref]}]
          : [{name:'Финал',series:tournamentSeries.map(row => row.ref)}]}]};
  });
  const players = ['A','a','B','Игрок / Я'].map(player => {
    const rows = previews.filter(row => row.sides.flat().includes(player));
    return {player, canonical_player:['A','a'].includes(player) ? 'Альфа' : null,
      aliases:player === 'A' ? ['a'] : player === 'a' ? ['A'] : [], identity_status:'Ник источника',
      stats:{matches:rows.length,wins:1,draws:0,losses:1,points_for:150,points_against:140,point_diff:10,overtime:1},
      match_refs:rows.map(row => row.ref), tournament_ids:[...new Set(rows.map(row => row.tournament_id))],
      rivals:[{player:'B',matches:1,wins:1,draws:0,losses:0}]};
  });
  const full = {matches:games, archive:{tournaments,series,players}, standings, featured:games[0],
    seasons:['Сезон 1'], formats:[{value:'1x1'},{value:'2x2'}], leaders:[], sources:{}, review:{}};
  const bootstrap = clone(full);
  bootstrap.matches = [];
  bootstrap.featured = previews[0];
  bootstrap.match_index = {count:games.length,lazy_url:save({matches:previews.map((row,index) => ({...row,search_note:games[index].note}))})};
  bootstrap.archive.series = [];
  bootstrap.archive.tournaments = tournaments.map(row => {
    const {match_refs,source_pages,standing_refs,series_refs,player_names,brackets,...brief} = row;
    return {...brief, lazy_url:save({...row,matches:previews.filter(game => match_refs.includes(game.ref)),
      series:series.filter(item => series_refs.includes(item.ref))})};
  });
  bootstrap.archive.players = players.map(row => {
    const {match_refs,rivals,tournament_ids,...brief} = row;
    const counts = {};
    previews.filter(game => match_refs.includes(game.ref)).forEach(game => {counts[game.tournament_id]=(counts[game.tournament_id] || 0)+1;});
    return {...brief,lazy_url:save({...row,tournament_counts:counts,matches:previews.filter(game => match_refs.includes(game.ref))})};
  });
  bootstrap.standings = standings.map(row => ({ref:row.ref,tournament:row.tournament,season:row.season,
    stage:row.stage,league:row.league,lazy_url:save(row)}));
  return {bootstrap,full,chunks};
}

const fixture = process.argv[2] ? JSON.parse(fs.readFileSync(process.argv[2], 'utf8')) : example();

class Element {
  constructor(tag, document) {
    this.tagName = tag.toUpperCase(); this.document = document;
    this.children = []; this.dataset = {}; this.style = {}; this.attributes = {};
    this.handlers = {}; this.className = ''; this.hidden = false; this.open = false; this._text = '';
  }
  get isConnected() { return this === this.document.root || !!this.parentElement?.isConnected; }
  get textContent() { return this._text + this.children.map(node => node.textContent).join(''); }
  set textContent(text) { this.replaceChildren(); this._text = String(text); }
  set innerHTML(_) { throw Error('ACME не должен подставлять исходники через innerHTML'); }
  get value() { return this._value ?? (this.tagName === 'SELECT' ? this.children[0]?.value ?? '' : ''); }
  set value(value) { this._value = String(value); }
  get classList() {
    return {toggle:(name,on) => {
      const classes = new Set(this.className.split(/\s+/).filter(Boolean));
      if (on ?? !classes.has(name)) classes.add(name); else classes.delete(name);
      this.className = [...classes].join(' ');
    }};
  }
  append(...nodes) {
    for (let node of nodes) {
      if (typeof node === 'string') node = this.document.createTextNode(node);
      node.parentElement = this; this.children.push(node);
    }
  }
  prepend(...nodes) { const before = this.children; this.children = []; this.append(...nodes,...before); }
  replaceChildren(...nodes) {
    this.children.forEach(node => {node.parentElement = null;});
    this.children = []; this._text = ''; this.append(...nodes);
  }
  add(node) { this.append(node); }
  setAttribute(name,value) {
    this.attributes[name] = String(value);
    if (name === 'id' || name === 'href') this[name] = String(value);
    if (name === 'class') this.className = String(value);
    if (name === 'value') this.value = value;
    if (name === 'hidden') this.hidden = true;
    if (name.startsWith('data-')) this.dataset[name.slice(5).replace(/-([a-z])/g,(_,letter) => letter.toUpperCase())] = String(value);
  }
  getAttribute(name) {
    if (name.startsWith('data-')) return this.dataset[name.slice(5).replace(/-([a-z])/g,(_,letter) => letter.toUpperCase())];
    if (name === 'class') return this.className;
    return this[name] ?? this.attributes[name];
  }
  matches(selector) {
    const attribute = selector.match(/\[([\w-]+)(?:(\^?=)["']([^"']*)["'])?\]/);
    const base = selector.split('[')[0];
    const tag = base.match(/^[a-z][\w-]*/i)?.[0];
    if (tag && this.tagName !== tag.toUpperCase()) return false;
    const cssClass = base.match(/\.([\w-]+)/)?.[1];
    if (cssClass && !this.className.split(/\s+/).includes(cssClass)) return false;
    if (base.startsWith('#') && this.id !== base.slice(1)) return false;
    if (attribute) {
      const value = this.getAttribute(attribute[1]);
      if (value === undefined) return false;
      if (attribute[2] === '=' && value !== attribute[3]) return false;
      if (attribute[2] === '^=' && !String(value).startsWith(attribute[3])) return false;
    }
    return true;
  }
  querySelectorAll(selector) {
    return this.children.flatMap(node => [...(node.matches(selector) ? [node] : []),...node.querySelectorAll(selector)]);
  }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
  closest(selector) { return this.matches(selector) ? this : this.parentElement?.closest(selector) || null; }
  addEventListener(type,handler) { (this.handlers[type] ||= []).push(handler); }
  trigger(type,extra = {}) {
    const event = {type,target:this,key:'',preventDefault(){},...extra};
    for (const handler of this.handlers[type] || []) handler(event);
    this[`on${type}`]?.(event);
  }
  showModal() { this.open = true; }
  close() { this.open = false; this.trigger('close'); }
  focus() { this.document.activeElement = this; }
  scrollIntoView() {}
  getBoundingClientRect() { return {left:0,right:100,top:0,bottom:100}; }
}

function documentFromTemplate() {
  const document = {createElement:tag => new Element(tag,document)};
  document.createTextNode = text => {const node = document.createElement('#text'); node.textContent = text; return node;};
  document.root = document.createElement('root');
  const stack = [document.root];
  const voids = new Set(['meta','link','input','br','hr','img','path','circle']);
  for (const token of template.match(/<[^>]+>|[^<]+/g)) {
    if (token.startsWith('<!')) continue;
    if (token.startsWith('</')) { if (stack.length > 1) stack.pop(); continue; }
    if (token.startsWith('<')) {
      const tag = token.match(/^<([\w-]+)/)?.[1];
      if (!tag) continue;
      const node = document.createElement(tag);
      for (const attr of token.slice(tag.length + 1,-1).matchAll(/([\w:-]+)(?:="([^"]*)"|'([^']*)')?/g)) node.setAttribute(attr[1],attr[2] ?? attr[3] ?? '');
      stack.at(-1).append(node);
      if (!voids.has(tag) && !token.endsWith('/>')) stack.push(node);
    } else stack.at(-1).append(document.createTextNode(token));
  }
  document.getElementById = id => document.root.querySelectorAll('[id]').find(node => node.id === id) || null;
  document.querySelectorAll = selector => document.root.querySelectorAll(selector);
  document.documentElement = document.root.querySelector('html');
  return document;
}

function run(options = {}) {
  const document = documentFromTemplate();
  const data = clone(options.full ? fixture.full : fixture.bootstrap);
  options.modify?.(data);
  const requests = [], events = {}, observers = [], timers = new Map(), pending = new Map();
  const failures = new Map((options.fail || []).map(url => [url,1]));
  const malformed = new Map(options.malformed || []);
  const holds = new Set(options.hold || []);
  const location = {hash:options.hash || ''};
  const window = {location,addEventListener:(type,handler) => {(events[type] ||= []).push(handler);}};
  class IntersectionObserver {
    constructor(callback) { this.callback = callback; observers.push(this); }
    observe() {}
    disconnect() { this.disconnected = true; }
  }
  if (!options.noObserver) window.IntersectionObserver = IntersectionObserver;
  const context = {ACME:data,window,document,location,URL,IntersectionObserver,console,
    setTimeout:callback => {const key = Symbol(); timers.set(key,callback); return key;},
    clearTimeout:key => timers.delete(key),
    fetch:url => {
      requests.push(url);
      assert.ok(url in fixture.chunks, `Неожиданный запрос: ${url}`);
      const response = () => {
        const failed = failures.get(url) > 0;
        if (failed) failures.set(url,failures.get(url)-1);
        let value = clone(fixture.chunks[url]);
        if (malformed.has(url)) { value = malformed.get(url); malformed.delete(url); }
        else if (options.rewrite) value = options.rewrite(url,value);
        return {ok:!failed,json:() => Promise.resolve(clone(value))};
      };
      return holds.has(url) ? new Promise(resolve => pending.set(url,() => resolve(response()))) : Promise.resolve(response());
    },
  };
  vm.createContext(context);
  vm.runInContext(loader,context,{filename:'site-data.js'});
  vm.runInContext(script,context,{filename:'acme-basketball.js'});
  return {data,document,requests,byId:id => document.getElementById(id),
    fail:url => failures.set(url,1),release:url => {assert.ok(pending.has(url)); holds.delete(url); pending.get(url)();},
    route:hash => {location.hash=hash; (events.hashchange || []).forEach(handler => handler());},
    timers:() => {const callbacks=[...timers.values()]; timers.clear(); callbacks.forEach(callback => callback());},
    intersect:() => observers.filter(item => !item.disconnected).forEach(item => item.callback([{isIntersecting:true}])),
  };
}

const settle = async () => {for (let index=0; index<8; index++) await Promise.resolve(); await new Promise(setImmediate);};
const click = node => {assert.ok(node,'Элемент для клика отсутствует'); node.trigger('click');};
const primary = fixture.bootstrap.archive.tournaments.find(row => row.name === fixture.full.matches[0].tournament);
const secondary = fixture.bootstrap.archive.tournaments.find(row => row.id !== primary.id);
const indexUrl = fixture.bootstrap.match_index.lazy_url;
const profile = name => fixture.bootstrap.archive.players.find(row => row.player === name);

async function main() {
  const initial = run();
  assert.deepEqual(initial.requests,[],'Обзор не должен загружать индекс и источники');
  assert.equal(initial.byId('tournamentGrid').querySelectorAll('.tournament-card').length,2);
  assert.equal(initial.byId('playersGrid').querySelectorAll('.player-card').length,4);
  initial.byId('hubSearch').value = 'Командный'; initial.byId('hubSearch').trigger('input');
  assert.equal(initial.byId('tournamentGrid').querySelectorAll('.tournament-card').length,1);
  initial.byId('playerSearch').value = 'Альфа'; initial.byId('playerSearch').trigger('input');
  assert.equal(initial.byId('playersGrid').querySelectorAll('.player-card').length,2);
  assert.deepEqual(initial.requests,[],'Поиск в лёгких каталогах работает без fetch');

  const search = run({noObserver:true});
  search.fail(indexUrl); click(search.byId('loadMore')); await settle();
  assert.match(search.byId('matchFeed').textContent,/не загрузились/);
  click(search.byId('matchFeed').querySelector('.filter-btn')); await settle();
  assert.deepEqual(search.requests,[indexUrl,indexUrl]);
  assert.equal(search.byId('matchFeed').querySelectorAll('.match-card').length,3);
  search.byId('acmeSearch').value = 'заметка-игла'; search.byId('acmeSearch').trigger('input'); search.timers();
  assert.equal(search.byId('matchFeed').querySelectorAll('.match-card').length,1);
  assert.match(search.byId('matchFeed').textContent,/90:102/);
  const protocolUrl = fixture.bootstrap.featured.lazy_url;
  search.fail(protocolUrl); click(search.byId('matchFeed').querySelector('.protocol-button')); await settle();
  assert.equal(search.byId('protocolModal').open,true);
  assert.match(search.byId('protocolBody').textContent,/не загрузились/);
  assert.equal(search.byId('protocolBody').querySelector('pre'),null);
  click(search.byId('protocolBody').querySelector('.filter-btn')); await settle();
  assert.equal(search.byId('protocolBody').querySelector('pre').textContent,fixture.full.matches[0].source_text);
  assert.equal(search.requests.filter(url => url === protocolUrl).length,2);
  search.byId('protocolModal').close(); click(search.byId('matchFeed').querySelector('.protocol-button')); await settle();
  assert.equal(search.requests.filter(url => url === protocolUrl).length,2,'Успешный протокол кэшируется');
  search.byId('acmeSearch').value = 'нет-такого-ника'; search.byId('acmeSearch').trigger('input'); search.timers();
  assert.equal(search.byId('emptyState').hidden,false);
  click(search.byId('resetFilters')); search.byId('formatFilter').value='2x2'; search.byId('formatFilter').trigger('change');
  assert.equal(search.byId('matchFeed').querySelectorAll('.match-card').length,1);

  const tournament = run({hash:`#/tournament/${encodeURIComponent(primary.id)}`}); await settle();
  assert.deepEqual(tournament.requests,[primary.lazy_url],'Глубокая ссылка загружает только свой турнир');
  assert.equal(tournament.byId('tournamentTitle').textContent,primary.name);
  assert.equal(tournament.byId('tournamentContent').hidden,false);
  for (const tab of ['matches','tables','bracket','players']) {
    const target = tournament.byId(`tab-${tab}`);
    tournament.byId('tournamentTabs').trigger('click',{target});
    assert.equal(target.getAttribute('aria-selected'),'true');
  }
  assert.ok(tournament.byId('tournamentTablesContainer'));
  assert.ok(tournament.byId('tournamentBracketContent').querySelector('h4'));
  assert.ok(tournament.byId('tournamentPlayersGrid').querySelector('.player-card'));
  const table = tournament.byId('tournamentTablesContainer').querySelector('details');
  table.open=true; table.trigger('toggle'); await settle();
  assert.equal(tournament.requests.length,2);
  assert.ok(table.querySelector('tbody'));
  click(table.querySelector('.protocol-button')); await settle();
  assert.equal(tournament.byId('protocolBody').querySelector('pre').textContent,fixture.full.standings[0].source_text);
  assert.equal(tournament.requests.length,2,'Открытая таблица не требует второго запроса');
  tournament.byId('protocolModal').close();
  click(tournament.byId('tournamentBracketContent').querySelector('.leg-chip')); await settle();
  assert.ok(tournament.byId('protocolBody').querySelector('pre'));
  assert.ok(!tournament.requests.includes(indexUrl));

  const brokenTournament = run({hash:`#/tournament/${encodeURIComponent(primary.id)}`,fail:[primary.lazy_url]}); await settle();
  assert.equal(brokenTournament.byId('tournamentContent').hidden,true);
  click(brokenTournament.byId('tournamentLoad').querySelector('.filter-btn')); await settle();
  assert.equal(brokenTournament.byId('tournamentContent').hidden,false);
  assert.equal(brokenTournament.byId('tournamentTitle').textContent,primary.name);

  const player = run({hash:'#/player/A'}); await settle();
  assert.deepEqual(player.requests,[profile('A').lazy_url],'Досье не читает индекс или все турниры');
  assert.equal(player.byId('playerTitle').textContent,'A');
  assert.ok(player.byId('playerDossier').querySelector('.dossier-chip').textContent.match(/ · \d+/));
  player.route('#/player/' + encodeURIComponent('Альфа')); await settle();
  assert.equal(player.byId('playerDossier').querySelectorAll('.player-card').length,2);
  assert.equal(player.requests.length,1,'Выбор алиаса не загружает чужие досье');
  const aliasCard = player.byId('playerDossier').querySelectorAll('.player-card').find(node => node.querySelector('h3').textContent === 'a');
  click(aliasCard.querySelector('button')); await settle();
  assert.equal(player.byId('playerModal').open,true);
  assert.equal(player.byId('playerModalTitle').textContent,'a');
  assert.equal(player.requests.at(-1),profile('a').lazy_url);
  player.route('#/player/' + encodeURIComponent('Игрок / Я')); await settle();
  assert.equal(player.byId('playerTitle').textContent,'Игрок / Я');

  const raced = run({hash:`#/tournament/${encodeURIComponent(primary.id)}`,hold:[primary.lazy_url]});
  raced.route(`#/tournament/${encodeURIComponent(secondary.id)}`); await settle();
  assert.equal(raced.byId('tournamentTitle').textContent,secondary.name);
  raced.release(primary.lazy_url); await settle();
  assert.equal(raced.byId('tournamentTitle').textContent,secondary.name,'Поздний ответ не подменяет текущий турнир');
  raced.route('#archive'); await settle();
  assert.equal(raced.byId('tournamentView').hidden,true);
  assert.ok(raced.requests.includes(indexUrl),'Старый якорь #archive открывает поиск');

  const dialogRace = run({hash:'#archive',hold:[protocolUrl]}); await settle();
  const cards = dialogRace.byId('matchFeed').querySelectorAll('.match-card');
  click(cards[0].querySelector('.protocol-button'));
  dialogRace.byId('protocolModal').close();
  click(cards[1].querySelector('.protocol-button')); await settle();
  assert.equal(dialogRace.byId('protocolBody').querySelector('pre').textContent,fixture.full.matches[1].source_text);
  dialogRace.release(protocolUrl); await settle();
  assert.equal(dialogRace.byId('protocolBody').querySelector('pre').textContent,fixture.full.matches[1].source_text,'Закрытый протокол не оживает после позднего ответа');

  const observed = run(); observed.intersect(); await settle();
  assert.deepEqual(observed.requests,[indexUrl]);
  const legacy = run({full:true,hash:`#/tournament/${encodeURIComponent(primary.id)}`}); await settle();
  assert.deepEqual(legacy.requests,[],'Полный старый payload остаётся самодостаточным');
  assert.equal(legacy.byId('matchFeed').querySelectorAll('.match-card').length,3);
  legacy.route('#/player/A'); await settle();
  assert.equal(legacy.byId('playerTitle').textContent,'A');
  for (const hash of ['#/player/%','#/tournament/нет-такого-турнира','#/players','#/tournaments']) legacy.route(hash);
  assert.equal(legacy.byId('tournamentHub').hidden,false);
  const canonical = run({full:true,modify:data => {
    Object.assign(data.matches[0],{scores:[78,78],scores_final:true,display_scores:[90,102],note:'78:78 (12:24 ОТ)'});
  }});
  assert.equal(canonical.byId('matchFeed').querySelector('.match-stage').querySelector('b').textContent,'78:78',
    'Итог БД важнее архивной трактовки ОТ и старой проекции display_scores');
  click(canonical.byId('matchFeed').querySelector('.protocol-button')); await settle();
  assert.equal(canonical.byId('protocolBody').querySelector('.protocol-score').textContent,'78:78');
  await malformedChunks();
  await relatedLegs();
  console.log('ACME: лёгкий старт, поиск, фильтры, старые и глубокие ссылки, вкладки, досье, таблицы, протоколы, retry, кэш, malformed shape и гонки: OK');
}

async function relatedLegs() {
  const original = fixture.chunks[primary.lazy_url];
  const series = original.series.find(row => row.legs.length);
  const leg = series.legs[0];
  const game = original.matches.find(row => row.ref === leg.ref);
  const neighbor = fixture.chunks[secondary.lazy_url].matches[0];
  const selected = row => row.series.find(item => item.ref === series.ref);
  const removed = row => {
    row.matches = row.matches.filter(item => item.ref !== leg.ref);
    row.match_refs = row.match_refs.filter(ref => ref !== leg.ref);
    row.stages.forEach(stage => {stage.match_refs=stage.match_refs.filter(ref => ref !== leg.ref);});
  };
  const route = `#/tournament/${encodeURIComponent(primary.id)}`;
  for (const [label, mutate, preload] of [
    ['незнакомый ref', row => {selected(row).legs[0].ref='нет-такого-протокола';}],
    ['матч удалён из текущего чанка', removed],
    ['ref уже загруженного соседа', row => {selected(row).legs[0].ref=neighbor.ref;},
      `#/tournament/${encodeURIComponent(secondary.id)}`],
    ['удалённый матч уже есть в индексе', removed, '#archive'],
  ]) {
    const invalid = clone(original); mutate(invalid);
    const app = run({malformed:[[primary.lazy_url,invalid]]});
    if (preload) {app.route(preload); await settle();}
    const item = app.data.archive.tournaments.find(row => row.id === primary.id), before = clone(item);
    app.route(route); await settle();
    assert.deepEqual(item,before,`${label}: отказ до Object.assign/delete`);
    assert.equal(app.byId('tournamentContent').hidden,true,label);
    assert.equal(app.requests.filter(url => url === primary.lazy_url).length,1);
    click(app.byId('tournamentLoad').querySelector('.filter-btn')); await settle();
    assert.equal(app.requests.filter(url => url === primary.lazy_url).length,2,`${label}: настоящий refetch`);
    assert.equal(Object.hasOwn(item,'lazy_url'),false);
    assert.deepEqual(item.series,original.series);
    assert.equal(app.byId('tournamentLoad').querySelector('.filter-btn'),null);
    assert.equal(app.byId('tournamentContent').hidden,false);
    assert.equal(app.byId('tournamentTitle').textContent,primary.name);
    const card = app.byId('tournamentBracketContent').querySelectorAll('.series-card')
      .find(node => node.dataset.seriesRef === series.ref);
    const chip = card.querySelector('.leg-chip');
    assert.equal(chip.textContent,`${leg.index}. ${leg.scores[0] ?? '—'}:${leg.scores[1] ?? '—'}`);
    click(chip); await settle();
    assert.equal(app.requests.filter(url => url === game.lazy_url).length,1);
    assert.equal(app.byId('protocolBody').querySelector('pre').textContent,fixture.chunks[game.lazy_url].source_text,
      `${label}: восстановлен настоящий исходник, а не синтетический пустой протокол`);
    const count = app.requests.length;
    app.byId('protocolModal').close(); click(chip); await settle();
    app.route('#/tournaments'); app.route(route); await settle();
    assert.equal(app.requests.length,count,`${label}: кэшируется только успешный турнир и протокол`);
  }
  for (const mode of ['tree','list','empty']) {
    const incomplete = clone(original);
    incomplete.series.forEach(row => {
      row.complete=false; row.legs=[]; row.wins=[null,null];
      row.winner=null; row.aggregate=null;
      for (const field of ['match_refs','stage','league']) delete row[field];
    });
    incomplete.brackets.forEach(row => {row.mode=mode === 'tree' ? 'tree' : 'list'; row.links=[];});
    if (mode === 'empty') {incomplete.series=[]; incomplete.series_refs=[]; incomplete.brackets=[];}
    incomplete.matches.forEach(row => {row.scores=[null,null]; row.display_scores=[null,null]; row.outcomes=['none','none'];});
    const app = run({hash:route,malformed:[[primary.lazy_url,incomplete]]}); await settle();
    assert.equal(app.byId('tournamentContent').hidden,false,`${mode}: неполная серия допустима`);
    assert.equal(app.byId('tournamentLoad').querySelector('.filter-btn'),null);
    assert.equal(app.byId('tournamentBracketContent').querySelectorAll('.leg-chip').length,0);
  }
  console.log('ACME leg refs: 4 отказа до слияния с retry/исходником, 3 допустимых неполных/пустых сетки: OK');
}

async function malformedChunks() {
  const protocolUrl = fixture.bootstrap.featured.lazy_url;
  const table = fixture.bootstrap.standings[0];
  const scenarios = [
    {kind:'index',url:indexUrl,hash:'#archive',item:app => app.data.match_index,host:'matchFeed',
      ready:app => assert.equal(app.byId('matchFeed').querySelectorAll('.match-card').length,fixture.full.matches.length)},
    {kind:'tournament',url:primary.lazy_url,hash:`#/tournament/${encodeURIComponent(primary.id)}`,
      item:app => app.data.archive.tournaments.find(row => row.id === primary.id),host:'tournamentLoad',
      ready:app => {
        assert.equal(app.byId('tournamentContent').hidden,false);
        assert.match(app.byId('tournamentBracketContent').querySelector('.bracket-connections').textContent,/B → B/);
      }},
    {kind:'dossier',url:profile('A').lazy_url,hash:'#/player/A',
      item:app => app.data.archive.players.find(row => row.player === 'A'),host:'playerDossier',
      ready:app => assert.ok(app.byId('playerDossier').querySelector('.match-card'))},
    {kind:'protocol',url:protocolUrl,hash:'#archive',host:'protocolBody',
      open:app => click(app.byId('matchFeed').querySelector('.protocol-button')),
      ready:app => assert.equal(app.byId('protocolBody').querySelector('pre').textContent,fixture.full.matches[0].source_text)},
    {kind:'standing',url:table.lazy_url,hash:`#/tournament/${encodeURIComponent(primary.id)}`,
      item:app => app.data.standings[0],host:'.standing-content',
      open:app => {const node=app.byId('tournamentTablesContainer').querySelector('details');node.open=true;node.trigger('toggle');},
      ready:app => assert.ok(app.byId('tournamentTablesContainer').querySelector('tbody'))},
  ];
  let checked = 0;
  for (const scenario of scenarios) {
    const original = fixture.chunks[scenario.url];
    const variants = [{}, null, [], 'не чанк', 7, {constructor:{}}, JSON.parse('{"__proto__":{}}')];
    if (scenario.kind === 'index') variants.push({...original,matches:{}},{matches:[{}]},{matches:[]});
    if (['tournament','dossier'].includes(scenario.kind)) variants.push({...original,matches:null},
      {...original,match_refs:[]},{...original,matches:[{}]});
    if (scenario.kind === 'tournament') {
      variants.push({...original,id:'чужой'}, {...original,brackets:[{rounds:null}]},{...original,series:[{}]});
      const change = mutate => { const value=clone(original); mutate(value); variants.push(value); };
      const bracket = original.brackets.find(item => item.mode === 'tree' && item.links.length);
      const link = bracket.links[0];
      const sourceRef = link.from;
      change(row => { row.series.find(item => item.ref === sourceRef).winner.names='не-массив'; });
      change(row => { row.series.find(item => item.ref === sourceRef).winner.side=2; });
      change(row => { row.series.find(item => item.ref === sourceRef).round=null; });
      change(row => { row.series.find(item => item.ref === sourceRef).complete='да'; });
      change(row => { row.series.find(item => item.ref === sourceRef).legs[0].index='1'; });
      change(row => { row.series.find(item => item.ref === sourceRef).legs[0].scores='1:0'; });
      change(row => { row.brackets[0].name=null; });
      change(row => { row.brackets[0].mode='неизвестный'; });
      change(row => { row.brackets[0].note=7; });
      change(row => { row.brackets[0].rounds[0].name=7; });
      change(row => { row.brackets[0].rounds[0].series=['нет-серии']; });
      change(row => { row.brackets[0].links[0].from='нет-серии'; });
      change(row => { row.brackets[0].links[0].to='нет-серии'; });
      change(row => { row.brackets[0].links[0].side=2; });
    }
    if (scenario.kind === 'dossier') variants.push({...original,player:'чужой'},
      {...original,rivals:[null]},{...original,stats:{}});
    if (scenario.kind === 'protocol') {
      const withoutText = {...original}; delete withoutText.source_text;
      variants.push(withoutText,{...original,ref:'чужой'},{...original,sides:[null,null]},
        {...original,scores:'78:78'},{...original,links:[null]},{...original,scores_final:null},
        {...original,scores_final:'true'});
    }
    if (scenario.kind === 'standing') variants.push({...original,rows:null},{...original,rows:[null]});
    for (const value of variants) {
      const app = run({hash:scenario.hash,malformed:[[scenario.url,value]]}); await settle();
      scenario.open?.(app); await settle();
      const host = scenario.host.startsWith('.')
        ? app.byId('tournamentTablesContainer').querySelector(scenario.host) : app.byId(scenario.host);
      assert.match(host.textContent,/не загрузились/,`${scenario.kind}: неверная форма не считается отсутствием данных`);
      assert.equal(app.byId('emptyState').hidden,true,`${scenario.kind}: ошибка не пустой архив`);
      if (scenario.item) assert.equal(scenario.item(app).lazy_url,scenario.url,'Указатель сохранён до успешной проверки');
      const before = app.requests.filter(url => url === scenario.url).length;
      click(host.querySelector('.filter-btn')); await settle();
      assert.equal(app.requests.filter(url => url === scenario.url).length,before+1,`${scenario.kind}: retry делает реальный fetch`);
      scenario.ready(app);
      assert.equal(host.querySelector('.filter-btn'),null,'Успешная загрузка убирает retry');
      checked++;
    }
  }

  const empty = run({hash:'#archive',modify:data => {data.match_index.count=0;},
    rewrite:(_url,value) => ({...value,matches:[]})}); await settle();
  assert.equal(empty.byId('emptyState').hidden,false,'Явный корректный пустой индекс остаётся пустым архивом');
  assert.equal(empty.byId('matchFeed').querySelector('.filter-btn'),null);
  const noText = run({hash:'#archive',rewrite:(url,value) => url === protocolUrl ? {...value,source_text:''} : value}); await settle();
  click(noText.byId('matchFeed').querySelector('.protocol-button')); await settle();
  assert.match(noText.byId('protocolBody').querySelector('pre').textContent,/не сохранён/,
    'Подтверждённый пустой исходник не путается с повреждённым объектом');

  const poisoned = run({hash:`#/tournament/${encodeURIComponent(primary.id)}`,hold:[primary.lazy_url],
    malformed:[[primary.lazy_url,{}]]});
  poisoned.route(`#/tournament/${encodeURIComponent(secondary.id)}`); await settle();
  const current = poisoned.byId('tournamentLoad').textContent;
  poisoned.release(primary.lazy_url); await settle();
  assert.equal(poisoned.byId('tournamentTitle').textContent,secondary.name);
  assert.equal(poisoned.byId('tournamentLoad').textContent,current,'Поздняя ошибка не заменяет статус другого турнира');
  poisoned.route(`#/tournament/${encodeURIComponent(primary.id)}`); await settle();
  assert.equal(poisoned.requests.filter(url => url === primary.lazy_url).length,2,'Поздний malformed не отравляет кэш');
  assert.equal(poisoned.byId('tournamentTitle').textContent,primary.name);
  const staleDossier = run({hash:'#/player/A',hold:[profile('A').lazy_url],malformed:[[profile('A').lazy_url,{}]]});
  staleDossier.route('#/player/B'); await settle();
  staleDossier.release(profile('A').lazy_url); await settle();
  assert.equal(staleDossier.byId('playerTitle').textContent,'B','Поздняя ошибка не заменяет другое досье');
  assert.equal(staleDossier.byId('playerDossier').querySelector('.filter-btn'),null);
  staleDossier.route('#/player/A'); await settle();
  assert.equal(staleDossier.requests.filter(url => url === profile('A').lazy_url).length,2);

  const closed = run({hash:'#archive',hold:[protocolUrl],malformed:[[protocolUrl,{}]]}); await settle();
  click(closed.byId('matchFeed').querySelector('.protocol-button'));
  closed.byId('protocolModal').close(); closed.release(protocolUrl); await settle();
  assert.equal(closed.byId('protocolModal').open,false);
  assert.equal(closed.byId('protocolBody').querySelector('.filter-btn'),null,'Поздняя ошибка не меняет закрытый протокол');
  click(closed.byId('matchFeed').querySelector('.protocol-button')); await settle();
  assert.equal(closed.requests.filter(url => url === protocolUrl).length,2);
  assert.ok(closed.byId('protocolBody').querySelector('pre'));

  const shared = run({hash:'#/player/A',hold:[profile('A').lazy_url]});
  const person = shared.byId('playersGrid').querySelectorAll('.player-card').find(node => node.querySelector('h3').textContent === 'A');
  click(person.querySelector('button')); await settle();
  assert.equal(shared.requests.filter(url => url === profile('A').lazy_url).length,1,'Досье и модалка разделяют один запрос');
  shared.release(profile('A').lazy_url); await settle();
  assert.equal(shared.byId('playerTitle').textContent,'A');
  assert.equal(shared.byId('playerModalTitle').textContent,'A');
  assert.ok(shared.byId('playerDossier').querySelector('.match-card'));
  assert.ok(shared.byId('playerModalBody').querySelector('.match-card'));

  const lazyCanonical = run({hash:'#archive',rewrite:(_url,value) => {
    const mark = row => {
      if (row.ref === fixture.full.matches[0].ref) Object.assign(row,{scores:[78,78],scores_final:true,
        display_scores:[90,102],note:'78:78 (12:24 ОТ)'});
      (row.matches || []).forEach(mark);
      return row;
    };
    return mark(value);
  }}); await settle();
  assert.equal(lazyCanonical.byId('matchFeed').querySelector('.match-stage').querySelector('b').textContent,'78:78');
  click(lazyCanonical.byId('matchFeed').querySelector('.protocol-button')); await settle();
  assert.equal(lazyCanonical.byId('protocolBody').querySelector('.protocol-score').textContent,'78:78');
  lazyCanonical.route('#/player/A'); await settle();
  assert.equal(lazyCanonical.byId('playerDossier').querySelector('.match-stage').querySelector('b').textContent,'78:78');
  console.log(`ACME malformed: ${checked} проверок формы, реальный retry, корректные пустые данные, дедупликация, canonical scores_final и поздние ошибки: OK`);
}

main().catch(error => {console.error(error); process.exitCode=1;});
