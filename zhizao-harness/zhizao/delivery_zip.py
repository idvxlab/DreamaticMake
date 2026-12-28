"""On-demand, verifiable export of one published delivery."""
from hashlib import file_digest, sha256
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile

from . import project
from .reuse import file_hash


def verify_zip(path, hashes):
    try:
        with ZipFile(path) as archive:
            if sorted(archive.namelist()) != sorted(hashes):
                raise ValueError("ZIP 内文件清单与本版不一致。")
            for name, expected in hashes.items():
                with archive.open(name) as stream:
                    if file_digest(stream, "sha256").hexdigest() != expected:
                        raise ValueError("ZIP 内文件摘要不匹配：" + name)
    except BadZipFile as error:
        raise ValueError("ZIP 已损坏。") from error


def pack(base, revision=None):
    base = Path(base).resolve()
    with project.locked(base):
        record = project.state(base)
        project.expect_revision(record, revision)
        return pack_current(base, record)


def pack_current(base, record):
    """Validate and export while the caller holds the project writer lock."""
    if not record["delivery"]:
        raise ValueError("还没有可打包的交付版本。")
    active = project.current(base, record)
    folder = project.manifest_path(base, record).parent
    hashes = dict(active["hashes"])
    if "index.html" not in hashes:
        raise ValueError("本版缺少离线入口 index.html。")
    paths = {}
    private = {"cookies", "cookies.sqlite", "login data", "history", "local storage", "cache", "__pycache__"}
    for name in hashes:
        parts = name.split("/")
        src = folder / name
        if (":" in name or "\\" in name or any(not s or s.startswith(".") or s.lower() in private for s in parts)
                or src.resolve() != src):
            raise ValueError("交付清单含非公开路径：" + name)
        paths[name] = src
    checked = project.verify(base)
    if checked["status"] != "verified":
        raise ValueError("当前交付校验失败：" + "、".join(checked["changed_files"]))

    preview = base / ".zhizao" / "inspection" / f"r{record['revision']}-assembly.gif"
    if preview.is_file():
        if preview.resolve() != preview or "assembly-preview.gif" in hashes:
            raise ValueError("本版 GIF 来源或导出文件名不明确。")
        with preview.open("rb") as stream:
            head = stream.read(6)
            stream.seek(-1, 2)
            if head not in (b"GIF89a", b"GIF87a") or stream.read(1) != b";":
                raise ValueError("本版 GIF 文件不完整。")
        paths["assembly-preview.gif"] = preview
        hashes["assembly-preview.gif"] = file_hash(preview)
    public = {key: active[key] for key in ("kind", "revision", "harness_version", "artifacts", "steps")}
    public.update(published_manifest_sha256=file_hash(folder / "manifest.json"), hashes=hashes.copy())
    if "assembly-preview.gif" in paths:
        public["preview"] = "assembly-preview.gif"
    contents = json.dumps(public, ensure_ascii=False, sort_keys=True, indent=2).encode("utf-8")
    fingerprint = sha256(contents).hexdigest()
    hashes["manifest.json"] = fingerprint
    dest = base / "exports"
    if dest.resolve() != dest:
        raise ValueError("导出目录须位于本工程。")
    dest.mkdir(exist_ok=True)
    path = dest / f"{base.name}-r{record['revision']:03}-{fingerprint[:12]}.zip"
    if path.resolve() != path:
        raise ValueError("已有导出路径与本版不一致。")
    reused = path.exists()
    if reused:
        verify_zip(path, hashes)
    else:
        with NamedTemporaryFile(dir=dest, suffix=".tmp", delete=False) as temp:
            stage = Path(temp.name)
        try:
            with ZipFile(stage, "w", ZIP_DEFLATED, compresslevel=4) as archive:
                for name, src in sorted(paths.items()):
                    archive.write(src, name)
                archive.writestr("manifest.json", contents)
            verify_zip(stage, hashes)
            stage.replace(path)
        finally:
            stage.unlink(missing_ok=True)
    return {"status": "packed", "revision": record["revision"], "path": str(path), "entry_file": "index.html",
            "preview": public.get("preview"), "file_count": len(hashes), "bytes": path.stat().st_size,
            "sha256": file_hash(path), "reused": reused}
