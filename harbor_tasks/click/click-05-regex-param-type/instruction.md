# Add a `click.Regex` parameter type that compiles and validates regular expressions

Repository: `/app` (pallets/click at `cf19179e8e2fd54c601378cec9e0d21bb12b6fb1`).

Search-style CLIs take a pattern option; invalid patterns should give a clean usage error, not a traceback.

## Requirements

1. `click.Regex()` compiles the value with `re.compile` and returns the compiled `re.Pattern`.
2. An invalid pattern (e.g. `a(`) fails with a `BadParameter` whose message contains `is not a valid regular expression` followed by the `re` error text.
3. `click.Regex(flags=re.IGNORECASE)` compiles with those flags.
4. `click.Regex(groups=N)` requires exactly `N` capture groups, otherwise it fails with a message containing `capture group`.
5. An already compiled pattern passes through unchanged (still checked against `groups`). The type's `name` is `regex`.

Export the new type from the top-level `click` package (`click.Regex`), alongside the existing parameter types. Do not change existing behaviour: the current test suite must keep passing.
