'use strict';
// Shopping-cart arithmetic for a storefront API. Money is integer cents.
// Part of the ForgeBench seed library (MIT licence, ForgeBench contributors).

/**
 * Total of a cart in cents: sum of qty * unitCents for every line, plus tax
 * (subtotal * taxRate rounded to the nearest cent). Returns
 * { subtotal, tax, total }. A line with a non-positive or non-integer qty, or a
 * negative price, throws RangeError.
 */
function cartTotal(lines, taxRate) {
  let subtotal = 0;
  for (const line of lines) {
    if (!Number.isInteger(line.qty) || line.qty <= 0) {
      throw new RangeError('qty must be a positive integer');
    }
    if (line.unitCents < 0) {
      throw new RangeError('price cannot be negative');
    }
    subtotal += line.qty * line.unitCents;
  }
  const tax = Math.round(subtotal * taxRate);
  return { subtotal, tax, total: subtotal + tax };
}

/**
 * Apply a coupon to a subtotal (cents) and return the discounted subtotal.
 * coupon = { type: 'percent' | 'fixed', value, minSpend = 0 }.
 * Below minSpend the subtotal is returned unchanged. 'percent' takes value% off
 * (rounded to the nearest cent), 'fixed' takes value cents off; the result is
 * never negative. An unknown type throws TypeError.
 */
function applyCoupon(subtotal, coupon) {
  const minSpend = coupon.minSpend ?? 0;
  if (subtotal < minSpend) {
    return subtotal;
  }
  let discount;
  if (coupon.type === 'percent') {
    discount = Math.round(subtotal * coupon.value / 100);
  } else if (coupon.type === 'fixed') {
    discount = coupon.value;
  } else {
    throw new TypeError('unknown coupon type: ' + coupon.type);
  }
  return Math.max(0, subtotal - discount);
}

module.exports = { cartTotal, applyCoupon };
