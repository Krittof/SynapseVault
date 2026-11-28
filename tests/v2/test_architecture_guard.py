"""Modular architecture guard tests (AST static dependency DAG, stdlib-only,
size ceiling, zero private path hardcoding, and optional lazy-load enforcement)."""

from __future__ import annotations

import ast
from pathlib import Path
import re
import sys
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
PKG_ROOT = REPO_ROOT / "llm_memory"
STDLIB_NAMES = set(sys.stdlib_module_names) | {"__future__"}

# Private paths that MUST NEVER appear in any v2 source, UI, optional, migration, or deploy file
FORBIDDEN_PRIVATE_PATTERNS = (
    re.compile(r"C:\\Users\\22531", re.IGNORECASE),
    re.compile(r"C:/Users/22531", re.IGNORECASE),
    re.compile(r"D:\\dsh\b", re.IGNORECASE),
    re.compile(r"D:/dsh\b", re.IGNORECASE),
    re.compile(r"D:\\LSM\b", re.IGNORECASE),
    re.compile(r"D:/LSM\b", re.IGNORECASE),
    re.compile(r"D:\\CodexHome", re.IGNORECASE),
    re.compile(r"local-shell-mcp", re.IGNORECASE),
)

MAX_MODULE_LINES = 550


def _resolve_imports(py_file: Path) -> list[tuple[str, bool]]:
    """Return list of (resolved_top_or_sub_module, is_top_level) from AST imports."""
    tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
    rel = py_file.relative_to(REPO_ROOT).with_suffix("")
    pkg_parts = list(rel.parts[:-1])
    found: list[tuple[str, bool]] = []

    def _visit(node: ast.AST, top_level: bool) -> None:
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.append((alias.name, top_level))
        elif isinstance(node, ast.ImportFrom):
            if node.level and node.level > 0:
                base = pkg_parts[: len(pkg_parts) - (node.level - 1)]
                mod = ".".join(base + ([node.module] if node.module else []))
            else:
                mod = node.module or ""
            if mod:
                found.append((mod, top_level))
        for child in ast.iter_child_nodes(node):
            child_top = top_level and not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            _visit(child, child_top)

    _visit(tree, True)
    return found


class TestModularArchitectureGuard(unittest.TestCase):
    def test_zero_third_party_dependencies_in_llm_memory(self) -> None:
        for py_file in sorted(PKG_ROOT.rglob("*.py")):
            for mod, _top in _resolve_imports(py_file):
                root = mod.split(".")[0]
                if root in ("llm_memory", "optional", "migration"):
                    continue
                self.assertIn(
                    root,
                    STDLIB_NAMES,
                    f"Third-party import '{mod}' forbidden in stdlib-only core: {py_file.relative_to(REPO_ROOT)}",
                )

    def test_unidirectional_dependency_dag(self) -> None:
        # Layer 0: contracts.py -> stdlib ONLY
        contracts = PKG_ROOT / "contracts.py"
        self.assertTrue(contracts.is_file())
        for mod, _ in _resolve_imports(contracts):
            self.assertIn(mod.split(".")[0], STDLIB_NAMES, f"contracts.py must only import stdlib, found {mod}")

        # Layer 1: core/* -> ONLY stdlib, llm_memory.contracts, llm_memory.core.*
        for py_file in sorted((PKG_ROOT / "core").rglob("*.py")):
            for mod, _ in _resolve_imports(py_file):
                self.assertFalse(
                    mod.startswith(("llm_memory.server", "llm_memory.clients", "optional")),
                    f"Layer 1 violation: {py_file.relative_to(REPO_ROOT)} must not import {mod}",
                )

        # Layer 2: server/* -> must NOT import clients/*, and must NEVER top-level import optional/*
        server_dir = PKG_ROOT / "server"
        if server_dir.is_dir():
            for py_file in sorted(server_dir.rglob("*.py")):
                for mod, top_level in _resolve_imports(py_file):
                    self.assertFalse(
                        mod.startswith("llm_memory.clients"),
                        f"Layer 2 violation: {py_file.relative_to(REPO_ROOT)} must not import {mod}",
                    )
                    if mod.startswith("optional"):
                        self.assertFalse(
                            top_level,
                            f"Optional plugin import '{mod}' in {py_file.relative_to(REPO_ROOT)} must be lazy (inside function), never top-level!",
                        )

    def test_no_monolith_python_modules(self) -> None:
        for py_file in sorted(PKG_ROOT.rglob("*.py")):
            lines = py_file.read_text(encoding="utf-8").splitlines()
            self.assertLessEqual(
                len(lines),
                MAX_MODULE_LINES,
                f"Module {py_file.relative_to(REPO_ROOT)} has {len(lines)} lines (> {MAX_MODULE_LINES} modularity ceiling)",
            )

    def test_zero_private_hardcoded_paths_or_lsm_dependency(self) -> None:
        scan_dirs = [
            REPO_ROOT / "llm_memory",
            REPO_ROOT / "optional",
            REPO_ROOT / "migration",
            REPO_ROOT / "ui" / "web-console",
            REPO_ROOT / "ui" / "desktop-3d",
            REPO_ROOT / "deploy",
        ]
        exts = {".py", ".js", ".mjs", ".cjs", ".html", ".css", ".ps1", ".sh", ".json", ".service", ".plist", ".xml"}
        for base in scan_dirs:
            if not base.is_dir():
                continue
            for p in base.rglob("*"):
                if not p.is_file() or p.suffix.lower() not in exts or "node_modules" in p.parts:
                    continue
                txt = p.read_text(encoding="utf-8", errors="replace")
                for pat in FORBIDDEN_PRIVATE_PATTERNS:
                    self.assertIsNone(
                        pat.search(txt),
                        f"Forbidden private/LSM reference '{pat.pattern}' found in {p.relative_to(REPO_ROOT)}",
                    )

    def test_webui_modular_zero_cdn_and_no_monolith(self) -> None:
        web_dir = REPO_ROOT / "ui" / "web-console"
        if not web_dir.is_dir():
            return
        index_html = (web_dir / "index.html").read_text(encoding="utf-8")
        self.assertIsNone(
            re.search(r"<(?:script|link)[^>]+https?://", index_html, re.I),
            "WebUI index.html must have zero external CDN <script>/<link> dependencies",
        )
        views_dir = web_dir / "views"
        self.assertTrue(views_dir.is_dir(), "WebUI views must be split into ES modules under ui/web-console/views/")
        view_files = list(views_dir.glob("*.js"))
        self.assertGreaterEqual(len(view_files), 6)
        for js in list(web_dir.rglob("*.js")):
            lines = js.read_text(encoding="utf-8").splitlines()
            self.assertLessEqual(
                len(lines),
                MAX_MODULE_LINES,
                f"Frontend ES module {js.relative_to(REPO_ROOT)} has {len(lines)} lines (> {MAX_MODULE_LINES})",
            )


if __name__ == "__main__":
    unittest.main()
