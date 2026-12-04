'use strict';
const test = require('node:test');
const assert = require('node:assert');
const { paginate, parsePageParams } = require('./paging');

const ITEMS = Array.from({ length: 23 }, (_, i) => i + 1);

test('first page', () => {
  const p = paginate(ITEMS, 1, 10);
  assert.deepStrictEqual(p.items, [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]);
  assert.strictEqual(p.totalPages, 3);
  assert.strictEqual(p.hasPrev, false);
  assert.strictEqual(p.hasNext, true);
});

test('last partial page', () => {
  const p = paginate(ITEMS, 3, 10);
  assert.deepStrictEqual(p.items, [21, 22, 23]);
  assert.strictEqual(p.hasPrev, true);
  assert.strictEqual(p.hasNext, false);
});

test('middle page has both links', () => {
  const p = paginate(ITEMS, 2, 10);
  assert.deepStrictEqual([p.items[0], p.items[9]], [11, 20]);
  assert.strictEqual(p.page, 2);
  assert.strictEqual(p.hasPrev && p.hasNext, true);
});

test('one item per page', () => {
  const p = paginate(ITEMS, 2, 1);
  assert.deepStrictEqual(p.items, [2]);
  assert.strictEqual(p.totalPages, 23);
});

test('page past the end is empty', () => {
  const p = paginate(ITEMS, 9, 10);
  assert.deepStrictEqual(p.items, []);
  assert.strictEqual(p.hasNext, false);
});

test('empty list has zero pages', () => {
  assert.deepStrictEqual(paginate([], 1, 5), { items: [], page: 1, totalPages: 0, hasNext: false, hasPrev: false });
});

test('paginate rejects bad arguments', () => {
  assert.throws(() => paginate(ITEMS, 0, 10), RangeError);
  assert.throws(() => paginate(ITEMS, 1, 0), RangeError);
});

test('page params defaults', () => {
  assert.deepStrictEqual(parsePageParams(undefined, undefined), { page: 1, perPage: 20 });
});

test('page params parse numbers', () => {
  assert.deepStrictEqual(parsePageParams('3', '50'), { page: 3, perPage: 50 });
  assert.deepStrictEqual(parsePageParams('1', '1'), { page: 1, perPage: 1 });
});

test('page params clamp per page', () => {
  assert.deepStrictEqual(parsePageParams('2', '500'), { page: 2, perPage: 100 });
  assert.deepStrictEqual(parsePageParams('2', '100'), { page: 2, perPage: 100 });
  assert.deepStrictEqual(parsePageParams('2', '101'), { page: 2, perPage: 100 });
});

test('page params fall back on bad input', () => {
  assert.deepStrictEqual(parsePageParams('abc', '-5'), { page: 1, perPage: 20 });
  assert.deepStrictEqual(parsePageParams('0', '0'), { page: 1, perPage: 20 });
});
