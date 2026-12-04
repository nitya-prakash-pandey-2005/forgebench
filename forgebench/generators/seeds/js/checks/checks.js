'use strict';
// Form-field checks for a banking app's settings screen.
// Part of the ForgeBench seed library (MIT licence, ForgeBench contributors).

/**
 * True for CSS hex colours '#rgb' or '#rrggbb' (hex digits in any case).
 */
function isHexColor(value) {
  if (typeof value !== 'string' || !value.startsWith('#')) {
    return false;
  }
  const hex = value.slice(1);
  if (hex.length !== 3 && hex.length !== 6) {
    return false;
  }
  return /^[0-9a-fA-F]+$/.test(hex);
}

/**
 * Problems with a numeric PIN, as codes in this order:
 *  'format'   - not 4 to 6 digits (then no other check runs),
 *  'repeated' - all digits the same ('1111'),
 *  'sequence' - each digit one more (or each one less) than the previous ('1234', '9876').
 * An empty array means the PIN is acceptable.
 */
function pinProblems(pin) {
  if (!/^\d{4,6}$/.test(pin)) {
    return ['format'];
  }
  const problems = [];
  const digits = pin.split('').map(Number);
  if (digits.every((d) => d === digits[0])) {
    problems.push('repeated');
  }
  let up = true;
  let down = true;
  for (let i = 1; i < digits.length; i++) {
    if (digits[i] !== digits[i - 1] + 1) up = false;
    if (digits[i] !== digits[i - 1] - 1) down = false;
  }
  if (up || down) {
    problems.push('sequence');
  }
  return problems;
}

module.exports = { isHexColor, pinProblems };
