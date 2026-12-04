'use strict';
const test = require('node:test');
const assert = require('node:assert');
const { camelToKebab, truncate } = require('./strings');

test('camel case becomes kebab case', () => {
  assert.strictEqual(camelToKebab('backgroundColor'), 'background-color');
  assert.strictEqual(camelToKebab('borderTopLeftRadius'), 'border-top-left-radius');
});

test('pascal case has no leading dash', () => {
  assert.strictEqual(camelToKebab('FontSize'), 'font-size');
});

test('acronyms stay together', () => {
  assert.strictEqual(camelToKebab('HTMLParser'), 'html-parser');
  assert.strictEqual(camelToKebab('parseJSON'), 'parse-json');
  assert.strictEqual(camelToKebab('getURLForID'), 'get-url-for-id');
});

test('digits and lowercase are untouched', () => {
  assert.strictEqual(camelToKebab('version2Beta'), 'version2-beta');
  assert.strictEqual(camelToKebab('color'), 'color');
  assert.strictEqual(camelToKebab(''), '');
});

test('single capital letters', () => {
  assert.strictEqual(camelToKebab('A'), 'a');
  assert.strictEqual(camelToKebab('aB'), 'a-b');
});

test('letters at the edges of the alphabet', () => {
  assert.strictEqual(camelToKebab('fooAZ'), 'foo-az');
  assert.strictEqual(camelToKebab('fooZA'), 'foo-za');
  assert.strictEqual(camelToKebab('XYa'), 'x-ya');
  assert.strictEqual(camelToKebab('XYz'), 'x-yz');
  assert.strictEqual(camelToKebab('xZ'), 'x-z');
});

test('short text is unchanged', () => {
  assert.strictEqual(truncate('hello', 5), 'hello');
  assert.strictEqual(truncate('hi', 10), 'hi');
});

test('long text is cut with ellipsis', () => {
  assert.strictEqual(truncate('hello world', 8), 'hello...');
  assert.strictEqual(truncate('abcdef', 5), 'ab...');
});

test('result never exceeds max', () => {
  for (const max of [3, 4, 7, 10]) {
    assert.ok(truncate('the quick brown fox', max).length <= max);
  }
  assert.strictEqual(truncate('abcd', 3), '...');
});

test('trailing spaces before ellipsis removed', () => {
  assert.strictEqual(truncate('hello   world', 10), 'hello...');
});

test('max below three throws', () => {
  assert.throws(() => truncate('abc', 2), RangeError);
});
