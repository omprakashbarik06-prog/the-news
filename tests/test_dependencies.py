"""Every third-party import must be a declared dependency.

This has now bitten twice. First reportlab: the renderer imported it, it was never
declared, and CI failed at collection. Then pymupdf: scripts/check_pdf.py imported it,
it sat in the dev extras, and the 6am workflow - which installs `pip install -e .`,
not the extras - failed with "pymupdf is not installed" and published no edition.

A missing dependency is invisible on a developer machine, because it is already
installed there. This test makes it visible in CI instead of at 6am.
"""

from __future__ import annotations

import ast
import pathlib
import sys
import tomllib

ROOT = pathlib.Path(__file__).resolve().parent.parent

#: import name -> the distribution that provides it, where they differ
DISTRIBUTION = {
    "bs4": "beautifulsoup4",
    "PIL": "pillow",
    "yaml": "PyYAML",
    "fitz": "pymupdf",
    "pymupdf": "pymupdf",
    "sqlalchemy": "SQLAlchemy",
    "readability": "readability-lxml",
    "google": "google-api-python-client",
    "googleapiclient": "google-api-python-client",
    "google_auth_httplib2": "google-auth-httplib2",
}

#: stdlib plus the package's own modules - everything else must be declared
STDLIB = set(sys.stdlib_module_names) | {"paperd", "__future__", "scripts"}


def _declared() -> set[str]:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text())
    names: set[str] = set()
    for spec in data["project"]["dependencies"]:
        names.add(_normalise(spec))
    for extra in (data["project"].get("optional-dependencies") or {}).values():
        for spec in extra:
            names.add(_normalise(spec))
    return names


def _normalise(spec: str) -> str:
    """'pymupdf>=1.24' -> 'pymupdf'; 'PyYAML>=6' -> 'pyyaml'."""
    for sep in (">=", "==", "<=", "~=", ">", "<", "["):
        spec = spec.split(sep)[0]
    return spec.strip().lower()


def _imported(paths: list[pathlib.Path]) -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for base in paths:
        for file in base.rglob("*.py"):
            tree = ast.parse(file.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    roots = [a.name.split(".")[0] for a in node.names]
                elif isinstance(node, ast.ImportFrom):
                    roots = [(node.module or "").split(".")[0]]
                else:
                    continue
                for root in roots:
                    if root and root not in STDLIB:
                        found.setdefault(root, set()).add(str(file.relative_to(ROOT)))
    return found


def test_every_third_party_import_is_declared():
    declared = _declared()
    imported = _imported([ROOT / "src", ROOT / "scripts"])
    assert imported, "the scan found no imports at all - the paths are wrong"

    missing: list[str] = []
    for root, files in sorted(imported.items()):
        distribution = _normalise(DISTRIBUTION.get(root, root))
        if distribution not in declared:
            where = ", ".join(sorted(files)[:2])
            missing.append(f"{root} (needs {distribution}) used in {where}")

    assert not missing, (
        "undeclared dependencies - these import fine on a developer machine and fail "
        "on a clean runner:\n  " + "\n  ".join(missing))


def test_the_guard_script_can_import_what_it_needs():
    """The specific failure: check_pdf.py runs in the workflow, not in the tests."""
    declared = _declared()
    source = (ROOT / "scripts" / "check_pdf.py").read_text(encoding="utf-8")
    if "import pymupdf" in source:
        assert "pymupdf" in declared, (
            "scripts/check_pdf.py imports pymupdf but it is not a runtime dependency, "
            "and the workflow installs only the runtime set")
