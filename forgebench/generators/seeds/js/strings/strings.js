'use strict';
// String helpers for a design-system CLI.
// Part of the ForgeBench seed library (MIT licence, ForgeBench contributors).

/**
 * Convert camelCase / PascalCase to kebab-case: 'backgroundColor' ->
 * 'background-color', 'HTMLParser' -> 'html-parser', 'version2Beta' ->
 * 'version2-beta'. Runs of capitals are kept together as one word.
 */
function camelToKebab(name) {
  let out = '';
  for (let i = 0; i < name.length; i++) {
    const ch = name[i];
    const isUpper = ch >= 'A' && ch <= 'Z';
    if (isUpper && i > 0) {
      const prev = name[i - 1];
      const next = name[i + 1] || '';
      const prevUpper = prev >= 'A' && prev <= 'Z';
      const nextLower = next >= 'a' && next <= 'z';
      if (!prevUpper || nextLower) {
        out += '-';
      }
    }
    out += ch.toLowerCase();
  }
  return out;
}

/**
 * Shorten text to at most `max` characters including the ellipsis '...'.
 * Text that already fits is returned unchanged; otherwise it is cut and
 * trailing spaces before the ellipsis are removed. `max` must be >= 3
 * (RangeError).
 */
function truncate(text, max) {
  if (max < 3) {
    throw new RangeError('max must be at least 3');
  }
  if (text.length <= max) {
    return text;
  }
  return text.slice(0, max - 3).trimEnd() + '...';
}

module.exports = { camelToKebab, truncate };
