'use strict';
const test = require('node:test');
const assert = require('node:assert');
const { cartTotal, applyCoupon } = require('./cart');

test('cart total sums lines', () => {
  const r = cartTotal([{ qty: 2, unitCents: 500 }, { qty: 1, unitCents: 250 }], 0);
  assert.deepStrictEqual(r, { subtotal: 1250, tax: 0, total: 1250 });
});

test('cart total adds rounded tax', () => {
  assert.deepStrictEqual(cartTotal([{ qty: 3, unitCents: 333 }], 0.08), { subtotal: 999, tax: 80, total: 1079 });
  assert.deepStrictEqual(cartTotal([{ qty: 1, unitCents: 1000 }], 0.085), { subtotal: 1000, tax: 85, total: 1085 });
});

test('empty cart totals zero', () => {
  assert.deepStrictEqual(cartTotal([], 0.2), { subtotal: 0, tax: 0, total: 0 });
});

test('free items are allowed', () => {
  assert.strictEqual(cartTotal([{ qty: 4, unitCents: 0 }], 0.1).total, 0);
});

test('cart rejects bad quantities', () => {
  assert.throws(() => cartTotal([{ qty: 0, unitCents: 100 }], 0), RangeError);
  assert.throws(() => cartTotal([{ qty: -1, unitCents: 100 }], 0), RangeError);
  assert.throws(() => cartTotal([{ qty: 1.5, unitCents: 100 }], 0), RangeError);
});

test('cart rejects negative prices', () => {
  assert.throws(() => cartTotal([{ qty: 1, unitCents: -1 }], 0), RangeError);
});

test('percent coupon', () => {
  assert.strictEqual(applyCoupon(2000, { type: 'percent', value: 15 }), 1700);
  assert.strictEqual(applyCoupon(999, { type: 'percent', value: 10 }), 899);
});

test('fixed coupon', () => {
  assert.strictEqual(applyCoupon(2000, { type: 'fixed', value: 500 }), 1500);
});

test('coupon never makes total negative', () => {
  assert.strictEqual(applyCoupon(300, { type: 'fixed', value: 500 }), 0);
  assert.strictEqual(applyCoupon(300, { type: 'percent', value: 100 }), 0);
});

test('minimum spend is inclusive', () => {
  assert.strictEqual(applyCoupon(4999, { type: 'fixed', value: 1000, minSpend: 5000 }), 4999);
  assert.strictEqual(applyCoupon(5000, { type: 'fixed', value: 1000, minSpend: 5000 }), 4000);
});

test('zero subtotal stays zero', () => {
  assert.strictEqual(applyCoupon(0, { type: 'fixed', value: 100 }), 0);
});

test('unknown coupon type throws', () => {
  assert.throws(() => applyCoupon(1000, { type: 'bogo', value: 1 }), TypeError);
});
