# Add a `click.ByteSize` parameter type for sizes such as `10MB` or `512KiB`

Repository: `/app` (pallets/click at `cf19179e8e2fd54c601378cec9e0d21bb12b6fb1`).

Options such as `--max-upload 25MB` should be validated and converted to bytes by Click itself.

## Requirements

1. `click.ByteSize()` converts `<number><unit>` to an `int` number of bytes. Decimal units: `B`, `KB`, `MB`, `GB` (powers of 1000). Binary units: `KiB`, `MiB`, `GiB` (powers of 1024).
2. Units are case-insensitive and may be separated from the number by spaces (`10 mb` -> `10000000`). A bare integer means bytes.
3. Decimal numbers are allowed and the result is rounded down (`1.5KB` -> `1500`, `0.5KiB` -> `512`).
4. Negative numbers, unknown units and empty input fail with a `BadParameter` whose message contains `is not a valid size`.
5. `click.ByteSize(max=...)` rejects larger values with a message containing `exceeds the maximum`. An `int` passes through (still checked against `max`). The type's `name` is `size`.

Export the new type from the top-level `click` package (`click.ByteSize`), alongside the existing parameter types. Do not change existing behaviour: the current test suite must keep passing.
