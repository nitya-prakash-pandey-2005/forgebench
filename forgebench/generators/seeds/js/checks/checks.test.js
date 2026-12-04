'use strict';
const test = require('node:test');
const assert = require('node:assert');
const { isHexColor, pinProblems } = require('./checks');

test('short and long hex colours are valid', () => {
  assert.strictEqual(isHexColor('#fff'), true);
  assert.strictEqual(isHexColor('#1a2B3c'), true);
  assert.strictEqual(isHexColor('#000000'), true);
});

test('hex colour needs a hash', () => {
  assert.strictEqual(isHexColor('fff'), false);
  assert.strictEqual(isHexColor('ffffff'), false);
});

test('hex colour length must be 3 or 6', () => {
  assert.strictEqual(isHexColor('#ff'), false);
  assert.strictEqual(isHexColor('#ffff'), false);
  assert.strictEqual(isHexColor('#fffffff'), false);
  assert.strictEqual(isHexColor('#'), false);
});

test('hex colour rejects non hex digits', () => {
  assert.strictEqual(isHexColor('#ggg'), false);
  assert.strictEqual(isHexColor('#12345z'), false);
});

test('hex colour rejects non strings', () => {
  assert.strictEqual(isHexColor(123), false);
  assert.strictEqual(isHexColor(null), false);
});

test('good pins have no problems', () => {
  assert.deepStrictEqual(pinProblems('2580'), []);
  assert.deepStrictEqual(pinProblems('13579'), []);
  assert.deepStrictEqual(pinProblems('1235'), []);
});

test('pin format is 4 to 6 digits', () => {
  assert.deepStrictEqual(pinProblems('123'), ['format']);
  assert.deepStrictEqual(pinProblems('1234567'), ['format']);
  assert.deepStrictEqual(pinProblems('12a4'), ['format']);
  assert.deepStrictEqual(pinProblems('2580'), []);
  assert.deepStrictEqual(pinProblems('258046'), []);
});

test('repeated digits are flagged', () => {
  assert.deepStrictEqual(pinProblems('7777'), ['repeated']);
  assert.deepStrictEqual(pinProblems('000000'), ['repeated']);
  assert.deepStrictEqual(pinProblems('7771'), []);
});

test('ascending and descending sequences are flagged', () => {
  assert.deepStrictEqual(pinProblems('1234'), ['sequence']);
  assert.deepStrictEqual(pinProblems('456789'), ['sequence']);
  assert.deepStrictEqual(pinProblems('9876'), ['sequence']);
  assert.deepStrictEqual(pinProblems('3210'), ['sequence']);
  assert.deepStrictEqual(pinProblems('1243'), []);
  assert.deepStrictEqual(pinProblems('2234'), []);
});
