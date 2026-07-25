# Contributing to pac-sim

Thanks for your interest in improving **pac-sim**! This guide covers the
practical setup; [CLAUDE.md](CLAUDE.md) holds the fuller engineering rules that
every change is expected to follow.

## Prerequisites

- **Python 3.13+**
- **[uv](https://docs.astral.sh/uv/)** for environment and dependency management

## Setup

```bash
git clone https://github.com/AlexPrediger/PAC_Simulation_Tool_in_PS_Networks.git
cd PAC_Simulation_Tool_in_PS_Networks

uv sync                                           # create the venv from the lockfile
uv run pre-commit install                         # ruff + pyright on commit
uv run pre-commit install --hook-type pre-push    # pytest on push
```

## The golden rule: every change is tested, linted, and formatted

No change is complete until **all** of the following pass. Run them before
opening a pull request:

```bash
uv run ruff format .        # 1. format
uv run ruff check --fix .   # 2. lint (auto-fix what it can)
uv run basedpyright         # 3. type-check (strict)
uv run pytest               # 4. test with coverage
```

Fix the root cause rather than disabling a rule. If a suppression is genuinely
warranted, scope it narrowly (specific rule code, single line) with a comment
explaining why.

## Testing

- **Every new function, class, or behavior ships with a test** in `tests/`,
  mirroring the `src/pac_sim/` layout.
- **Every bug fix starts with a failing test** that reproduces the bug.
- **Every new protocol/feature ships a small BVT** (build-verification test) in
  [tests/bvt/](tests/bvt/) covering its happy path. Run the smoke suite alone
  with `uv run pytest -m bvt`.
- Docstring `Example:` blocks are executable Quarto `{python}` cells: they run
  when the docs are built and are exercised by
  [tests/test_documented_examples.py](tests/test_documented_examples.py). Keep
  them correct and deterministic (no socket binding).

## Dependencies

- Runtime deps: `uv add <pkg>` · dev/tooling deps: `uv add --dev <pkg>`.
- Never hand-edit dependency versions in `pyproject.toml` — let uv update the
  lock so `uv.lock` stays reproducible.

## Documentation

The API reference is generated from docstrings with Quarto + quartodoc. Preview
your docstring changes locally:

```bash
cd docs
uv run quartodoc build   # regenerate reference pages
quarto preview           # live-reloading site (needs the Quarto CLI)
```

## Pull requests

- Branch off `main`; keep PRs focused.
- Ensure the full check sequence above is green (CI enforces the same on Linux
  and Windows, plus a coverage floor).
- Write a clear description of the change and its motivation. New behavior needs
  tests; bug fixes need a regression test.

## Where code goes

- `protocols/legacy/` — legacy serial protocols (Modbus)
- `protocols/iec61850/` — GOOSE and the IEC 61850 information model
- `simulation/` — scenario orchestration, the runtime registry, and gateway
- `api/` — FastAPI app and the browser UI
- `cli.py` — command-line surface
