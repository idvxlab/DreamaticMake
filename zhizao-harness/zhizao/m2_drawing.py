"""Revisioned nominal dimensions from a reviewed drawing, never a purchase or physical test."""
from __future__ import annotations

from hashlib import sha256
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from .m1_rules import digest
from .m1_store import _check, _directory, _write
from .m2_resources import HASH, ID


def _number(v):
    return type(v) in (int, float) and isfinite(v) and 0 < v < 10000


def _text(v, limit=400):
    return isinstance(v, str) and v.strip() and len(v) <= limit and v.isprintable()


def _read(file):
    _check(file)
    if not 64 <= file.stat().st_size <= 32 * 1024 * 1024:
        raise ValueError("单份图纸须在 64 字节至 32 MiB 之间。")
    return file.read_bytes()


def step_dimensions(blob, axes):
    """Measure vendor geometry in isolation and map its axes without guessing a mounting pose."""
    from . import m1_geometry, m2_assets
    if not isinstance(axes,str) or sorted(axes)!=list("xyz"):
        raise ValueError("请声明厂家 STEP 到零件局部 XYZ 的轴向顺序，如 xzy，不能自动按长短排序。")
    with TemporaryDirectory(prefix="drawing-step-") as temp:
        root = Path(temp)
        file = root/"model.step"
        file.write_bytes(blob)
        m2_assets._step_bytes(file)
        result = m1_geometry._run_worker(root,dict(action="asset",code=None))
        return [round(result["size"]["xyz".index(axis)],6) for axis in axes]


def prepare(store, spec):
    """Explicit local intake. Hashing does not authenticate a publisher or a transcription."""
    fields = {"path","url","name","locator","scope","local_mm","fits","notes"}
    if (not isinstance(spec, dict) or set(spec)-{"catalog","step_axes"} != fields or
            not all(_text(spec[k], 1050) for k in ("path","url","name","locator","scope","notes"))):
        raise ValueError("图纸需标明具体款式、资料文件、公开出处、图号、对应范围及简化说明。")
    url = urlsplit(spec["url"])
    if url.scheme != "https" or not url.hostname or url.username is not None or url.query or "\\" in spec["url"]:
        raise ValueError("请使用不含账户和查询参数的公开 HTTPS 资料链接。")
    dims, fits = spec["local_mm"], spec["fits"]
    file = Path(spec["path"])
    blob = _read(file)
    if blob.startswith(b"ISO-10303-21"):
        measured = step_dimensions(blob, spec.get("step_axes"))
        if dims is None:
            dims = measured
            spec = {**spec,"local_mm":dims}
    elif "step_axes" in spec:
        raise ValueError("只对厂家 STEP 使用三维模型轴向。")
    if not isinstance(dims, list) or len(dims) != 3 or not all(_number(v) for v in dims):
        raise ValueError("按模型局部 XYZ 提供三项完整的图纸外包尺寸，单位 mm。")
    if "step_axes" in spec and any(abs(a-b)>.001 for a,b in zip(dims,measured)):
        raise ValueError(f"指定外形与厂家 STEP 读回 {measured} mm 不符，核对版本和轴向。")
    if not isinstance(fits, list) or len(fits) > 16:
        raise ValueError("安装接口须为列表。")
    seen = set()
    for fit in fits:
        if (not isinstance(fit, dict) or set(fit) != {"peer","axis","shaft_mm","hole_mm"} or
                not isinstance(fit["peer"],str) or not ID.fullmatch(fit["peer"]) or
                fit["axis"] not in ("x","y","z") or
                not all(_number(fit[k]) for k in ("shaft_mm","hole_mm")) or
                fit["hole_mm"] < fit["shaft_mm"] or (fit["peer"],fit["axis"]) in seen):
            raise ValueError("每组轴孔需唯一的对件、世界轴、图示外径和设计孔径。")
        seen.add((fit["peer"],fit["axis"]))
    if not blob.startswith((b"%PDF-", b"ISO-10303-21", b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff")):
        raise ValueError("需提供 PDF、STEP、PNG 或 JPEG 原始资料。")
    key = sha256(blob).hexdigest()
    root = _directory(store.meta/"drawings")
    dest = root/key
    if not dest.exists():
        _write(dest, blob)
    if sha256(_read(dest)).hexdigest() != key:
        raise ValueError("已有图纸摘要不匹配，须重新核实资料。")
    # Retain the immutable source privately. Do not redistribute third-party files.
    value = {k:v for k,v in spec.items() if k not in ("path","catalog")}
    if "catalog" in spec:
        catalog = spec["catalog"]
        if not isinstance(catalog,dict) or set(catalog)!={"path","url"} or not all(
                _text(catalog[k],1050) for k in ("path","url")):
            raise ValueError("配套规格页须给出本地文件和公开链接。")
        page = urlsplit(catalog["url"])
        if page.scheme!="https" or not page.hostname or page.username is not None or page.query or "\\" in catalog["url"]:
            raise ValueError("请使用不含账户和查询参数的公开 HTTPS 规格链接。")
        raw = _read(Path(catalog["path"]))
        if b"<html" not in raw[:2048].lower():
            raise ValueError("配套规格页只支持公开 HTML 文件。")
        fingerprint = sha256(raw).hexdigest()
        if not (root/fingerprint).exists():
            _write(root/fingerprint, raw)
        value.update(catalog_url=catalog["url"], catalog_sha256=fingerprint)
    value.update(kind="drawing", source=spec["url"], asset_id=None, source_sha256=key,
                 basis="按指定版本图纸录入的名义尺寸，仅核对列明项目，未经实测",
                 facts={f"size_{axis}_mm":v for axis,v in zip("xyz",dims)})
    value["version"] = digest(value)
    return value


def verify(store, link):
    value = {k:v for k,v in link.items() if k not in ("binding","version")}
    key = value.get("source_sha256")
    if (not isinstance(key,str) or not HASH.fullmatch(key) or digest(value) != link.get("version")):
        raise ValueError("图纸接口摘要变化，需重新录入和检查。")
    root = store.meta/"drawings"
    try:
        _check(root, directory=True)
        if sha256(_read(root/key)).hexdigest() != key:
            raise ValueError("引用的图纸内容已变化，需重新绑定并复查。")
        if extra:=value.get("catalog_sha256"):
            if not HASH.fullmatch(extra) or sha256(_read(root/extra)).hexdigest()!=extra:
                raise ValueError("配套规格页内容已变化，须重新核对。")
    except FileNotFoundError as exc:
        raise ValueError("引用的图纸缺失，无法复核该版本。") from exc


def sizing(work):
    result = {}
    for pid, link in work.get("decision_pins",{}).items():
        if not isinstance(link,dict) or link.get("kind") != "drawing" or not link.get("binding"):
            continue
        stamp = {k:link[k] for k in ("binding","version")}
        dims = {k:dict(mm=v, source="图纸 · "+link["name"], **stamp)
                for k,v in zip(("length","width","height"),link["local_mm"])}
        result[pid] = dict(**stamp, selected=link["name"], dimensions=dims,
                           status="drawing", fits=link["fits"], locator=link["locator"])
    return result


def _key(m):
    return tuple(m.get(k) for k in ("kind","a","b","axis","count","value"))


def canonical(design, work):
    """Repeated identical predicates cannot stand for two different physical surfaces."""
    marked = set(sizing(work))
    if not marked or not design.get("mates"):
        return design
    rows = []
    for mate in design["mates"]:
        if (mate["kind"]=="shaft_fit" and marked.intersection((mate["a"],mate["b"]))
                and mate in rows):
            continue
        rows.append(mate)
    return {**design,"mates":rows}


def revised_baseline(original, proposed, work):
    """Only replace an unambiguous former mate with the exact newly pinned pair."""
    targets = sizing(work)
    if not targets:
        return original
    before = original.get("mates",[])
    result = list(before)
    for i,m in enumerate(before):
        if m["kind"]!="shaft_fit" or m["count"]!=1 or m in proposed:
            continue
        option = [n for n in proposed if _key(n)==_key(m)]
        if len(option)!=1 or sum(_key(n)==_key(m) for n in before)!=1:
            continue
        if any(f==dict(peer=m["b"],axis=m["axis"],shaft_mm=option[0]["diameter_a"],
                       hole_mm=option[0]["diameter_b"])
               for f in targets.get(m["a"],{}).get("fits",[])):
            result[i]=option[0]
    return {**original,"mates":result}


def repair_baseline(work, active, proposed):
    """A newly passing replacement and its failed, auto-inherited predecessor are one obligation.

    Called after the normal request/approval check in mates.inherit. Never treat two
    real axial sections, different peers or unchecked new design values as duplicates.
    """
    before = work["repair_scope"]
    targets = sizing(work)
    if (not targets or work.get("built_pins")!=work.get("decision_pins") or
            (work.get("cad_feedback") or {}).get("design")!=digest(before)):
        return canonical(before,work)
    last = next((o for o in reversed(work.get("observations",[])) if o.get("checks")),{})
    checks = {c["id"]:c["status"] for c in last.get("checks",[])}
    old = active.get("design",{}).get("mates",[])
    prior = before.get("mates",[])
    new = proposed.get("mates",[])
    def superseded(index,m):
        if (m["kind"]!="shaft_fit" or m["count"]!=1 or m not in old or m in new or
                sum(_key(n)==_key(m) for n in old)!=1):
            return False
        a,b=m["a"],m["b"]
        if not any(pid in targets and checks.get("drawing/"+pid)=="pass"
                   and active.get("interfaces",{}).get(pid,{}).get("version")!=targets[pid]["version"]
                   for pid in (a,b)):
            return False
        group = [(j,n) for j,n in enumerate(prior) if _key(n)==_key(m) and j!=index]
        if len(group)!=1 or group[0][1] not in new or group[0][1] in old:
            return False
        return (checks.get(f"mate/{index}/shaft_fit/{a}/{b}")=="fail" and
                checks.get(f"mate/{group[0][0]}/shaft_fit/{a}/{b}")=="pass")
    return canonical({**before,"mates":[m for i,m in enumerate(prior) if not superseded(i,m)]},work)


def review(report):
    """Check actual local STEP envelopes and declared shaft/hole mates, even without layout slots."""
    from .m1_mounting import _checked_pair
    parts = report["measurements"]["parts"]
    checks = report["checks"]
    records = {}
    for pid, link in report.get("interfaces",{}).items():
        if link.get("kind") != "drawing":
            continue
        expected, actual = link["local_mm"], parts.get(pid,{}).get("local_size") or []
        same = len(actual)==3 and all(_number(a) and abs(a-b)<=.001 for a,b in zip(actual,expected))
        issues = [] if same else [f"局部 XYZ 应为 {expected} mm，STEP 读回 {actual} mm"]
        details = []
        related = [pid]
        for fit in link["fits"]:
            peer, axis = fit["peer"], fit["axis"]
            related.append(peer)
            matches = [(i,m) for i,m in enumerate(report["design"].get("mates",[]))
                       if m["kind"]=="shaft_fit" and m["a"]==pid and m["b"]==peer and m["axis"]==axis
                       and abs(m["diameter_a"]-fit["shaft_mm"])<=.001
                       and abs(m["diameter_b"]-fit["hole_mm"])<=.001 and m["count"]==1]
            label = f"{pid} 外径 {fit['shaft_mm']:g} → {peer} 设计孔径 {fit['hole_mm']:g} mm，沿 {axis.upper()}"
            passed = (peer in parts and len(matches)==1 and
                      any(c["id"]==f"mate/{matches[0][0]}/shaft_fit/{pid}/{peer}"
                          and c["status"]=="pass" for c in checks)
                      and _checked_pair(matches[0][1],parts))
            details.append({**fit,"status":"pass" if passed else "fail"})
            if not passed:
                issues.append(label+"，未得到唯一匹配的同轴 STEP 读回")
        state = "fail" if issues else "pass"
        detail = "。".join(issues) if issues else f"局部外包 {expected} mm，已复核 {len(details)} 组指定轴孔。"
        checks.append(dict(id="drawing/"+pid, name=f"{pid} · 图纸尺寸核对", status=state,
                           parts=related, detail=detail, value=len(issues), unit="项", tolerance=0))
        records[pid] = dict(name=link["name"], version=link["version"], source_sha256=link["source_sha256"],
                            url=link["url"], locator=link["locator"], scope=link["scope"], notes=link["notes"],
                            local_mm=expected, readback_mm=actual, fits=details, status=state, physical="pending",
                            **{k:link[k] for k in ("catalog_url","catalog_sha256") if k in link})
    if records:
        report["drawing_checks"] = records
    return records


def validate_report(report):
    """Reject replay of a receipt after the selected part, CAD readback or fit has changed."""
    keys = {pid for pid,link in report.get("interfaces",{}).items() if link.get("kind")=="drawing"}
    saved = report.get("drawing_checks",{})
    checks = report.get("checks",[])
    actual = [c for c in checks if c["id"].startswith("drawing/")]
    if not (keys or saved or actual):
        return
    clean = dict(report, checks=[c for c in checks if not c["id"].startswith("drawing/")])
    before = len(clean["checks"])
    expected = review(clean)
    if (not keys or set(saved)!=keys or expected!=saved or
            clean["checks"][before:]!=actual or any(r["status"]!="pass" for r in expected.values())):
        raise ValueError("资料、零件、轴孔或尺寸读回已变化，需要重新检查。")
