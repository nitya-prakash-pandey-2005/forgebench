'use strict';
// Cursor-free pagination for a REST list endpoint. Pages are 1-based.
// Part of the ForgeBench seed library (MIT licence, ForgeBench contributors).

/**
 * One page of `items` plus metadata: { items, page, totalPages, hasNext, hasPrev }.
 * Pages after the last one are empty. page < 1 or perPage < 1 throws RangeError.
 */
function paginate(items, page, perPage) {
  if (page < 1 || perPage < 1) {
    throw new RangeError('page and perPage must be >= 1');
  }
  const totalPages = Math.ceil(items.length / perPage);
  const start = (page - 1) * perPage;
  return {
    items: items.slice(start, start + perPage),
    page,
    totalPages,
    hasNext: page < totalPages,
    hasPrev: page > 1,
  };
}

/**
 * Parse ?page=&per_page= query values (strings or undefined) with defaults
 * page 1 / perPage 20 and a hard maximum perPage of 100 (larger values are
 * clamped). Non-numeric or non-positive values fall back to the default.
 * Returns { page, perPage }.
 */
function parsePageParams(pageText, perPageText) {
  const toInt = (text, fallback) => {
    const n = Number.parseInt(text, 10);
    return Number.isFinite(n) && n > 0 ? n : fallback;
  };
  const page = toInt(pageText, 1);
  const perPage = Math.min(100, toInt(perPageText, 20));
  return { page, perPage };
}

module.exports = { paginate, parsePageParams };
