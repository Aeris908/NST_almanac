const { test } = require('node:test');
const assert = require('node:assert/strict');
const { crosstableIndex, bracketEdges } = require('../tournament-views.js');

const games = [
  { ref: 'g1', sides: ['a', 'b'], scores: [90, 81] },
  { ref: 'g2', sides: ['b', 'a'], scores: [102, 98] },
  { ref: 'g3', sides: ['a', 'b'], scores: [81, 81], marker: 'OT' },
  { ref: 'g4', sides: ['b', 'c'], scores: [0, 20], marker: 'T' },
];

test('orients all recorded legs from the row side without changing their order or metadata', () => {
  const cell = crosstableIndex(games);
  assert.deepEqual(cell('a', 'b').map(g => g.scores), [[90, 81], [98, 102], [81, 81]]);
  assert.deepEqual(cell('b', 'a').map(g => g.scores), [[81, 90], [102, 98], [81, 81]]);
  assert.deepEqual(cell('b', 'a').map(g => g.ref), ['g1', 'g2', 'g3']);
  assert.equal(cell('b', 'a')[2].marker, 'OT');
  assert.deepEqual(cell('c', 'b')[0].scores, [20, 0]);
  assert.equal(cell('c', 'b')[0].marker, 'T');
  assert.deepEqual(games[1].scores, [102, 98]);
});

test('distinguishes an unrecorded meeting from the diagonal', () => {
  const cell = crosstableIndex(games);
  assert.deepEqual(cell('a', 'c'), []);
  assert.equal(cell('a', 'a'), null);
});

test('only uses explicit edges with valid endpoints and destination slots', () => {
  const rounds = [{ series: [{ ref: 'q', winner: { side: 0 } }] }, { series: [{ ref: 'f' }] }];
  const edge = { from: 'q', to: 'f', side: 1 };
  assert.deepEqual(bracketEdges(rounds, []), []);
  assert.deepEqual(bracketEdges(rounds, [edge, { ...edge, to: 'missing' }, { ...edge, side: 2 }, { from: 'f', to: 'q', side: 0 }]), [edge]);
});
