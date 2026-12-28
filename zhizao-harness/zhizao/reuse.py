"""Integrity-checked reuse and conservative transfer of user-reported progress."""
from hashlib import sha256
from copy import deepcopy
from importlib.metadata import version
import json
from pathlib import Path
import shutil


def digest(data):
    return sha256(json.dumps(data, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()).hexdigest()


def file_hash(path):
    with path.open("rb") as stream:
        h = sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
        return h.hexdigest()


def tool_signature(kind):
    base = Path(__file__).parent
    if kind == "reference_printer":
        paths = set(base.glob("reference*.*")) | {base / "cad-viewer.html"}
    else:
        paths = {base / name for name in ("cad.py", "cad_viewer.py", "cad-viewer.html", "design.py")}
    if kind == "linear_axis":
        paths.add(base / "cad_axis.py")
    if kind == "stepper_slide":
        paths.update(base / f for f in ("stepper_slide.py", "slide-cn.json", "slide-control.ino"))
    if kind == "recipe":
        paths.add(base / "recipe.py")
        paths.add(base / "electrical.py")
        paths.add(base / "mounting.py")
        paths.update(base.glob("loft*.py"))
        paths.update(base.glob("motion*.py"))
    if kind == "handheld_fan":
        paths.add(base / "handheld.py")
    return digest([version("cadquery"), [(p.name, file_hash(p)) for p in sorted(paths) if p.is_file()]])


def reusable_geometry(project, active, kind, params, signature, checked=None):
    if not (active.get("geometry_signature") == signature and active.get("kind") == kind
            and active.get("params") == params and active.get("cad_files")):
        return False
    for rel in active["cad_files"]:
        f = (project / rel).resolve()
        if not f.is_relative_to(project.resolve()) or Path(rel).is_absolute():
            raise ValueError("几何清单的文件路径超出了交付目录。")
        if not f.is_file():
            return False
        actual = file_hash(f)
        if checked is not None:
            checked[rel] = actual
        if actual != active["hashes"].get(rel):
            return False
    return True


def copy_cad_files(previous, new, paths):
    for rel in paths:
        path = new / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(previous / rel, path)


def copy_geometry(previous, new, active):
    copy_cad_files(previous, new, active["cad_files"])
    keys = ("kind", "params", "bom", "steps", "checks", "sources", "notes", "artifacts", "assembly_parts", "reference")
    cad = deepcopy({k: active[k] for k in keys if k in active})
    cad["artifacts"] = {k: v for k, v in cad["artifacts"].items() if k not in ("entry", "research", "materials", "materials_data")}
    return cad


def physical_parts(recipe):
    """Compare a purchased piece independently of its installed pose and free-text notes."""
    position_fields = {"offset", "parent", "mount", "approach", "install_step", "moving", "spec"}
    ratings = {p["part_id"]:p for p in recipe.get("circuit", {}).get("components", [])}
    return {p["id"]:[{k:v for k,v in p.items() if k not in position_fields}, ratings.get(p["id"])]
            for p in recipe.get("parts", []) if p["mode"] == "buy"}


def impact(active, new, completed):
    if active.get("kind") != new["kind"]:
        return {"changed_parts": [], "carried": {}, "review": dict(completed)}
    def signatures(manifest):
        by_id = {}
        for r in manifest.get("bom", []):
            model = manifest["artifacts"].get("parts", {}).get(r["id"], {}).get("stl")
            by_id[r["id"]] = digest([r.get(k) for k in ("model", "spec", "qty", "action")] +
                                    [manifest.get("hashes", {}).get(model)])
        return by_id
    old_parts, new_parts = signatures(active), signatures(new)
    changed = {k for k in old_parts.keys() | new_parts.keys() if old_parts.get(k) != new_parts.get(k)}
    same_geometry = (active["params"] == new["params"] and not changed)
    old_steps = {s["id"]: s for s in active.get("steps", [])}
    steps = {s["id"]: s for s in new["steps"]}
    carried, review = {}, {}
    for ident, done in completed.items():
        item = steps.get(ident)
        # Printed parts can be carried independently. Physical assembly steps can depend
        # on an earlier modified part even when a vendor part itself did not change.
        parts = (item or {}).get("parts", [])
        printed = set(new["artifacts"].get("parts", {}))
        keep = (item == old_steps.get(ident) and item and
                (same_geometry or ("打印" in item["title"] and parts and
                                   set(parts) <= printed and not changed.intersection(parts))))
        (carried if keep else review)[ident] = done
    return {"changed_parts": sorted(changed), "carried": carried, "review": review}
