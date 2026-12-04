'use strict';
// Date helpers for a delivery-slot picker. Dates are ISO strings 'YYYY-MM-DD'
// interpreted as UTC calendar days (no time-zone surprises).
// Part of the ForgeBench seed library (MIT licence, ForgeBench contributors).

const DAY_MS = 24 * 60 * 60 * 1000;

function parseIsoDate(iso) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso);
  if (!m) {
    throw new RangeError('not an ISO date: ' + iso);
  }
  const year = Number(m[1]);
  const month = Number(m[2]);
  const day = Number(m[3]);
  const t = Date.UTC(year, month - 1, day);
  const d = new Date(t);
  if (d.getUTCMonth() !== month - 1 || d.getUTCDate() !== day) {
    throw new RangeError('no such date: ' + iso);
  }
  return t;
}

/**
 * Whole days from date a to date b (negative when b is earlier).
 * Invalid or impossible dates (e.g. '2026-02-30') throw RangeError.
 */
function daysBetween(a, b) {
  return Math.round((parseIsoDate(b) - parseIsoDate(a)) / DAY_MS);
}

/**
 * The next `count` delivery dates strictly after `from`, skipping Saturdays,
 * Sundays and any date listed in `blocked` (array of ISO strings).
 * Returns ISO strings in order; count < 1 throws RangeError.
 */
function nextDeliveryDates(from, count, blocked = []) {
  if (count < 1) {
    throw new RangeError('count must be at least 1');
  }
  const out = [];
  let t = parseIsoDate(from);
  while (out.length < count) {
    t += DAY_MS;
    const d = new Date(t);
    const weekday = d.getUTCDay();
    const iso = d.toISOString().slice(0, 10);
    if (weekday === 0 || weekday === 6 || blocked.includes(iso)) {
      continue;
    }
    out.push(iso);
  }
  return out;
}

module.exports = { daysBetween, nextDeliveryDates };
