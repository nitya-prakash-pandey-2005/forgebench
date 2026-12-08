# Harbor task packages: pallets/click (Innodata Track 1 submission format)

Five feature-development tasks generated from **pallets/click 8.5.1** at base commit
`cf19179e8e2fd54c601378cec9e0d21bb12b6fb1` (all 2,356 existing tests pass there), packaged for **Harbor 0.25.x**.

| Task | Feature | Feature tests (FAIL_TO_PASS) |
|---|---|---|
| `click-01-duration-param-type` | `click.Duration`: `1h30m` -> seconds, unit rules, errors | 13 |
| `click-02-key-value-param-type` | `click.KeyValue`: `KEY=VALUE` pairs, typed values, `multiple=True` | 4 |
| `click-03-comma-list-param-type` | `click.CommaList`: comma lists, typed items, `unique=True` | 4 |
| `click-04-byte-size-param-type` | `click.ByteSize`: `10MB` / `512KiB` -> bytes, decimals, `max=` | 13 |
| `click-05-regex-param-type` | `click.Regex`: compiled patterns, flags, required capture groups | 4 |

Each package: `instruction.md` (the only file the solver sees), `solution/solution.patch` + `solve.sh`,
`tests/` (`test_feature.py`, `fail_to_pass.json`, `pass_to_pass.json` = the 2,356 existing tests, `test.sh`, `reward.py`),
`environment/Dockerfile` (clones click and checks out the base commit), `task.toml` (repository, `base_commit`, licence).

Reward (in `tests/reward.py`): 0.0 if any regression test fails, otherwise the share of feature tests that pass.

## Regenerate and validate

```bash
git clone https://github.com/pallets/click out/ext/click && git -C out/ext/click checkout cf19179e8e2fd54c601378cec9e0d21bb12b6fb1
python -m venv out/click-venv && out/click-venv/bin/pip install -e out/ext/click "pytest>=8"   # Windows: out\click-venv\Scripts\
out/click-venv/bin/python harbor_tasks/build_click_tasks.py --repo out/ext/click --out harbor_tasks/click
```

The builder proves every task before writing it: feature tests fail on the base commit (nop), pass with the reference
patch (oracle), and the existing suite stays green. Log of the run that produced these packages:

```
base commit cf19179e8e2f: 2356 existing tests pass
[1] duration-param-type: nop fails 13, oracle passes 13/13, regression failures 0 -> OK
[2] key-value-param-type: nop fails 4, oracle passes 4/4, regression failures 0 -> OK
[3] comma-list-param-type: nop fails 4, oracle passes 4/4, regression failures 0 -> OK
[4] byte-size-param-type: nop fails 13, oracle passes 13/13, regression failures 0 -> OK
[5] regex-param-type: nop fails 4, oracle passes 4/4, regression failures 0 -> OK
5 task packages -> harbor_tasks/click
```

Harbor validation matrix (Docker running, `pip install "harbor==0.25.*"`):

```bash
harbor run -p harbor_tasks/click/<task> -a nop    -k 1 -o out/harbor/nop    --no-delete -y   # expected reward 0.0
harbor run -p harbor_tasks/click/<task> -a oracle -k 1 -o out/harbor/oracle --no-delete -y   # expected reward 1.0
```

Measured on 8 Dec 2026 with Harbor 0.25 and Docker 29.6 (one trial per task and agent):

| Task | nop | oracle | click regression suite |
|---|---|---|---|
| click-01-duration-param-type | 0.0 (13 feature tests fail) | 1.0 | 2,434 passed |
| click-02-key-value-param-type | 0.0 (4 fail) | 1.0 | 2,434 passed |
| click-03-comma-list-param-type | 0.0 (4 fail) | 1.0 | 2,434 passed |
| click-04-byte-size-param-type | 0.0 (13 fail) | 1.0 | 2,434 passed |
| click-05-regex-param-type | 0.0 (4 fail) | 1.0 | 2,434 passed |

Task files use LF line endings (`git apply` rejects a CRLF patch), and the image installs `less` because click's pager tests call it.
