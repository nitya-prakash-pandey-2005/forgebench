# Add a `click.KeyValue` parameter type for `KEY=VALUE` options

Repository: `/app` (pallets/click at `cf19179e8e2fd54c601378cec9e0d21bb12b6fb1`).

Tools often take repeated `--set key=value` options; today every project re-implements the parsing.

## Requirements

1. `click.KeyValue()` converts `KEY=VALUE` into a `(key, value)` tuple of strings, splitting on the first `=` only (`a=b=c` -> `('a', 'b=c')`).
2. Whitespace around the key is stripped; the value is kept verbatim. An empty value is allowed (`k=` -> `('k', '')`).
3. A missing `=` or an empty key (`=v`) fails with a `BadParameter` whose message contains `expected KEY=VALUE`.
4. `click.KeyValue(value_type=int)` converts the value with that type (`n=3` -> `('n', 3)`); a conversion failure is reported for the value.
5. With `multiple=True` on an option the result is a tuple of pairs, so `dict(...)` works. A tuple value passes through unchanged. The type's `name` is `key=value`.

Export the new type from the top-level `click` package (`click.KeyValue`), alongside the existing parameter types. Do not change existing behaviour: the current test suite must keep passing.
