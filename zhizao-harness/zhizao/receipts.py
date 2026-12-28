"""Per-project request receipts. Call execute() and recover() under the existing writer lock."""
from contextvars import ContextVar
from hashlib import sha256
import json
from pathlib import Path
import os


_active = ContextVar("zhizao_request_transaction", default=None)


class RequestConflict(ValueError):
    status = "request_conflict"


class RequestInterrupted(RuntimeError):
    status = "request_interrupted"


def digest(value):
    raw = json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()
    return sha256(raw).hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def capture_state(path, data):
    tx = _active.get()
    if tx and path == tx["work"]/"state.json":
        tx["state"] = data
        tx["dirty"] = True
        return True
    return False


def local_state(project):
    tx = _active.get()
    return tx["state"] if tx and project/".zhizao" == tx["work"] else None


def capture_event(project, event):
    tx = _active.get()
    if tx and project/".zhizao" == tx["work"]:
        tx["events"].append(event)
        return True
    return False


def publishing_delivery(project, relative_target, write):
    tx = _active.get()
    if tx and project/".zhizao" == tx["work"]:
        tx["intent"]["candidate"] = relative_target.as_posix()
        write(tx["work"]/"request-journal.json",tx["intent"])


def _restore_events(path, key, events):
    if not events:
        return
    # Re-recovery may follow a crash after the append and before the receipt
    # was finalized. A keyed execution normally records one terminal event.
    with path.open("a+b") as stream:
        stream.seek(0)
        marker = key.encode("ascii")
        present = set()
        for line in stream:
            if marker in line:
                try:
                    present.add(json.loads(line).get("receipt_event"))
                except ValueError:
                    pass
        if stream.tell():
            stream.seek(-1,os.SEEK_END)
            if stream.read(1) != b"\n":
                stream.write(b"\n")
        for i,event in enumerate(events):
            ident = f"{key}:{i}"
            if ident not in present:
                packet = {**event,"receipt_event":ident}
                stream.write((json.dumps(packet,ensure_ascii=False)+"\n").encode())
        stream.flush()
        os.fsync(stream.fileno())


def _archive_unpublished(work, intent):
    if not intent.get("candidate"):
        return
    base = (work.parent/"deliveries").resolve()
    source = (work.parent/intent["candidate"]).resolve()
    stash = (work/"interrupted"/intent["key"]).resolve()
    next_prefix = f"r{intent['initial_revision']+1:03d}-"
    if (source.parent != base or not source.name.startswith(next_prefix) or not base.is_relative_to(work.parent.resolve())
            or stash.parent != (work/"interrupted").resolve() or not stash.is_relative_to(work.resolve())):
        raise RuntimeError("中断记录中的交付路径不属于本项目。")
    if source.is_dir():
        target = (stash/source.name).resolve()
        if target.parent != stash:
            raise RuntimeError("暂存目录不属于本请求。")
        stash.mkdir(parents=True,exist_ok=True)
        source.rename(target)


def recover(work, write):
    journal = work/"request-journal.json"
    if not journal.is_file():
        return
    intent = read(journal)
    key = intent["key"]
    if len(key)!=64 or any(c not in "0123456789abcdef" for c in key):
        raise RuntimeError("请求日志中的回执标识无效。")
    state_path = work/"state.json"
    current = digest(read(state_path) if state_path.exists() else None)
    receipt = {k:intent[k] for k in ("fingerprint","initial_revision")}
    if intent["phase"] == "running":
        if current != intent["before"]:
            raise RuntimeError("请求中断后的项目状态与起始摘要不一致。")
        _archive_unpublished(work,intent)
        receipt["phase"] = "interrupted"
    elif intent["phase"] == "prepared":
        candidate = intent.get("candidate")
        if candidate and intent.get("outcome",{}).get("error") and intent.get("state",{}).get("delivery") != candidate:
            _archive_unpublished(work,intent)
        if current != intent["after"]:
            if current != intent["before"] or "state" not in intent:
                raise RuntimeError("请求提交日志与项目状态不一致。")
            write(state_path,intent["state"])
        _restore_events(work/"events.jsonl",key,intent["events"])
        receipt.update(phase="complete",outcome=intent["outcome"])
    else:
        raise RuntimeError("请求提交日志阶段无效。")
    write(work/"requests"/(key+".json"),receipt)
    journal.unlink()


def execute(work, request_id, payload, record, write, operation):
    if not isinstance(request_id,str) or not request_id.strip() or len(request_id)>160 or any(ord(c)<32 for c in request_id):
        raise ValueError("请求 ID 需为 1–160 个字符的非空文本。")
    key = sha256(request_id.encode()).hexdigest()
    fingerprint = digest(payload)
    receipt_path = work/"requests"/(key+".json")
    if receipt_path.exists():
        receipt = read(receipt_path)
        if receipt["fingerprint"] != fingerprint:
            raise RequestConflict("请求 ID 已用于不同的输入。请为新操作使用新的请求 ID。")
        if receipt["phase"] == "interrupted":
            raise RequestInterrupted("上次执行在结果提交前中断，项目状态未发布。请核对当前版本后用新请求 ID 发起操作。")
        outcome = receipt["outcome"]
        if "error" in outcome:
            cls = ValueError if outcome.get("validation") else RuntimeError
            raise cls(outcome["error"])
        return outcome["result"]

    journal = work/"request-journal.json"
    state_path = work/"state.json"
    before = digest(read(state_path) if state_path.exists() else None)
    intent = {"phase":"running","key":key,"fingerprint":fingerprint,"before":before,"initial_revision":record["revision"]}
    write(journal,intent)
    tx = {"work":work,"intent":intent,"state":record,"dirty":False,"events":[]}
    token = _active.set(tx)
    failure = None
    try:
        result = operation()
        outcome = {"result":result}
    except (ValueError,OSError,RuntimeError,KeyError,TypeError,TimeoutError) as exc:
        failure = exc
        outcome = {"error":str(exc),"validation":isinstance(exc,ValueError)}
    finally:
        _active.reset(token)
    prepared = {**intent,"phase":"prepared","outcome":outcome,"events":tx["events"],"after":before}
    if tx["dirty"]:
        prepared.update(state=tx["state"],after=digest(tx["state"]))
    write(journal,prepared)
    recover(work,write)
    if failure is not None:
        raise failure
    return result
