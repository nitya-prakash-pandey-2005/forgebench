# Add a `click.CommaList` parameter type for comma-separated values

Repository: `/app` (pallets/click at `cf19179e8e2fd54c601378cec9e0d21bb12b6fb1`).

Users want `--tags a,b,c` in one option instead of repeating `--tag` three times.

## Requirements

1. `click.CommaList()` splits a string on `,` into a tuple of strings, stripping whitespace around each item (`' a, b ,c'` -> `('a', 'b', 'c')`).
2. Empty items are an error (`a,,b`, `a,`), reported as a `BadParameter` whose message contains `empty item`. An empty string gives an empty tuple.
3. `click.CommaList(item_type=int)` converts every item (`1,2,3` -> `(1, 2, 3)`); an invalid item fails with the item type's error.
4. `click.CommaList(unique=True)` rejects duplicates after conversion with a message containing `duplicate item`.
5. A list or tuple value is converted item by item and returned as a tuple. The type's `name` is `list`.

Export the new type from the top-level `click` package (`click.CommaList`), alongside the existing parameter types. Do not change existing behaviour: the current test suite must keep passing.
