"""Whole-installation recovery tests; all records and credentials are synthetic."""
import hashlib
import json
import sqlite3
import stat
import subprocess
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.portability import BundleError, export_bundle, restore_bundle, runtime_lease, verify_bundle


@pytest.fixture
def installation(tmp_path):
    source = tmp_path / "source"
    state = tmp_path / "state"
    for folder in ("app", "scripts", "docs"):
        (source / folder).mkdir(parents=True)
    (source / "app" / "main.py").write_text("# synthetic runtime\n", encoding="utf-8")
    (source / "requirements.lock").write_text("# synthetic lock\n", encoding="utf-8")
    (source / ".env.example").write_text("ROBORT_ADMIN_TOKEN=\n", encoding="utf-8")
    (source / ".env.local").write_text("ROBORT_ADMIN_TOKEN=not-in-source-copy\n", encoding="utf-8")
    (source / "tests").mkdir()
    (source / "tests" / "do-not-copy.txt").write_text("test data")
    state.mkdir()
    for database in ("registry.sqlite3", "clubs.sqlite3", "workspace/business.sqlite3",
                     "clubs/abc/registry.sqlite3", "clubs/abc/workspace/business.sqlite3",
                     "bots/bot-a/transport.sqlite3"):
        path = state / database
        path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(path) as db:
            db.executescript("CREATE TABLE records(id INTEGER PRIMARY KEY,value TEXT);"
                             "INSERT INTO records VALUES(7,'preserved');"
                             "CREATE TABLE outbox(id INTEGER PRIMARY KEY,status TEXT);"
                             "INSERT INTO outbox VALUES(9,'pending');")
    for file, content in {"workspace/uploads/photo.bin": b"camera-content",
                          "clubs/abc/workspace/uploads/movie.bin": b"video-content",
                          "workspace/avatars/portrait.bin": b"avatar-content",
                          "clubs/abc/private.env": b"ROBORT_AI_API_KEY=synthetic-key",
                          "admin.local.json": b'{"admin_token":"synthetic-token"}'}.items():
        path = state / file
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    env = tmp_path / "private.env"
    env.write_text('ROBORT_STATE_DIR="/old/machine/state"\nROBORT_LIVE_SEND=1\n'
                   'ROBORT_AI_API_KEY="synthetic-api-key"\n', encoding="utf-8")
    return source, state, env


def export_fixture(installation, tmp_path):
    source, state, env = installation
    bundle = tmp_path / "system.zip"
    result = export_bundle(source, state, bundle, env_file=env, service_stopped=True)
    return bundle, result


def rewrite_zip(original, destination, transform):
    """Rewrite synthetic archives to test parser boundaries without production data."""
    with zipfile.ZipFile(original) as incoming, zipfile.ZipFile(destination, "w") as outgoing:
        for entry in incoming.infolist():
            name, data, mode = transform(entry.filename, incoming.read(entry.filename), entry.external_attr)
            item = zipfile.ZipInfo(name)
            item.external_attr = mode
            outgoing.writestr(item, data)


def test_multiclub_roundtrip_preserves_records_files_config_and_pending(installation, tmp_path):
    source, state, env = installation
    bundle, result = export_fixture(installation, tmp_path)
    manifest = verify_bundle(bundle)
    assert result["database_count"] == 6
    assert result["sha256"] == hashlib.sha256(bundle.read_bytes()).hexdigest()
    assert "synthetic-api-key" not in json.dumps(result)
    names = {entry["path"] for entry in manifest["files"]}
    assert "application/.env.local" not in names
    assert not any("tests/" in name for name in names)
    destination = tmp_path / "restored"
    report = restore_bundle(bundle, destination)
    assert report["scheduler_enabled"] is False and report["live_send"] is False
    assert (destination / "private/deployment.env").read_bytes() == env.read_bytes()
    restored_env = (destination / "application/.env.local").read_text(encoding="utf-8")
    assert "ROBORT_LIVE_SEND=0" in restored_env
    assert "synthetic-api-key" in restored_env
    assert "/old/machine/state" not in restored_env
    for entry in manifest["files"]:
        target = destination / entry["path"]
        assert hashlib.sha256(target.read_bytes()).hexdigest() == entry["sha256"]
        if entry["kind"] == "sqlite":
            with sqlite3.connect(target) as db:
                assert db.execute("SELECT * FROM records").fetchall() == [(7, "preserved")]
                assert db.execute("SELECT * FROM outbox").fetchall() == [(9, "pending")]


def test_export_requires_offline_confirmation(installation, tmp_path):
    source, state, _ = installation
    with pytest.raises(BundleError, match="service-stopped"):
        export_bundle(source, state, tmp_path / "no.zip")


def test_runtime_lease_blocks_export_and_is_reusable(installation, tmp_path):
    source, state, _ = installation
    with runtime_lease(state):
        with pytest.raises(BundleError, match="running"):
            export_bundle(source, state, tmp_path / "busy.zip", service_stopped=True)
    assert export_bundle(source, state, tmp_path / "ready.zip", service_stopped=True)["database_count"] == 6


def test_running_application_denies_export_and_duplicate_service(tmp_path):
    from fastapi.testclient import TestClient
    from app.main import create_app
    source = Path(__file__).resolve().parents[1]
    state = tmp_path / "runtime-state"
    app = create_app(state, "synthetic-runtime-lease-token-12345", start_scheduler=False, live=False)
    with TestClient(app):
        with pytest.raises(BundleError, match="running"):
            export_bundle(source, state, tmp_path / "active.zip", service_stopped=True)
        with pytest.raises(BundleError, match="running"):
            duplicate = create_app(state, start_scheduler=False, live=False)
            with TestClient(duplicate):
                pytest.fail("A second service must not start on the same state")
    assert not (tmp_path / "active.zip").exists()
    assert export_bundle(source, state, tmp_path / "offline.zip", service_stopped=True)["database_count"] >= 3


def test_database_writer_blocks_export(installation, tmp_path):
    source, state, _ = installation
    with sqlite3.connect(state / "registry.sqlite3") as db:
        db.execute("BEGIN IMMEDIATE")
        with pytest.raises(BundleError, match="being written"):
            export_bundle(source, state, tmp_path / "busy.zip", service_stopped=True)
    assert not (tmp_path / "busy.zip").exists()


def test_committed_wal_data_is_included(installation, tmp_path):
    _, state, _ = installation
    db = sqlite3.connect(state / "registry.sqlite3")
    try:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("INSERT INTO records VALUES(8,'wal-record')")
        db.commit()
        bundle, _ = export_fixture(installation, tmp_path)
        assert not any(entry["path"].endswith(("-wal", "-shm")) for entry in verify_bundle(bundle)["files"])
        restore_bundle(bundle, tmp_path / "restored")
        with sqlite3.connect(tmp_path / "restored/state/registry.sqlite3") as restored:
            assert restored.execute("SELECT value FROM records WHERE id=8").fetchone() == ("wal-record",)
    finally:
        db.close()


def test_existing_export_and_destination_are_never_overwritten(installation, tmp_path):
    bundle, _ = export_fixture(installation, tmp_path)
    before = bundle.read_bytes()
    source, state, _ = installation
    with pytest.raises(BundleError, match="new file"):
        export_bundle(source, state, bundle, service_stopped=True)
    assert bundle.read_bytes() == before
    destination = tmp_path / "present"
    destination.mkdir()
    marker = destination / "do-not-touch"
    marker.write_text("preserve")
    with pytest.raises(BundleError, match="must not exist"):
        restore_bundle(bundle, destination)
    assert marker.read_text() == "preserve"


def test_export_cannot_live_inside_state(installation):
    source, state, _ = installation
    with pytest.raises(BundleError, match="outside"):
        export_bundle(source, state, state / "backup.zip", service_stopped=True)


def test_export_cannot_publish_credentials_in_static_files(installation):
    source, state, _ = installation
    with pytest.raises(BundleError, match="public"):
        export_bundle(source, state, source / "app/static/backup.zip", service_stopped=True)


def test_non_sqlite_file_named_wal_is_preserved(installation, tmp_path):
    _, state, _ = installation
    (state / "notes-wal").write_bytes(b"ordinary file")
    bundle, _ = export_fixture(installation, tmp_path)
    assert "state/notes-wal" in {entry["path"] for entry in verify_bundle(bundle)["files"]}


def test_single_club_cannot_masquerade_as_whole_installation(installation, tmp_path):
    source, state, _ = installation
    with pytest.raises(BundleError, match="top-level"):
        export_bundle(source, state / "clubs/abc", tmp_path / "partial.zip", service_stopped=True)


def test_windows_junction_attribute_is_detected_on_python310():
    from app.portability import _linked
    assert _linked(SimpleNamespace(lstat=lambda: SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=0x400)))
    assert not _linked(SimpleNamespace(lstat=lambda: SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=0x10)))


def test_reparse_directory_is_rejected_before_traversal(installation, tmp_path, monkeypatch):
    from app import portability
    source, state, _ = installation
    original = portability._linked
    monkeypatch.setattr(portability, "_linked", lambda path: path == state / "workspace" or original(path))
    with pytest.raises(BundleError, match="linked directory"):
        export_bundle(source, state, tmp_path / "junction.zip", service_stopped=True)


def test_restore_rejects_destination_created_during_final_publish(installation, tmp_path, monkeypatch):
    from app import portability
    bundle, _ = export_fixture(installation, tmp_path)
    destination = tmp_path / "raced"
    publish = portability._publish_directory
    def race(source, target):
        target.mkdir()
        publish(source, target)
    monkeypatch.setattr(portability, "_publish_directory", race)
    with pytest.raises(OSError):
        restore_bundle(bundle, destination)
    assert destination.exists() and list(destination.iterdir()) == []
    assert not list(tmp_path.glob(".robort-restore-*"))


@pytest.mark.parametrize("path", ["../escape", "/absolute", "C:/drive", "state/../escape",
                                  "state\\escape", "state/CON", "state/end.", "state/x:y"])
def test_unsafe_archive_paths_rejected(installation, tmp_path, path):
    bundle, _ = export_fixture(installation, tmp_path)
    malicious = tmp_path / "malicious.zip"
    rewrite_zip(bundle, malicious, lambda name, data, mode: (path if name == "manifest.json" else name, data, mode))
    with pytest.raises(BundleError):
        restore_bundle(malicious, tmp_path / "restored")
    assert not (tmp_path / "restored").exists()


def test_linked_archive_entry_rejected(installation, tmp_path):
    bundle, _ = export_fixture(installation, tmp_path)
    malicious = tmp_path / "linked.zip"
    rewrite_zip(bundle, malicious, lambda name, data, mode: (name, data, (stat.S_IFLNK | 0o777) << 16 if name.endswith("photo.bin") else mode))
    with pytest.raises(BundleError, match="Linked"):
        verify_bundle(malicious)


def test_duplicate_archive_entry_rejected(installation, tmp_path):
    bundle, _ = export_fixture(installation, tmp_path)
    with zipfile.ZipFile(bundle, "a") as archive:
        with pytest.warns(UserWarning):
            archive.writestr("manifest.json", "{}")
    with pytest.raises(BundleError, match="Duplicate"):
        verify_bundle(bundle)


def test_checksum_corruption_rejected(installation, tmp_path):
    bundle, _ = export_fixture(installation, tmp_path)
    broken = tmp_path / "broken.zip"
    rewrite_zip(bundle, broken, lambda name, data, mode: (name, b"X" * len(data) if name.endswith("photo.bin") else data, mode))
    with pytest.raises(BundleError, match="checksum"):
        restore_bundle(broken, tmp_path / "restored")
    assert not (tmp_path / "restored").exists()


def test_archive_total_and_count_limits(installation, tmp_path):
    bundle, _ = export_fixture(installation, tmp_path)
    with pytest.raises(BundleError, match="size|total"):
        verify_bundle(bundle, max_bytes=50)
    with pytest.raises(BundleError, match="many entries"):
        verify_bundle(bundle, max_files=2)


def test_export_explicit_size_budget_and_override(installation, tmp_path):
    source, state, _ = installation
    with pytest.raises(BundleError, match="limits"):
        export_bundle(source, state, tmp_path / "limited.zip", service_stopped=True, max_bytes=100)
    assert not (tmp_path / "limited.zip").exists()
    result = export_bundle(source, state, tmp_path / "larger.zip", service_stopped=True, max_bytes=1024 ** 3)
    assert result["total_bytes"] > 100


def test_restore_rejects_valid_hash_but_invalid_sqlite(installation, tmp_path):
    bundle, _ = export_fixture(installation, tmp_path)
    broken = tmp_path / "broken-db.zip"
    target = "state/registry.sqlite3"
    bad_data = b"broken-sqlite"
    def alter(name, data, mode):
        if name == target:
            return name, bad_data, mode
        if name == "manifest.json":
            manifest = json.loads(data)
            for entry in manifest["files"]:
                if entry["path"] == target:
                    manifest["total_bytes"] += len(bad_data) - entry["size"]
                    entry["size"] = len(bad_data)
                    entry["sha256"] = hashlib.sha256(bad_data).hexdigest()
            return name, json.dumps(manifest).encode(), mode
        return name, data, mode
    rewrite_zip(bundle, broken, alter)
    with pytest.raises((BundleError, sqlite3.DatabaseError)):
        restore_bundle(broken, tmp_path / "restored")
    assert not (tmp_path / "restored").exists()
    assert not list(tmp_path.glob(".robort-restore-*"))


def test_verify_cli_runs_without_application_dependencies(installation, tmp_path):
    bundle, _ = export_fixture(installation, tmp_path)
    script = Path(__file__).resolve().parents[1] / "scripts/restore_system.py"
    result = subprocess.run([sys.executable, "-S", str(script), str(bundle), "--verify-only"],
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["valid"] is True


def test_real_application_restores_club_password_members_media_and_bot(tmp_path, monkeypatch):
    """Use real platform schemas and HTTP login after moving the state directory."""
    from fastapi.testclient import TestClient
    from app.main import create_app
    from app.members import Members
    from app.password_auth import PasswordAuth
    from app.db import connect
    from app.media import Media
    from app.env_settings import LocalEnv
    monkeypatch.setattr(PasswordAuth, "ITERATIONS", 1000)
    state = tmp_path / "live-state"
    token = "synthetic-migration-admin-token-32-characters"
    password = "synthetic-migration-password-32"
    app = create_app(state, token, start_scheduler=False, live=False)
    platform = app.state.platform
    app.state.passwords.set_initial(password)
    principal = platform.authenticate(token)
    bot = platform.create(principal, {"name": "迁移测试机器人", "chat_id": "migration-test-group"})
    ctx = platform.workspace_context(actor="migration-test", is_admin=True, source="system")
    Members(ctx).touch("迁移会员", "migration-member", source="admin")
    Members(ctx).review("migration-member", "approved")
    media = Media(ctx).save("test.txt", b"migration media fixture", caption="migration fixture")
    directory = app.state.club_hub.directory
    club = directory.create({"name": "迁移分会"})
    child = app.state.club_hub.app_for(club["id"])
    child.state.passwords.set_initial(password)
    child_ctx = child.state.platform.workspace_context(actor="migration-test", is_admin=True, source="system")
    Members(child_ctx).touch("分会会员", "child-member", source="admin")
    Members(child_ctx).review("child-member", "approved")
    directory.status(club["id"], "active")
    root = Path(__file__).resolve().parents[1]
    bundle = tmp_path / "real-system.zip"
    exported = export_bundle(root, state, bundle, service_stopped=True)
    assert exported["database_count"] >= 6
    restored = tmp_path / "restored-real"
    restore_bundle(bundle, restored)
    settings = LocalEnv(restored / "application/.env.local", process={})
    rebuilt = create_app(restored / "state", start_scheduler=False, live=False, _settings=settings)
    with TestClient(rebuilt) as client:
        assert client.post("/auth/login", json={"password": password}).status_code == 200
        assert client.get("/api/bots").json()["bots"][0]["id"] == bot["id"]
        assert client.get("/api/members").json()[0]["name"] == "迁移会员"
        response = client.get("/api/media/" + media["id"] + "/download")
        assert response.status_code == 200 and response.content == b"migration media fixture"
        prefix = "/c/" + club["id"]
        assert client.post(prefix + "/auth/login", json={"password": password}).status_code == 200
        assert client.get(prefix + "/api/members").json()[0]["name"] == "分会会员"
        assert client.get(prefix + "/api/media/" + media["id"] + "/download").status_code != 200
        assert rebuilt.state.scheduler_task is None
