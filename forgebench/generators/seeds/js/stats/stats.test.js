'use strict';
const test = require('node:test');
const assert = require('node:assert');
const { median, ema } = require('./stats');

test('median of odd length', () => {
  assert.strictEqual(median([3, 1, 2]), 2);
  assert.strictEqual(median([5]), 5);
});

test('median of even length', () => {
  assert.strictEqual(median([4, 1, 3, 2]), 2.5);
  assert.strictEqual(median([10, 20]), 15);
});

test('median sorts numerically', () => {
  assert.strictEqual(median([10, 9, 100]), 10);
  assert.strictEqual(median([-5, -20, 3]), -5);
});

test('median does not modify input', () => {
  const data = [3, 1, 2];
  median(data);
  assert.deepStrictEqual(data, [3, 1, 2]);
});

test('median of empty throws', () => {
  assert.throws(() => median([]), RangeError);
});

test('ema starts with first value', () => {
  assert.deepStrictEqual(ema([10], 0.5), [10]);
  assert.deepStrictEqual(ema([], 0.5), []);
});

test('ema smooths values', () => {
  assert.deepStrictEqual(ema([10, 20, 30], 0.5), [10, 15, 22.5]);
  assert.deepStrictEqual(ema([0, 100, 100], 0.25), [0, 25, 43.75]);
});

test('ema with alpha one copies input', () => {
  assert.deepStrictEqual(ema([3, 7, 1], 1), [3, 7, 1]);
});

test('ema rejects bad alpha', () => {
  assert.throws(() => ema([1, 2], 0), RangeError);
  assert.throws(() => ema([1, 2], 1.5), RangeError);
  assert.throws(() => ema([1, 2], -0.1), RangeError);
  assert.throws(() => ema([1, 2], NaN), RangeError);
});
