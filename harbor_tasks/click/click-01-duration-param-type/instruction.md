# Add a `click.Duration` parameter type for human-readable time spans

Repository: `/app` (pallets/click at `cf19179e8e2fd54c601378cec9e0d21bb12b6fb1`).

CLI users want to pass timeouts such as `--timeout 1h30m` instead of raw seconds.

## Requirements

1. `click.Duration()` converts strings made of one or more `<integer><unit>` parts into a total number of seconds (`int`). Units: `d` (86400), `h` (3600), `m` (60), `s` (1). Example: `1h30m` -> `5400`, `45s` -> `45`, `2d` -> `172800`.
2. Parts may appear in any order but each unit at most once (`1h1h` is invalid). Upper-case units are accepted (`10M` -> `600`).
3. A plain integer string such as `90` is accepted as seconds.
4. Anything else (empty string, `abc`, `5x`, `-5s`, `1.5h`) fails with a `BadParameter` whose message contains `is not a valid duration`.
5. An `int` value passes through unchanged. The type's `name` is `duration`.

Export the new type from the top-level `click` package (`click.Duration`), alongside the existing parameter types. Do not change existing behaviour: the current test suite must keep passing.
