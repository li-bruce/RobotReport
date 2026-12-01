"""Portable, offline snapshots of a complete GatherSpace installation.

This module deliberately depends only on the Python standard library. A fresh
machine can validate and restore a bundle before installing web dependencies.
The running server and exporter share ``runtime_lease``; export also locks every
SQLite database and checks that the state tree did not change during copying.
Archives contain credentials. They belong outside the web/static directory.
"""
from __future__ import annotations

from contextlib import ExitStack, closing, contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
from typing import Iterator
import zipfile

FORMAT = "gatherspace-system-bundle"
VERSION = 1
MAX_FILES = 100_000
MAX_BYTES = 100 * 1024 ** 3
MAX_MANIFEST = 32 * 1024 ** 2
LOCK_NAME = ".runtime.lock"
SOURCE_TOP = {"requirements.txt", "requirements.lock", "README.md", "README.zh-CN.md",
              "LICENSE", "THIRD_PARTY_NOTICES.md", ".env.example", ".gitattributes"}
SOURCE_DIRS = {"app", "scripts", "docs"}
SKIP_DIRS = {"__pycache__", ".pytest_cache", "node_modules", ".git"}
SQLITE_HEADER = b"SQLite format 3\x00"


class BundleError(ValueError):
    """An export or restore could not preserve the declared installation safely."""


def _linked(path: Path) -> bool:
    """Detect POSIX links and Windows reparse points, including Python 3.10 junctions."""
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 0x400)


def _publish_directory(source: Path, destination: Path) -> None:
    """Atomically rename without replacing even an empty racing destination."""
    if os.name == "nt":
        os.rename(source, destination)
        return
    if sys.platform.startswith("linux"):
        import ctypes
        native = ctypes.CDLL(None, use_errno=True)
        rename = getattr(native, "renameat2", None)
        if rename is None:
            raise BundleError("This platform lacks atomic no-replace directory rename")
        rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        rename.restype = ctypes.c_int
        # AT_FDCWD=-100; RENAME_NOREPLACE=1. Both paths are on the same filesystem.
        if rename(-100, os.fsencode(source), -100, os.fsencode(destination), 1) != 0:
            code = ctypes.get_errno()
            raise OSError(code, os.strerror(code), str(destination))
        return
    raise BundleError("One-step restore currently supports Windows and Linux")


def _private(path: Path, *, directory: bool = False) -> None:
    """Restrict new POSIX files; Windows uses the destination directory ACL."""
    try:
        path.chmod(0o700 if directory else 0o600)
    except OSError:
        if os.name != "nt":
            raise


@contextmanager
def runtime_lease(state_root: Path | str):
    """Hold the installation's exclusive process lease until context exit.

    The server holds this for its lifespan. Export obtains the same nonblocking
    lock after the operator has stopped the service. OS locks are released on
    process exit, so stale lock files never require deletion.
    """
    root = Path(state_root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    lock = root / LOCK_NAME
    if lock.exists() and _linked(lock):
        raise BundleError("Runtime lock must not be a symbolic link")
    handle = lock.open("a+b")
    _private(lock)
    acquired = False
    try:
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            acquired = True
        except (OSError, IOError):
            raise BundleError("Service is running or another export holds the state lock; stop it first") from None
        yield
    finally:
        if acquired:
            handle.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        handle.close()


def _safe_name(name: str) -> str:
    """Accept one portable archive path, rejecting Windows and POSIX escapes."""
    if not isinstance(name, str) or not name or "\\" in name or "\x00" in name:
        raise BundleError("Invalid archive path")
    path = PurePosixPath(name)
    if path.is_absolute() or str(path) != name or len(name) > 1024:
        raise BundleError("Noncanonical archive path")
    for part in path.parts:
        if (part in (".", "..") or part.endswith((".", " "))
                or re.search(r'[<>:"|?*\x00-\x1f]', part)
                or re.fullmatch(r"(?i)(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?", part)):
            raise BundleError("Unsafe archive path")
    return name


def _tree(root: Path) -> dict[str, tuple[int, int]]:
    """Inventory all private state, excluding only transient locks/SQLite journals."""
    result = {}
    for folder, dirs, files in os.walk(root, followlinks=False):
        for name in list(dirs):
            path = Path(folder) / name
            if _linked(path):
                raise BundleError("State directory contains a linked directory")
        for name in files:
            path = Path(folder) / name
            if _linked(path) or not stat.S_ISREG(path.lstat().st_mode):
                raise BundleError("State directory contains a linked or nonregular file")
            rel = path.relative_to(root).as_posix()
            if name == LOCK_NAME:
                continue
            # A user file ending in '-wal' is still data unless it is an actual
            # companion of a SQLite file included in this same snapshot.
            companion = next((suffix for suffix in ("-wal", "-shm", "-journal") if name.endswith(suffix)), None)
            if companion:
                database = path.with_name(name[:-len(companion)])
                if database.is_file() and not _linked(database) and _is_sqlite(database):
                    continue
            _safe_name("state/" + rel)
            info = path.stat()
            result[rel] = (info.st_size, info.st_mtime_ns)
            if len(result) > MAX_FILES:
                raise BundleError("State contains too many files")
    return result


def _is_sqlite(path: Path) -> bool:
    """Recognize SQLite by its header, including databases without a suffix."""
    with path.open("rb") as handle:
        return handle.read(16) == SQLITE_HEADER


def _check_db(path: Path) -> None:
    """Fail closed on a corrupt database without modifying its contents."""
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise BundleError("SQLite integrity check failed")
    except sqlite3.DatabaseError:
        raise BundleError("SQLite integrity check failed") from None


def _sha(path: Path) -> str:
    """Hash a file with bounded memory, including large photo/video bundles."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _source_files(source: Path) -> Iterator[Path]:
    """Yield deployable source only; omit virtual environments and private local files."""
    for folder in sorted(SOURCE_DIRS):
        base = source / folder
        if not base.is_dir() or _linked(base):
            raise BundleError("Application source directory is missing or linked")
        for parent, dirs, files in os.walk(base, followlinks=False):
            dirs[:] = [name for name in dirs if name not in SKIP_DIRS]
            for name in dirs:
                path = Path(parent) / name
                if _linked(path):
                    raise BundleError("Application source contains a linked directory")
            for name in sorted(files):
                if name.endswith((".pyc", ".pyo", ".log", ".local.json")):
                    continue
                path = Path(parent) / name
                if _linked(path) or not path.is_file():
                    raise BundleError("Application source contains a linked file")
                yield path
    for name in sorted(SOURCE_TOP):
        path = source / name
        if path.is_file():
            if _linked(path):
                raise BundleError("Application source contains a linked file")
            yield path


def _service_stopped(name: str | None) -> None:
    """Optionally verify a known systemd unit is inactive, without stopping it."""
    if name is None:
        return
    if not re.fullmatch(r"[a-zA-Z0-9_.@-]+(?:\.service)?", name):
        raise BundleError("Invalid systemd service name")
    result = subprocess.run(["systemctl", "show", name, "--property=ActiveState", "--value"],
                            capture_output=True, text=True, timeout=15, check=False)
    if result.returncode != 0 or result.stdout.strip() not in ("inactive", "failed"):
        raise BundleError("The specified systemd service has not stopped")


def export_bundle(source: Path | str, state: Path | str, output: Path | str, *,
                  env_file: Path | str | None = None, service_stopped: bool = False,
                  service_name: str | None = None, max_bytes: int = MAX_BYTES) -> dict:
    """Write an immutable installation ZIP after an explicit offline declaration.

    ``source`` is the release checkout, ``state`` the top-level state (all clubs),
    and ``env_file`` the actual private startup environment. The output must be
    outside state and must not exist. No credential values are returned/logged.
    """
    source, state, output = Path(source).absolute(), Path(state).absolute(), Path(output).absolute()
    if (source.exists() and _linked(source)) or (state.exists() and _linked(state)):
        raise BundleError("Source and state roots must not be linked directories")
    source, state = source.resolve(), state.resolve()
    if not service_stopped:
        raise BundleError("Stop the service and pass --service-stopped before exporting")
    if type(max_bytes) is not int or not 1 <= max_bytes <= 1024 ** 5:
        raise BundleError("Export size limit must be between 1 byte and 1 PiB")
    if not state.is_dir() or not (state / "registry.sqlite3").is_file():
        raise BundleError("Choose the complete installation state containing registry.sqlite3")
    if (output.exists() or output.is_symlink() or output.resolve().is_relative_to(state)
            or output.resolve().is_relative_to(source / "app")):
        raise BundleError("Output must be a new file outside state and application/public directories")
    if state.parent.name == "clubs" and (state.parent.parent / "clubs.sqlite3").is_file():
        raise BundleError("Export the top-level platform state, not one club directory")
    if (state / "clubs").exists() and _linked(state / "clubs"):
        raise BundleError("Club state must not be linked outside the installation")
    _service_stopped(service_name)
    output.parent.mkdir(parents=True, exist_ok=True)
    entries = []
    used = set()
    total = 0
    with runtime_lease(state), tempfile.TemporaryDirectory(prefix="robort-export-", dir=output.parent) as tmp:
        temporary = Path(tmp)
        _private(temporary, directory=True)
        archive_path = temporary / "bundle.zip"
        inventory = _tree(state)
        with ExitStack() as stack, zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED,
                                                  compresslevel=6, allowZip64=True) as archive:
            def add(path: Path, name: str, kind: str):
                nonlocal total
                _safe_name(name)
                key = name.casefold()
                if key in used:
                    raise BundleError("Duplicate portable archive path")
                used.add(key)
                size = path.stat().st_size
                total += size
                if total > max_bytes or len(entries) >= MAX_FILES:
                    raise BundleError("Export exceeds the configured bundle limits")
                digest = hashlib.sha256()
                info = zipfile.ZipInfo(name)
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = (stat.S_IFREG | 0o600) << 16
                with path.open("rb") as incoming, archive.open(info, "w", force_zip64=True) as target:
                    copied = 0
                    for block in iter(lambda: incoming.read(1024 * 1024), b""):
                        copied += len(block)
                        if copied > size:
                            raise BundleError("A source file changed during export")
                        digest.update(block)
                        target.write(block)
                if copied != size:
                    raise BundleError("A source file changed during export")
                entries.append({"path": name, "size": size, "sha256": digest.hexdigest(), "kind": kind})

            # Hold write reservations on every database together. A second read
            # connection snapshots committed WAL pages without mutating originals.
            databases = []
            for relative in sorted(inventory):
                path = state / relative
                is_database = _is_sqlite(path)
                if path.suffix in (".sqlite3", ".sqlite", ".db") and not is_database:
                    raise BundleError("A database file has an invalid SQLite header")
                if is_database:
                    db = sqlite3.connect(path, timeout=0)
                    stack.callback(db.close)
                    try:
                        db.execute("BEGIN IMMEDIATE")
                    except sqlite3.OperationalError:
                        raise BundleError("A database is being written; stop every service/worker first") from None
                    databases.append(relative)
            for relative in sorted(inventory):
                path = state / relative
                if relative in databases:
                    snapshot = temporary / (str(len(entries)) + ".sqlite3")
                    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as reader:
                        with closing(sqlite3.connect(snapshot)) as writer:
                            reader.backup(writer)
                    _check_db(snapshot)
                    add(snapshot, "state/" + relative, "sqlite")
                else:
                    add(path, "state/" + relative, "state")
            for path in _source_files(source):
                add(path, "application/" + path.relative_to(source).as_posix(), "source")
            if env_file is not None:
                environment = Path(env_file)
                if not environment.is_file() or _linked(environment) or environment.stat().st_size > 512 * 1024:
                    raise BundleError("Private environment file is missing, linked or too large")
                add(environment, "private/deployment.env", "environment")
            if _tree(state) != inventory:
                raise BundleError("State changed during export; stop all writers and retry")
            manifest = {"format": FORMAT, "version": VERSION,
                        "created_at": datetime.now(timezone.utc).isoformat(),
                        "python": ".".join(map(str, sys.version_info[:3])),
                        "offline": True, "files": entries, "total_bytes": total,
                        "database_count": len(databases), "contains_credentials": True}
            archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"))
        _private(archive_path)
        verify_bundle(archive_path, max_bytes=max_bytes)
        # Both paths are on the same filesystem. Atomic exclusive linking
        # publishes a complete archive and refuses a racing preexisting target.
        if os.name == "nt":
            # Windows rename is atomic and refuses an existing destination.
            os.rename(archive_path, output)
        else:
            os.link(archive_path, output)
    return {"path": str(output), "sha256": _sha(output), "files": len(entries),
            "database_count": manifest["database_count"], "total_bytes": total}


def _manifest(archive: zipfile.ZipFile, max_bytes: int, max_files: int) -> tuple[dict, dict]:
    """Validate paths and declared budgets before reading any payload bytes."""
    infos = archive.infolist()
    if len(infos) > max_files + 1:
        raise BundleError("Archive has too many entries")
    names = {}
    folded = set()
    size = 0
    for item in infos:
        _safe_name(item.filename)
        mode = item.external_attr >> 16
        if item.is_dir() or item.flag_bits & 1 or (stat.S_IFMT(mode) not in (0, stat.S_IFREG)):
            raise BundleError("Linked, encrypted or nonregular archive entries are not supported")
        if item.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise BundleError("Unsupported archive compression")
        if item.filename.casefold() in folded:
            raise BundleError("Duplicate archive path")
        folded.add(item.filename.casefold())
        names[item.filename] = item
        size += item.file_size
        if item.file_size < 0 or size > max_bytes + MAX_MANIFEST:
            raise BundleError("Archive exceeds the restore size limit")
    if "manifest.json" not in names or names["manifest.json"].file_size > MAX_MANIFEST:
        raise BundleError("Missing or oversized manifest")
    try:
        manifest = json.loads(archive.read("manifest.json"))
    except (ValueError, UnicodeError):
        raise BundleError("Invalid manifest JSON") from None
    if (not isinstance(manifest, dict) or manifest.get("format") != FORMAT
            or manifest.get("version") != VERSION or manifest.get("offline") is not True):
        raise BundleError("Unsupported bundle format/version or nonoffline snapshot")
    files = manifest.get("files")
    if not isinstance(files, list) or len(files) > max_files:
        raise BundleError("Invalid manifest file list")
    expected = set()
    data_size = 0
    sqlite_count = 0
    for entry in files:
        if (not isinstance(entry, dict) or set(entry) != {"path", "size", "sha256", "kind"}
                or type(entry["size"]) is not int or entry["size"] < 0
                or not isinstance(entry["kind"], str)
                or not re.fullmatch("[0-9a-f]{64}", str(entry["sha256"]))):
            raise BundleError("Invalid manifest entry")
        name = _safe_name(entry["path"])
        if name in expected or name not in names or name == "manifest.json":
            raise BundleError("Manifest paths do not match archive")
        prefix = name.split("/", 1)[0]
        kinds = {"state": {"state", "sqlite"}, "application": {"source"}, "private": {"environment"}}
        if "/" not in name or prefix not in kinds or entry["kind"] not in kinds[prefix]:
            raise BundleError("Invalid entry category")
        if prefix == "private" and name != "private/deployment.env":
            raise BundleError("Unknown private configuration entry")
        if names[name].file_size != entry["size"]:
            raise BundleError("Manifest size mismatch")
        expected.add(name)
        data_size += entry["size"]
        sqlite_count += entry["kind"] == "sqlite"
    if set(names) != expected | {"manifest.json"} or data_size > max_bytes or manifest.get("total_bytes") != data_size:
        raise BundleError("Archive inventory or total size mismatch")
    if type(manifest.get("database_count")) is not int or manifest["database_count"] != sqlite_count:
        raise BundleError("Database inventory mismatch")
    for required in ("application/app/main.py", "application/requirements.lock", "state/registry.sqlite3"):
        if required not in expected:
            raise BundleError("Bundle is missing a required runtime component")
    return manifest, names


def _copy_checked(archive: zipfile.ZipFile, entry: dict, destination: Path | None = None) -> None:
    """Stream one entry, enforce its exact length and hash, optionally save privately."""
    digest, total = hashlib.sha256(), 0
    with archive.open(entry["path"], "r") as incoming, ExitStack() as stack:
        target = None
        if destination:
            destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            target = stack.enter_context(destination.open("xb"))
            _private(destination)
        for block in iter(lambda: incoming.read(1024 * 1024), b""):
            total += len(block)
            if total > entry["size"]:
                raise BundleError("Decompressed entry exceeds its declared size")
            digest.update(block)
            if target:
                target.write(block)
    if total != entry["size"] or digest.hexdigest() != entry["sha256"]:
        raise BundleError("Archive content checksum mismatch")


def verify_bundle(bundle: Path | str, *, max_bytes=MAX_BYTES, max_files=MAX_FILES) -> dict:
    """Validate every path, size and content hash without extracting or executing."""
    try:
        with zipfile.ZipFile(bundle) as archive:
            manifest, _ = _manifest(archive, max_bytes, max_files)
            for entry in manifest["files"]:
                _copy_checked(archive, entry)
        return manifest
    except (zipfile.BadZipFile, RuntimeError, EOFError) as error:
        raise BundleError("Archive is damaged or unsupported") from error


def restore_bundle(bundle: Path | str, destination: Path | str, *, max_bytes=MAX_BYTES,
                   max_files=MAX_FILES) -> dict:
    """Restore into a NEW directory, validate DBs, then publish by directory rename.

    Existing targets are never replaced. Original private environment is retained
    under ``private/``; the runnable environment overrides only state path and
    live sending. Historical data, notification statuses and credentials are not
    rewritten. The provided launcher disables all schedulers until explicitly
    started with ``--enable-live`` after old-server cutover.
    """
    target = Path(destination).absolute()
    if target.exists() or target.is_symlink():
        raise BundleError("Restore destination must not exist")
    target.parent.mkdir(parents=True, exist_ok=True)
    parent = target.parent.resolve()
    target = parent / target.name
    manifest = verify_bundle(bundle, max_bytes=max_bytes, max_files=max_files)
    required = manifest["total_bytes"] + 128 * 1024 ** 2
    if shutil.disk_usage(parent).free < required:
        raise BundleError("Not enough free disk space for restore")
    staging = Path(tempfile.mkdtemp(prefix=".robort-restore-", dir=parent))
    _private(staging, directory=True)
    try:
        with zipfile.ZipFile(bundle) as archive:
            # Revalidate on the opened descriptor, then check every streamed file
            # again. A replaced archive cannot bypass the extraction checks.
            current, _ = _manifest(archive, max_bytes, max_files)
            if current != manifest:
                raise BundleError("Archive changed between verification and restore")
            for entry in manifest["files"]:
                _copy_checked(archive, entry, staging / entry["path"])
        for entry in manifest["files"]:
            if entry["kind"] == "sqlite":
                _check_db(staging / entry["path"])
        saved_env = staging / "private" / "deployment.env"
        raw = saved_env.read_text(encoding="utf-8-sig") if saved_env.exists() else ""
        # Preserve unknown future keys verbatim; only these deployment-local
        # values must differ after moving the directory to a new machine.
        lines = [line for line in raw.splitlines()
                 if not re.match(r"^\s*(ROBORT_STATE_DIR|ROBORT_LIVE_SEND)\s*=", line)]
        lines += ["ROBORT_STATE_DIR=" + json.dumps(str(target / "state")), "ROBORT_LIVE_SEND=0"]
        environment = staging / "application" / ".env.local"
        environment.write_text("\n".join(lines) + "\n", encoding="utf-8")
        _private(environment)
        report = {"format": FORMAT, "version": VERSION, "restored_at": datetime.now(timezone.utc).isoformat(),
                  "bundle_sha256": _sha(Path(bundle)), "files": len(manifest["files"]),
                  "database_count": manifest["database_count"], "live_send": False,
                  "scheduler_enabled": False, "state": str(target / "state")}
        (staging / "restore-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        (staging / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        if target.exists() or target.is_symlink():
            raise BundleError("Restore destination appeared during extraction")
        _publish_directory(staging, target)
        return report | {"destination": str(target)}
    finally:
        if staging.exists():
            shutil.rmtree(staging)
