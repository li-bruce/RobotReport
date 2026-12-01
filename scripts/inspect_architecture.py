"""Read Python source structure without importing application code or state.

Run ``python -m scripts.inspect_architecture [--root PATH] [--json]`` from a
checkout. Only ``app/`` and ``scripts/`` Python files are inspected. The report
contains names, sizes and dependency edges, never source literals or secrets.
"""
from __future__ import annotations

import argparse
import ast
import json
from pathlib import Path
from typing import Any


def _module_name(path: Path) -> str:
    """Convert a source-relative path to its import name, including packages."""
    parts = list(path.with_suffix('').parts)
    if parts[-1] == '__init__':
        parts.pop()
    return '.'.join(parts)


def _dependencies(tree: ast.AST, module: str, package: bool) -> list[str]:
    """Collect syntactic imports, including deferred imports, without executing."""
    result: set[str] = set()
    parent = module.split('.') if package else module.split('.')[:-1]
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            result.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            prefix = parent[:len(parent) - node.level + 1] if node.level else []
            base = '.'.join(prefix + (node.module.split('.') if node.module else []))
            if node.module:
                result.add(base)
            else:
                result.update('.'.join(filter(None, (base, alias.name))) for alias in node.names)
    return sorted(result)


def inspect(root: str | Path) -> dict[str, Any]:
    """Return deterministic source metrics for a checkout without mutating it.

    Args:
        root: Checkout root containing ``app/``; only source directories are read.

    Returns:
        Modules, local dependency edges and direct two-way import pairs. Public
        function counts include nested definitions and methods. Missing docstrings
        and annotations indicate review work, not automatic correctness failures.

    Raises:
        ValueError: The application source directory is absent.
        SyntaxError: A source file cannot be parsed by this Python version.

    Symlinks are skipped. Lazy imports still appear in the graph; a reported pair
    does not establish a runtime circular-import error. No module is imported.
    """
    root = Path(root).resolve()
    if not (root / 'app').is_dir():
        raise ValueError('Expected a checkout containing app/')
    modules = []
    for directory in ('app', 'scripts'):
        folder = root / directory
        if not folder.is_dir() or folder.is_symlink():
            continue
        for path in sorted(folder.rglob('*.py')):
            relative = path.relative_to(root)
            if '__pycache__' in relative.parts or any(p.is_symlink() for p in (path, *path.parents) if p != root):
                continue
            source = path.read_text(encoding='utf-8-sig')
            tree = ast.parse(source, filename=relative.as_posix())
            public = [node for node in ast.walk(tree)
                      if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                      and not node.name.startswith('_')]
            name = _module_name(relative)
            modules.append({
                'module': name, 'path': relative.as_posix(), 'lines': len(source.splitlines()),
                'public_functions': len(public),
                'documented_functions': sum(bool(ast.get_docstring(node)) for node in public),
                'return_annotated_functions': sum(node.returns is not None for node in public),
                'module_documented': bool(ast.get_docstring(tree)),
                'imports': _dependencies(tree, name, path.name == '__init__.py'),
            })
    names = {item['module'] for item in modules}
    graph = {item['module']: set(item['imports']) & names for item in modules}
    for item in modules:
        item['local_dependencies'] = sorted(graph[item['module']])
        del item['imports']
    cycles = sorted({tuple(sorted((left, right))) for left, targets in graph.items()
                     for right in targets if right != left and left in graph[right]})
    fields = ('lines', 'public_functions', 'documented_functions', 'return_annotated_functions')
    totals = {field: sum(item[field] for item in modules) for field in fields}
    return {'totals': {'modules': len(modules), **totals}, 'modules': modules,
            'direct_import_pairs': [list(pair) for pair in cycles],
            'note': 'Static imports include deferred imports; pairs are review hints, not runtime failures.'}


def main(argv: list[str] | None = None) -> int:
    """Print a concise or JSON report; never write a report or touch runtime state."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', default=str(Path(__file__).resolve().parents[1]), help='Checkout root.')
    parser.add_argument('--json', action='store_true', help='Emit deterministic JSON to stdout.')
    args = parser.parse_args(argv)
    report = inspect(args.root)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(report['totals'], ensure_ascii=False))
        for item in sorted(report['modules'], key=lambda item: (-item['lines'], item['path']))[:15]:
            print(f"{item['lines']:5} lines  {len(item['local_dependencies']):2} local imports  {item['path']}")
        print(f"Direct two-way import pairs: {len(report['direct_import_pairs'])}")
        print(report['note'])
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
