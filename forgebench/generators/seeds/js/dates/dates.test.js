'use strict';
const test = require('node:test');
const assert = require('node:assert');
const { daysBetween, nextDeliveryDates } = require('./dates');

test('days between in the same month', () => {
  assert.strictEqual(daysBetween('2026-03-02', '2026-03-09'), 7);
  assert.strictEqual(daysBetween('2026-03-02', '2026-03-02'), 0);
});

test('days between across months and leap day', () => {
  assert.strictEqual(daysBetween('2024-02-28', '2024-03-01'), 2);
  assert.strictEqual(daysBetween('2026-02-28', '2026-03-01'), 1);
  assert.strictEqual(daysBetween('2025-12-31', '2026-01-01'), 1);
});

test('days between is negative backwards', () => {
  assert.strictEqual(daysBetween('2026-03-09', '2026-03-02'), -7);
});

test('days between rejects malformed dates', () => {
  assert.throws(() => daysBetween('2026-3-2', '2026-03-09'), RangeError);
  assert.throws(() => daysBetween('2026-03-02', 'tomorrow'), RangeError);
});

test('days between rejects impossible dates', () => {
  assert.throws(() => daysBetween('2026-02-29', '2026-03-09'), RangeError);
  assert.throws(() => daysBetween('2026-03-02', '2026-13-01'), RangeError);
  assert.throws(() => daysBetween('2026-04-31', '2026-03-02'), RangeError);
});

test('next delivery dates skip weekends', () => {
  // 2026-03-05 is a Thursday
  assert.deepStrictEqual(nextDeliveryDates('2026-03-05', 3), ['2026-03-06', '2026-03-09', '2026-03-10']);
});

test('next delivery dates start strictly after from', () => {
  assert.deepStrictEqual(nextDeliveryDates('2026-03-02', 1), ['2026-03-03']);
  assert.deepStrictEqual(nextDeliveryDates('2026-03-07', 1), ['2026-03-09']);
});

test('next delivery dates skip blocked days', () => {
  assert.deepStrictEqual(nextDeliveryDates('2026-03-05', 2, ['2026-03-06', '2026-03-09']), ['2026-03-10', '2026-03-11']);
});

test('next delivery dates cross month end', () => {
  assert.deepStrictEqual(nextDeliveryDates('2026-03-30', 3), ['2026-03-31', '2026-04-01', '2026-04-02']);
});

test('next delivery dates reject bad count', () => {
  assert.throws(() => nextDeliveryDates('2026-03-05', 0), RangeError);
});
