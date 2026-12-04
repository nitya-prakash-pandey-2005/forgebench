# ShopCart

A small, dependency-free order-management backend for a web shop.

| Module | Responsibility |
|---|---|
| `shopcart.catalog` | products (SKU, price, category, weight), search, activation |
| `shopcart.customers` | customers, loyalty tiers earned by lifetime spend |
| `shopcart.cart` | carts and line items (price captured when added) |
| `shopcart.pricing` | the pricing pipeline (see below) |
| `shopcart.tax`, `shopcart.shipping` | pluggable tax and shipping policies |
| `shopcart.inventory` | stock on hand, reservations for pending orders |
| `shopcart.orders` | order lifecycle: pending -> paid -> shipped -> delivered; cancel; refund |

## Pricing pipeline

`PricingEngine.quote(cart, customer)` computes

1. **subtotal** - sum of line totals;
2. **discounts** - every pricing rule (for example `TierDiscountRule`) returns `Adjustment`s;
   the discount total is capped at the subtotal;
3. **tax** - the discount is spread over the lines in proportion to their totals, then the
   tax policy prices the discounted lines (categories can be exempt);
4. **shipping** - the shipping policy prices the cart;
5. **total** = discounted subtotal + tax + shipping.

## Conventions

- Money is `decimal.Decimal`, rounded half-up to cents (`shopcart.money`). Floats are rejected.
- Time comes from an injectable `Clock`; tests use `ManualClock`, library code never reads the wall clock.
- Every deliberate error derives from `shopcart.errors.ShopCartError`.

## Development

```
python -m pytest -q
```
