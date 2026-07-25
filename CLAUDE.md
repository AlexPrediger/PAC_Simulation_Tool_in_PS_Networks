# CLAUDE.md

Guidance for Claude Code (and any contributor) working in this repository.

## Project

**pac-sim** — a simulation and demonstration tool for communication in power
supply networks: emulation of legacy protocols and Ethernet-based IEC 61850
communication. Managed with [uv](https://docs.astral.sh/uv/); src layout, import
package `pac_sim`.

## Golden rule: every change is tested, linted, and formatted

No code change is complete until **all** of the following pass. Run them before
considering any task done, and do not report work as finished if any step fails.

```bash
uv run ruff format .        # 1. format
uv run ruff check --fix .   # 2. lint (auto-fix what it can)
uv run basedpyright         # 3. type-check (strict)
uv run pytest               # 4. test with coverage
```

If a command reports problems, fix the root cause and re-run — never disable a
rule, add a blanket `# noqa`, or loosen `pyright`/`ruff` config to make it pass. If
a suppression is genuinely warranted, scope it narrowly (specific rule code,
single line) and add a comment explaining why.

## Automated enforcement (CI & git hooks)

These same checks are enforced mechanically — the rules above are not optional:

- **GitHub Actions** ([.github/workflows/ci.yml](.github/workflows/ci.yml)) runs
  `ruff format --check`, `ruff check`, `basedpyright`, the `bvt` smoke suite
  (fail-fast), then the full `pytest` on every push to `main` and every pull
  request. A red check blocks the merge.
- **pre-commit** ([.pre-commit-config.yaml](.pre-commit-config.yaml)) runs
  `ruff format`, `ruff check --fix`, and `basedpyright` on commit, `pytest` on push.

Enable the hooks once per clone:

```bash
uv run pre-commit install                        # ruff + pyright on commit
uv run pre-commit install --hook-type pre-push   # pytest on push
```

CI is the source of truth; the hooks just catch failures before they reach it.

## Testing requirements

- **Every new function, class, or behavior ships with a test.** New code without
  a corresponding test in `tests/` is incomplete.
- **Every bug fix starts with a failing test** that reproduces the bug, then the
  fix makes it pass (regression test).
- Tests live in `tests/`, named `test_*.py`, mirroring the `src/pac_sim/`
  structure where practical.
- Coverage is reported by default (`--cov=pac_sim`). Do not let a change reduce
  meaningful coverage; add tests for new branches.
- Prefer small, fast, deterministic unit tests. Use fixtures over duplication.

## Build verification tests (BVT)

BVTs are a minimal, fast **smoke suite** that proves each feature's critical path
works end to end — a quick gate to catch a fundamentally broken build before
running everything. They live in [tests/bvt/](tests/bvt/), are tagged with the
`bvt` marker, and may overlap the detailed tests by design.

- Run only the smoke suite: `uv run pytest -m bvt`
- Run everything except BVTs: `uv run pytest -m "not bvt"`
- **Every new protocol/feature ships a small BVT** covering its happy path (e.g.
  [tests/bvt/test_modbus_bvt.py](tests/bvt/test_modbus_bvt.py): build a device →
  serve it over TCP → read it back). Keep each BVT tiny and deterministic.
- Markers are registered in [pyproject.toml](pyproject.toml) and enforced with
  `--strict-markers`; add new markers there before using them.

## Linting & formatting

- **`ruff` is the single source of truth** for both formatting and linting —
  configured in [pyproject.toml](pyproject.toml) (`line-length = 100`,
  `target-version = "py313"`, rule set `E, F, I, N, UP, B, SIM`).
- Always `ruff format` **and** `ruff check`; formatting alone is not enough.
- Import sorting is handled by ruff (rule `I`) — do not hand-order imports or add
  another formatter/isort.

## Type checking

- **Pyright** (via `basedpyright`) runs in **strict** mode over `src` and `tests`,
  configured under `[tool.pyright]` in [pyproject.toml](pyproject.toml). New code
  must be fully type-annotated (public and internal signatures).
- The package ships type info (`py.typed`); keep annotations accurate.
- A clean run must mean *checked and clean* — if you add code in a pattern the
  checker can't yet analyze, don't let it pass silently; make the types explicit.

## Conventions

- Use `from __future__ import annotations` in new modules.
- Add runtime deps with `uv add <pkg>`; dev/tooling deps with `uv add --dev <pkg>`.
  Never edit `dependencies` in `pyproject.toml` by hand — let uv update the lock.
- Keep new domain code in the right subpackage:
  - `protocols/legacy/` — legacy serial protocols (Modbus)
  - `protocols/iec61850/` — GOOSE and the IEC 61850 information model
  - `simulation/` — scenario orchestration, the runtime registry, and gateway
  - `api/` — FastAPI app and the browser UI
  - `cli.py` — command-line surface
- Commit only after the full check sequence above is green.

## Common commands

```bash
uv sync                       # install/update env from the lockfile
uv run pac-sim serve          # run the web UI (also: python -m pac_sim)
uv run pytest -q              # tests
uv run pytest path::test_name # a single test
```
