"""The inspection command parses source without executing modules or reading state."""
from pathlib import Path

import pytest

from scripts.inspect_architecture import inspect, main


def test_inspector_is_deterministic_and_does_not_execute(tmp_path, capsys):
    app = tmp_path / 'app'
    app.mkdir()
    (app / '__init__.py').write_text('', encoding='utf-8')
    (app / 'first.py').write_text(
        'from .second import other\nraise RuntimeError("must not execute")\n'
        'def documented() -> int:\n    """Return one."""\n    return 1\n', encoding='utf-8')
    (app / 'second.py').write_text(
        'def other():\n    from .first import documented\n    return documented()\n', encoding='utf-8')
    (tmp_path / 'state').mkdir()
    (tmp_path / 'state' / 'private.py').write_text('not valid Python and private', encoding='utf-8')
    before = {p.relative_to(tmp_path): p.read_bytes() for p in tmp_path.rglob('*') if p.is_file()}
    report = inspect(tmp_path)
    assert report == inspect(tmp_path)
    assert report['totals']['modules'] == 3
    assert report['totals']['public_functions'] == 2
    assert report['totals']['documented_functions'] == 1
    assert report['totals']['return_annotated_functions'] == 1
    assert report['direct_import_pairs'] == [['app.first', 'app.second']]
    assert all(item['path'].startswith('app/') for item in report['modules'])
    assert main(['--root', str(tmp_path), '--json']) == 0
    assert 'must not execute' not in capsys.readouterr().out
    assert before == {p.relative_to(tmp_path): p.read_bytes() for p in tmp_path.rglob('*') if p.is_file()}


def test_inspector_resolves_package_imports(tmp_path):
    app = tmp_path / 'app'
    (app / 'formats').mkdir(parents=True)
    (app / '__init__.py').write_text('from . import service\n', encoding='utf-8')
    (app / 'service.py').write_text('from .formats import common\n', encoding='utf-8')
    (app / 'formats' / '__init__.py').write_text('from .. import service\n', encoding='utf-8')
    (app / 'formats' / 'common.py').write_text('', encoding='utf-8')
    report = inspect(tmp_path)
    modules = {row['module']: row for row in report['modules']}
    assert modules['app']['local_dependencies'] == ['app.service']
    assert modules['app.formats']['local_dependencies'] == ['app.service']
    assert ['app.formats', 'app.service'] in report['direct_import_pairs']


def test_inspector_requires_checkout(tmp_path):
    with pytest.raises(ValueError, match='app/'):
        inspect(tmp_path)
