"""Short-lived JD queue hints. No product, stock or search evidence."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json

from .m1_rules import digest
from .m1_store import _check, _directory, _encode, _write


_FOLDER = "visual-empty"
_TTL = timedelta(hours=24)
_ERRORS = (ValueError, TypeError, KeyError, IndexError, OSError, OverflowError, AttributeError, RecursionError)


def _binding(store, target, previous):
    # The target already fixes the order, assembly, interfaces, row and query.
    # Also isolate copied project trees and the exact previous candidate.
    return digest([str(store.base.resolve()), target,
                   sha256(previous).hexdigest() if previous is not None else None])


def remember(store, task, index, previous):
    """Only Batch.note_empty calls this after the loopback confirmation."""
    from . import m2_visual_receipt as receipt
    from .m2_visual_agent import _StaleScope
    try:
        target = task._visual_target
        if (task._visual_store is not store or target["site"] != "JD" or target["line"] != index+1
                or target["project"] != store.base.name or task._source.get("simulated") is not False
                or task._source.get("environment") != "JD"):
            return
        with store.lock(timeout=.25):
            task.check()
            if previous != receipt._receipt(store, index):
                return
            marker = dict(line=index+1, binding=_binding(store, target, previous),
                          observed_at=receipt._now().astimezone(timezone.utc).isoformat())
            marker["digest"] = digest(marker)
            folder = _directory(store.meta/_FOLDER)
            path = folder/f"{index+1}.json"
            try:
                _check(path)
            except FileNotFoundError:
                pass
            _write(path, _encode(marker))
    except _ERRORS + (_StaleScope,):
        # A hint cannot change an authorized batch, or disable a later retry.
        return


def available(store):
    try:
        _check(store.meta/_FOLDER, directory=True)
        return True
    except _ERRORS:
        return False


def project(store, target, previous, row, expiries):
    """Project just the two times; never restore a prior query or verdict."""
    from . import m2_visual_receipt as receipt
    try:
        folder = store.meta/_FOLDER
        _check(folder, directory=True)
        path = folder/f"{target['line']}.json"
        _check(path)
        with path.open("rb") as stream:
            raw = stream.read(1025)
        if len(raw) > 1024:
            return
        data = json.loads(raw)
        if (not isinstance(data, dict) or set(data) != {"line", "binding", "observed_at", "digest"}
                or type(data["line"]) is not int or data["line"] != target["line"]
                or data["binding"] != _binding(store, target, previous)
                or data["digest"] != digest({k: v for k, v in data.items() if k != "digest"})):
            return
        observed = datetime.fromisoformat(data["observed_at"])
        if observed.tzinfo is None or observed.utcoffset() != timedelta(0):
            return
        expires = observed + _TTL
        if observed <= receipt._now() < expires:
            row["visual_empty"] = dict(observed_at=observed.isoformat(), expires_at=expires.isoformat())
            expiries.append(expires)
    except _ERRORS:
        return
