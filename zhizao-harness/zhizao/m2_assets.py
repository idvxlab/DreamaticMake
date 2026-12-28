"""Immutable STEP/CadQuery assets. The caller selects a private or shared library.

Only explicit host actions import files. A design can refer to a content digest,
never a host path. Each candidate gets an independent, verified source snapshot.
"""
from __future__ import annotations

from hashlib import sha256
from importlib.metadata import version
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import warnings

from . import m1_geometry as geometry
from .m1_store import _check, _directory


_ID = re.compile("[0-9a-f]{64}")
_MAX_STEP = 32 * 1024 * 1024
_MAX_RECORD = 12 * 1024 * 1024
_REQUIRED = ("name", "version", "source", "evidence", "applicability", "simplifications")
_DEFAULTS = {"datum": "保持源模型原点及坐标轴", "license": "使用条件未核实，限本地核对",
             "accuracy": "源模型精度未核实，关键接口需复核"}


def _metadata(metadata):
    if set(metadata) - set(_REQUIRED) - set(_DEFAULTS):
        raise ValueError("资产元数据包含未知字段")
    result = _DEFAULTS | metadata
    for k in (*_REQUIRED, *_DEFAULTS):
        s = result.get(k)
        if not isinstance(s, str) or not s.strip() or len(s) > (160 if k in ("name", "version") else 2000):
            raise ValueError(f"资产字段 {k} 为空或过长")
        result[k] = s.strip()
    return result


def _encode(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def _digest(data):
    return sha256(data).hexdigest()


def _identifier(asset_id):
    if not isinstance(asset_id, str) or not _ID.fullmatch(asset_id):
        raise ValueError("资产 ID 必须是 64 位小写 SHA-256 摘要")
    return asset_id


def _bytes(path, limit):
    _check(path)
    with path.open("rb") as src:
        data = src.read(limit + 1)
    if not data or len(data) > limit:
        raise ValueError(f"资产文件 {path.name} 为空或超过 {limit} 字节")
    return data


def _step_bytes(path):
    data = _bytes(path, _MAX_STEP)
    if (not data.lstrip().startswith(b"ISO-10303-21;") or not data.rstrip().endswith(b"END-ISO-10303-21;")
            or b"\0" in data or re.search(rb"\b(?:REFERENCE\s*;|EXTERNAL_SOURCE\s*\()", data, re.I)):
        raise ValueError("需要完整、独立的 ISO 10303-21 STEP 文件，不支持外部引用")
    return data


def _asset_dir(root,asset_id,compact=False):
    # Embedded assets sit below a long versioned path. The directory is an
    # index only. _record still checks the full ID, metadata and file digests.
    ident=_identifier(asset_id)
    return Path(root)/(ident[:24] if compact else ident)


def _record(root, asset_id, *, compact=False):
    folder = _asset_dir(root,asset_id,compact)
    try:
        _check(Path(root), directory=True)
        _check(folder, directory=True)
        raw = _bytes(folder / "asset.json", _MAX_RECORD)
        record = json.loads(raw)
        if not isinstance(record, dict):
            raise ValueError("资产描述格式错误")
        body = {k: v for k, v in record.items() if k not in ("id", "code")}
        if (record.get("id") != asset_id or record.get("code") != "asset:" + asset_id
                or _digest(_encode(body)) != asset_id or record.get("schema") != 1
                or record.get("kind") not in ("step", "cadquery")):
            raise ValueError("资产描述摘要或版本不匹配")
        _metadata({k: record.get(k) for k in (*_REQUIRED, *_DEFAULTS)})
        return record, raw
    except OSError as exc:
        raise ValueError(f"资产 {asset_id} 不存在或描述不可读：{Path(exc.filename or '').name}") from None


def _packet(root, asset_id, *, compact=False):
    """Check every content dependency, even when the library is unavailable."""
    record, raw = _record(root, asset_id,compact=compact)
    folder = _asset_dir(root,asset_id,compact)
    try:
        step = _step_bytes(folder / "model.step")
        files = {"asset.json": raw, "model.step": step}
        if _digest(step) != record.get("step_sha256"):
            raise ValueError("资产 STEP 摘要不匹配")
        if record["kind"] == "cadquery":
            code = _bytes(folder / "source.cq", 4 * geometry._MAX_SOURCE)
            geometry.validate_program(code.decode("utf-8"))
            if _digest(code) != record.get("source_sha256"):
                raise ValueError("资产程序摘要不匹配")
            files["source.cq"] = code
        return record, files
    except OSError as exc:
        raise ValueError(f"资产 {asset_id} 不存在或文件不可读：{Path(exc.filename or '').name}") from None


def get_asset(root, asset_id):
    """Return full local-coordinate measurements, unit mm, after digest checks."""
    return _packet(root, asset_id)[0]


def _put(root, record, files, *, compact=False):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    _check(root, directory=True)
    target = _asset_dir(root,record["id"],compact)
    # A complete directory becomes visible in one rename. A racing writer
    # must have published the same bytes or verification below will fail.
    if not target.exists():
        with TemporaryDirectory(prefix=".asset-", dir=root) as tmp:
            candidate = _directory(Path(tmp) / "payload")
            for name, data in files.items():
                (candidate / name).write_bytes(data)
            try:
                candidate.rename(target)
            except OSError:
                if not target.exists():
                    raise
    return _packet(root,record["id"],compact=compact)[0]


def _register(root, metadata, *, step=None, code=None):
    meta = _metadata(metadata)
    recipe = dict(meta, schema=1, kind="cadquery" if code is not None else "step",
                  unit="mm", source_sha256=_digest(code.encode("utf-8") if code is not None else step),
                  generator={"cadquery": version("cadquery"), "ocp": version("cadquery-ocp"),
                             "runner_sha256": _digest(Path(geometry.__file__).read_bytes())})
    # OCCT embeds a timestamp in generated STEP headers. A repeated request
    # for identical sources, metadata and runner must resolve to the same
    # already verified version rather than create a new, time-dependent ID.
    for record in _records(root):
        if all(record.get(k) == v for k, v in recipe.items()):
            return get_asset(root, record["id"])
    with TemporaryDirectory(prefix="zhizao-asset-") as tmp:
        work = Path(tmp)
        if step is not None:
            (work / "model.step").write_bytes(step)
        # Exactly the same limits, operator allowlist and isolated CAD worker
        # used for candidates. Never pass original paths or metadata to OCCT.
        measured = geometry._run_worker(work, {"action": "asset", "code": code})
        content = _step_bytes(work / "model.step")
        files = {"model.step": content}
        if code is not None:
            files["source.cq"] = code.encode("utf-8")
        record = dict(recipe, measurement=measured, step_sha256=_digest(content))
        record["id"] = _digest(_encode(record))
        record["code"] = "asset:" + record["id"]
        files["asset.json"] = _encode(record)
        if len(files["asset.json"]) > _MAX_RECORD:
            raise ValueError("资产测量记录过大，请拆分装配")
        return _put(root, record, files)


def import_step(root, path, *, reference_libraries=(), **metadata):
    """Register a user-selected local STEP/STP without following indirections."""
    path = Path(os.path.abspath(path))
    if (path.suffix.lower() not in (".stp", ".step") or str(path).startswith(("\\\\", "//"))
            or ":" in path.name):
        raise ValueError("仅允许导入本地 .step 或 .stp 文件")
    for folder in reversed(path.parents):
        _check(folder, directory=True)
    step=_step_bytes(path)
    # A new local name is not independent evidence of a different variant.
    # Propagate only the restriction, never private labels or paths.
    if reference_libraries:
        digest=_digest(step)
        if any(r.get("step_sha256")==digest and reference_only(r)
               for directory in reference_libraries for r in _records(directory)):
            metadata.update(evidence=json.dumps(dict(kind="与已知共用模型内容相同",
                scope="family_candidate",variant_confirmed=False),ensure_ascii=False),
                applicability="同系列共用模型，仅供静态试排",
                simplifications="不能凭同一文件的名称认定具体款式。")
    return _register(root, metadata, step=step)


def create_asset(root, code, **metadata):
    """Build and retain the restricted program and its actual measured STEP."""
    geometry.validate_program(code)
    return _register(root, metadata, code=code)


def _proof(record):
    try:
        proof=json.loads(record.get("evidence",""))
    except (TypeError,ValueError):
        return {}
    return proof if isinstance(proof,dict) else {}


def reference_only(record):
    """A link scoped to a product family cannot certify a specific selectable part."""
    if record.get("kind")!="step":
        return False
    from . import m2_sources
    proof=_proof(record)
    return (m2_sources.shared_model(record.get("source")) or proof.get("scope")=="family_candidate"
            or proof.get("variant_confirmed") is False)


def scope_flags(record):
    return dict(reference_only=reference_only(record),
                geometry_assumed=record.get("kind")=="cadquery" and _proof(record).get("geometry_assumed") is True)


def summary(record):
    """Small discovery result. Whole feature groups remain in get_asset()."""
    measured = record["measurement"]
    return {k: v for k, v in record.items() if k != "measurement"} | {
        "measurement": {k: measured[k] for k in ("min", "max", "size", "volume", "solids")},
        **scope_flags(record),
        "cylinder_count": len(measured["cylinders"]), "plane_count": len(measured["planes"])}


def _records(root):
    root = Path(root)
    if not root.exists():
        return
    _check(root, directory=True)
    candidates = [p for p in root.iterdir() if _ID.fullmatch(p.name)]
    for child in sorted(candidates, key=lambda p: p.lstat().st_mtime_ns, reverse=True):
        try:
            yield _record(root, child.name)[0]
        except ValueError:
            warnings.warn(f"跳过无效资产描述 {child.name}", RuntimeWarning)


def search_assets(root, query="", limit=20):
    if not isinstance(query, str) or len(query) > 1000 or type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("检索参数无效，limit 范围 1–100")
    terms = query.casefold().split()
    results = []
    for record in _records(root):
        text = " ".join(record[k] for k in ("id", "kind", *_REQUIRED)).casefold()
        if all(term in text for term in terms):
            try:
                results.append(summary(get_asset(root, record["id"])))
            except (ValueError, KeyError, TypeError):
                warnings.warn(f"跳过损坏的资产 {record['id']}", RuntimeWarning)
                continue
            if len(results) >= limit:
                break
    return results


def stage_assets(root, design, stage, previous=None):
    """Freeze only referenced assets. Prefer the exact prior/manual snapshot.

    A damaged snapshot must fail validation, even if a good copy is in the
    mutable library. Replaying a self-contained delivery needs no library.
    """
    output = []
    seen = set()
    for part in design["parts"]:
        code = part.get("code")
        if not isinstance(code, str) or not code.startswith("asset:"):
            continue
        asset_id = _identifier(code[6:])
        if asset_id in seen:
            continue
        seen.add(asset_id)
        src = root(asset_id) if callable(root) else root
        if previous is not None:
            prior = Path(previous) / "assets"
            if prior.exists() or prior.is_symlink():
                _check(prior, directory=True)
                if (prior / asset_id).exists() or (prior / asset_id).is_symlink():
                    src = prior
        if src is None:
            raise ValueError(f"缺少资产快照 {asset_id}")
        record, files = _packet(src, asset_id)
        output.append(_put(Path(stage) / "assets", record, files))
    return output
