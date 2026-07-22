"""Execute the runnable examples embedded in the public docstrings.

The docstring ``Example:`` blocks are executable Quarto cells (``\\`\\`\\`{python}``)
that run when the docs are built. This test keeps them honest without duplicating a
line of example code: it extracts every ``{python}`` block straight from the
package's docstrings and runs it exactly as Quarto would —

* blocks within one docstring share a namespace (Quarto uses one kernel per page), and
* a block tagged ``#| error: true`` is expected to raise (the rest must run clean).

So a documented example that stops importing, crashes, or stops raising when it should
fails here — the docstring stays the single source of truth. Exact-output correctness
of the underlying APIs is covered by the per-module test suites.
"""

from __future__ import annotations

import ast
import contextlib
import io
import re
import textwrap
from pathlib import Path

import pytest

import pac_sim

_PACKAGE_ROOT = Path(pac_sim.__file__).parent
_PYTHON_BLOCK = re.compile(r"```\{python\}\n(.*?)```", re.DOTALL)


class _Example:
    """One docstring and the executable cells it carries."""

    def __init__(self, source: Path, qualname: str, blocks: list[str]) -> None:
        self.source = source
        self.qualname = qualname
        self.blocks = blocks

    def __str__(self) -> str:
        return f"{self.source.relative_to(_PACKAGE_ROOT)}::{self.qualname}"


def _collect_examples() -> list[_Example]:
    examples: list[_Example] = []
    for path in sorted(_PACKAGE_ROOT.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(
                node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef
            ):
                continue
            docstring = ast.get_docstring(node, clean=False)
            if not docstring:
                continue
            blocks = [textwrap.dedent(m.group(1)) for m in _PYTHON_BLOCK.finditer(docstring)]
            if blocks:
                qualname = getattr(node, "name", "<module>")
                examples.append(_Example(path, qualname, blocks))
    return examples


_EXAMPLES = _collect_examples()


def _run(code: str, namespace: dict[str, object]) -> None:
    lines = [line for line in code.splitlines() if not line.lstrip().startswith("#|")]
    exec(compile("\n".join(lines), "<docstring-example>", "exec"), namespace)  # noqa: S102


def _expects_error(code: str) -> bool:
    return bool(re.search(r"#\|\s*error:\s*true", code))


def test_examples_were_found() -> None:
    # Guard against the extractor silently matching nothing (e.g. a fence-syntax change).
    assert len(_EXAMPLES) >= 10


@pytest.mark.parametrize("example", _EXAMPLES, ids=str)
def test_docstring_example_runs(example: _Example) -> None:
    namespace: dict[str, object] = {}
    for block in example.blocks:
        with contextlib.redirect_stdout(io.StringIO()):
            if _expects_error(block):
                with pytest.raises(Exception):  # noqa: B017, PT011 - mirrors `#| error: true`
                    _run(block, namespace)
            else:
                _run(block, namespace)
