"""Crash-safe project state. Only a release referenced by state.json is published."""
from contextlib import contextmanager, nullcontext, suppress
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
from threading import local
from time import monotonic, sleep
from uuid import uuid4


def _check(path, directory=False):
    """Reject indirections, including Windows junctions and shared file inodes."""
    info = path.lstat()
    reparse = getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    matches = (stat.S_ISDIR(info.st_mode) if directory else
               stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
    if reparse or not matches:
        raise ValueError(f"路径不是独立的本地{'目录' if directory else '文件'}：{path.name}")


def _directory(path):
    path.mkdir(exist_ok=True)
    _check(path, directory=True)
    return path


def _encode(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def _write(path, data):
    # Keep the temporary sibling independent of the destination name. With
    # evidence/<64 hex>.json, repeating the name can exceed Windows MAX_PATH
    # even when the final path is valid. Retain same-volume atomic replacement.
    tmp = path.with_name(f".{uuid4().hex}.tmp")
    try:
        with tmp.open("xb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        # On Windows even a short-lived read handle (progress polling, another
        # process reading the same order) may prevent replacement. Keep the
        # original sibling and generation under the writer lock on retry.
        for delay in (.015,.035,.08,.16,.32,.6,None):
            try:
                os.replace(tmp, path)
                break
            except OSError as exc:
                if delay is None or getattr(exc,"winerror",None) not in (5,32,33):
                    raise
                sleep(delay)
    finally:
        with suppress(FileNotFoundError):
            tmp.unlink()


def _hashes(root):
    result = {}

    def visit(folder):
        _check(folder, directory=True)
        for item in sorted(folder.iterdir()):
            if stat.S_ISDIR(item.lstat().st_mode):
                visit(item)
                continue
            _check(item)
            if item == root / "manifest.json":
                continue
            digest = sha256()
            with item.open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(block)
            result[item.relative_to(root).as_posix()] = digest.hexdigest()

    visit(root)
    return result


def _delivery(revision, token):
    if type(revision) is not int or revision < 1 or not re.fullmatch("[0-9a-f]{32}", token):
        raise ValueError("交付标识无效。")
    return f"deliveries/r{revision:03d}-m1-{token}"


def _validate(state):
    rev = state["revision"]
    history = state["history"]
    if type(rev) is not int or rev < 0 or not isinstance(history, list) or rev != len(history):
        raise ValueError("项目版本与交付历史不一致。")
    for number, record in enumerate(history, 1):
        path = record["path"]
        if (record["revision"] != number or path != _delivery(number, path[-32:])
                or not re.fullmatch("[0-9a-f]{64}", record["sha256"])):
            raise ValueError("项目历史包含无效的版本、交付路径或摘要。")
    if state["active"] != (history[-1]["path"] if rev else None):
        raise ValueError("当前交付与项目历史不一致。")


class Store:
    """Hold lock() across read/modify/write. Read-only views never take the writer lock."""

    def __init__(self, base):
        self.base = Path(os.path.abspath(base))
        self.base.mkdir(parents=True, exist_ok=True)
        _check(self.base, directory=True)
        self.meta = _directory(self.base / ".m1")
        self.path = self.meta / "state.json"
        self._intent = self.meta / "publishing.json"
        self._local = local()

    @contextmanager
    def lock(self, timeout=3.0):
        """OS releases the byte-range lock when a process exits, even after a crash."""
        if getattr(self._local, "locked", False):
            raise ValueError("同一写入任务已持有项目锁。")
        _check(self.meta, directory=True)
        lockfile = self.meta / "writer.lock"
        with suppress(FileNotFoundError):
            _check(lockfile)
        with lockfile.open("a+b") as writer:
            writer.seek(0)
            deadline = monotonic() + timeout
            while True:
                try:
                    if os.name == "nt":
                        import msvcrt
                        msvcrt.locking(writer.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(writer.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError as exc:
                    if monotonic() >= deadline:
                        raise ValueError("项目正在处理另一项修改，请稍后重试。") from exc
                    sleep(0.05)
            self._local.locked = True
            try:
                self._recover()
                yield self
            finally:
                self._local.locked = False
                # Closing this descriptor releases the OS lock.

    def _guard(self):
        return nullcontext() if getattr(self._local, "locked", False) else self.lock()

    def read(self):
        _check(self.meta, directory=True)
        try:
            _check(self.path)
        except FileNotFoundError:
            return {"revision": 0, "active": None, "history": [], "events": [],
                    "work": None, "facts": [], "receipts": {}}
        state = json.loads(self.path.read_bytes())
        _validate(state)
        return state

    def _current(self, state):
        current = self.read()
        if (any(state[key] != current[key] for key in ("revision", "active", "history"))
                or state.get("_generation", 0) != current.get("_generation", 0)):
            raise ValueError("基于旧版本或过期的项目状态，拒绝覆盖。请重新读取当前进度。")

    def save(self, state):
        with self._guard():
            self._current(state)
            generation = state.get("_generation", 0) + 1
            _write(self.path, _encode({**state, "_generation": generation}))
            state["_generation"] = generation

    def at(self, state, revision):
        _validate(state)
        if type(revision) is not int or not 1 <= revision <= state["revision"]:
            raise ValueError(f"交付版本不存在：{revision}")
        path = self.base / state["history"][revision - 1]["path"]
        _check(path.parent, directory=True)
        _check(path, directory=True)
        return path

    def folder(self, state):
        return self.at(state, state["revision"]) if state["revision"] else None

    def verify(self, state, revision=None):
        """Check the manifest and recompute every digest, including file additions."""
        if revision is None:
            revision = state["revision"]
            if revision == 0:
                return {"ok": True, "changed": []}
        try:
            root = self.at(state, revision)
            manifest = root / "manifest.json"
            _check(manifest)
            data = manifest.read_bytes()
            if sha256(data).hexdigest() != state["history"][revision - 1]["sha256"]:
                raise ValueError("manifest.json")
            expected = json.loads(data)["hashes"]
            actual = _hashes(root)
            changed = sorted(k for k in expected.keys() | actual.keys() if expected.get(k) != actual.get(k))
        except FileNotFoundError as error:
            changed = [Path(error.filename).name if error.filename else "manifest.json"]
        except (OSError, ValueError, TypeError, KeyError) as error:
            changed = [str(error)]
        return {"ok": not changed, "changed": changed}

    def stage(self):
        _check(self.meta, directory=True)
        folder = _directory(self.meta / "staging") / uuid4().hex
        folder.mkdir()
        return folder

    def _candidate(self, stage):
        stage = Path(stage)
        if stage.parent != self.meta / "staging" or not re.fullmatch("[0-9a-f]{32}", stage.name):
            raise ValueError("候选路径不属于本项目暂存区。")
        for directory in (self.meta, stage.parent, stage):
            _check(directory, directory=True)
        return stage

    def archive(self, stage):
        with self._guard():
            source = self._candidate(stage)
            target = _directory(self.meta / "rejected") / source.name
            for delay in (.1,.25,.5,1,2,None):
                try:
                    return source.rename(target)
                except OSError as exc:
                    if getattr(exc,"winerror",None)!=32:
                        raise
                    if delay is None:
                        # A worker can still be relinquishing its cwd on
                        # Windows. Retain the failure in place, never publish it.
                        return self._candidate(source)
                    sleep(delay)

    def _recover(self):
        """A crash after rename cannot make an uncommitted release visible."""
        try:
            _check(self._intent)
        except FileNotFoundError:
            return
        intent = json.loads(self._intent.read_bytes())
        token = intent["token"]
        relative = _delivery(intent["revision"], token)
        target = self.base / relative
        committed = any(row["path"] == relative for row in self.read()["history"])
        if not committed:
            _check(target.parent, directory=True)
            if target.exists():
                _check(target, directory=True)
                target.rename(_directory(self.meta / "rejected") / token)
        self._intent.unlink()

    def publish(self, state, stage, expected_revision):
        """Snapshot a complete candidate, then switch the sole publication pointer."""
        with self._guard():
            self._current(state)
            if type(expected_revision) is not int or expected_revision != state["revision"]:
                raise ValueError("候选基于旧版本，当前交付未改变。")
            source = self._candidate(stage)
            manifest = source / "manifest.json"
            if manifest.exists() or manifest.is_symlink():
                raise ValueError("候选中不得预置 manifest.json。")
            hashes = _hashes(source)
            if not hashes:
                raise ValueError("空候选不能发布。")
            revision = state["revision"] + 1
            relative = _delivery(revision, source.name)
            _directory(self.base / "deliveries")
            target = self.base / relative
            if target.exists():
                raise ValueError("交付目录已存在，拒绝覆盖。")
            payload = _encode({"revision": revision, "parent": expected_revision, "hashes": hashes})
            record = {"revision": revision, "path": relative, "sha256": sha256(payload).hexdigest(),
                      "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
            updated = {**state, "revision": revision, "active": relative,
                       "_generation": state.get("_generation", 0) + 1,
                       "history": [*state["history"], record]}
            data = _encode(updated)
            _write(manifest, payload)
            try:
                _write(self._intent, _encode({"revision": revision, "token": source.name}))
                source.rename(target)
                # Read back via the real delivery path before changing the active pointer.
                check = self.verify(updated)
                if not check["ok"]:
                    raise ValueError("发布时文件发生变化：" + "、".join(check["changed"]))
                _write(self.path, data)
            except Exception:
                # Keep the caller's candidate available for inspection or archival.
                if not source.exists() and target.exists():
                    target.rename(source)
                with suppress(FileNotFoundError):
                    manifest.unlink()
                self._intent.unlink(missing_ok=True)
                raise
            state.update(updated)
            with suppress(OSError):
                self._intent.unlink()
            return target
