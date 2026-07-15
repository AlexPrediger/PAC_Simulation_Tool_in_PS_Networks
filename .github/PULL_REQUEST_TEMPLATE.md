<!-- Thanks for contributing! Keep PRs focused; see CONTRIBUTING.md. -->

## What & why

<!-- What does this change do, and what problem does it solve? Link any issue: Closes #NN -->

## Checklist

- [ ] `uv run ruff format .` and `uv run ruff check .` pass
- [ ] `uv run basedpyright` passes (strict)
- [ ] `uv run pytest` passes (coverage not reduced)
- [ ] New behavior has tests; bug fixes have a regression test
- [ ] New protocol/feature ships a BVT in `tests/bvt/` (if applicable)
- [ ] Public APIs are type-annotated and documented (docstring + runnable example)
- [ ] Docs still build if docstrings changed (`cd docs && uv run quartodoc build`)

## Notes for reviewers

<!-- Anything worth calling out: trade-offs, follow-ups, areas to scrutinize. -->
