'use strict';
// Small statistics helpers for a browser analytics widget.
// Part of the ForgeBench seed library (MIT licence, ForgeBench contributors).

/**
 * Median of a non-empty numeric array (mean of the middle two for even
 * lengths). The input array is not modified. Empty input throws RangeError.
 */
function median(values) {
  if (values.length === 0) {
    throw new RangeError('median of empty array');
  }
  const sorted = [...values].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  if (sorted.length % 2 === 1) {
    return sorted[mid];
  }
  return (sorted[mid - 1] + sorted[mid]) / 2;
}

/**
 * Exponential moving average: out[0] = values[0], then
 * out[i] = alpha * values[i] + (1 - alpha) * out[i - 1].
 * alpha must be in (0, 1] (RangeError otherwise). Empty input gives [].
 */
function ema(values, alpha) {
  if (!(alpha > 0 && alpha <= 1)) {
    throw new RangeError('alpha must be in (0, 1]');
  }
  const out = [];
  for (let i = 0; i < values.length; i++) {
    if (i === 0) {
      out.push(values[0]);
    } else {
      out.push(alpha * values[i] + (1 - alpha) * out[i - 1]);
    }
  }
  return out;
}

module.exports = { median, ema };
