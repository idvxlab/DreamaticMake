"""Finite rectangular allowance trials in the current assembly's world frame.

Each trial contains the component's current AABB. No part moves. A clear
box only excludes positive-volume intersections with other modelled solids.
It proves neither enclosure containment nor clearance for insertion, wiring,
motion or tolerances. Obstruction of a box need not obstruct the actual part.
"""
from itertools import product
from math import isclose, isfinite
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from . import m1_geometry as geometry
from .m1_store import _check


_EPS = 1e-6  # mm, allow only numerical noise at a nominally flush face
_MAX_INTERSECTIONS = 512
_SECONDS = 45
_UNAVAILABLE = (ValueError, TypeError, KeyError, IndexError, OSError, ArithmeticError,
                RuntimeError, MemoryError, ImportError, AttributeError)


def _vector(value, low=-100000, high=100000):
    if (not isinstance(value, (list, tuple)) or len(value) != 3 or
            any(type(x) not in (float, int) or not low <= x <= high or not isfinite(x) for x in value)):
        raise ValueError("需要有限且范围有效的 XYZ 数值")
    return list(value)


def _empty(key, size, alternatives):
    row = dict(part=key, reserved_mm=size, status="unknown", tested=0, planned=0,
               complete=False, blockers=[], center_blockers=[], best=None)
    if alternatives:
        row["clear_options"] = []
    return row


def _evidence(measurements):
    parts = measurements["parts"]
    if not isinstance(parts, dict) or not 1 <= len(parts) <= geometry.MAX_PARTS:
        raise ValueError("零件数量超限或没有本版读回")
    result = {}
    for name, data in parts.items():
        key = geometry._identifier(name)
        row = {k: _vector(data[k]) for k in ("min", "max")}
        for field in ("size", "local_size"):
            if field in data:
                row[field] = _vector(data[field], 1e-6, 10000)
        if "volume" in data:
            v = data["volume"]
            if type(v) not in (float, int) or not 0 < v <= 1e15:
                raise ValueError("体积证据无效")
            row["volume"] = v
        if "solids" in data:
            n = data["solids"]
            if type(n) is not int or not 1 <= n <= 1024:
                raise ValueError("实体数无效")
            row["solids"] = n
        result[key] = row
    if len(set(k.casefold() for k in result)) != len(result):
        raise ValueError("零件文件名冲突")
    return result


def _run_step_worker(folder, parts, action, *, candidate_bytes=None, **spec):
    """Copy only this assembly and its declared regular STEP files to the worker."""
    folder = Path(folder)
    _check(folder, directory=True)
    with TemporaryDirectory(prefix="zhizao-reserve-") as temp:
        root = Path(temp)
        limit = geometry._MAX_ARTIFACTS
        for name in ("assembly", *parts):
            source = folder / (name + ".step")
            _check(source)
            size = source.stat().st_size
            if not 32 <= size <= limit:
                raise ValueError("STEP 尺寸超限或不完整")
            raw = source.read_bytes()
            if len(raw) != size:
                raise ValueError("STEP 在读取中变化")
            (root / source.name).write_bytes(raw)
            limit -= size
        if candidate_bytes is not None:
            if action!="candidate_fit" or not 32<=len(candidate_bytes)<=min(limit,32*1024*1024):
                raise ValueError("外部候选件或整组 STEP 超过试排限制")
            # A hyphen cannot occur in the project's part identifiers.
            (root/"fit-candidate.step").write_bytes(candidate_bytes)
        return geometry._run_worker(root, dict(action=action, parts=parts, **spec))


def screen_many(folder, measurements, reservations, *, alternatives=False):
    """Read one isolated assembly for {part_id: [X, Y, Z]} reservations.

    The caller supplies a trusted, internally generated candidate directory.
    Only independent regular STEP files go to the size- and time-limited worker.
    """
    if not isinstance(reservations, dict) or not reservations:
        return {}
    rows, valid = {}, {}
    for key, size in reservations.items():
        try:
            values = _vector(size, .01, 10000)
        except _UNAVAILABLE:
            values = []
        rows[key] = _empty(key if isinstance(key, str) else "", values, alternatives)
        if values:
            valid[key] = values
    try:
        parts = _evidence(measurements)
        todo = {key: size for key, size in valid.items() if key in parts}
        if not todo:
            return rows
        checked = _run_step_worker(folder, parts, "reserve_solids", reservations=todo,
                                   alternatives=bool(alternatives))
        if checked.keys() == todo.keys():
            rows.update(checked)
    except _UNAVAILABLE:
        pass
    return rows


def screen(folder, measurements, part, reserved_mm, *, alternatives=False):
    if not isinstance(part, str):
        return _empty("", [], alternatives)
    return screen_many(folder, measurements, {part: reserved_mm}, alternatives=alternatives)[part]


def _verify(actual, expected):
    for key in ("min", "max", "size"):
        if key in expected and any(abs(a-b) > .0005 for a, b in zip(actual[key], expected[key])):
            raise ValueError("零件边界与本版装配读回不一致")
    if "volume" in expected and not isclose(actual["volume"], expected["volume"], rel_tol=1e-5, abs_tol=1e-5):
        raise ValueError("零件体积与本版装配读回不一致")
    if "solids" in expected and actual["solids"] != expected["solids"]:
        raise ValueError("零件实体数与本版装配读回不一致")


def _world(cq, parts):
    world = {}
    for shape, name, pose, _ in cq.Assembly.load(str(Path.cwd() / "assembly.step")):
        key = geometry._identifier(name.split("/")[-1])
        if key not in parts or key in world:
            raise ValueError("装配零件不匹配")
        # Per-part STEP files are LOCAL. The assembly supplies the transform,
        # including any non-identity rotation, and the actual obstruction solids.
        local = geometry._read_component(Path.cwd() / (key + ".step"), cq)
        placed = local.moved(pose)
        solid = geometry._component([shape.moved(pose)], cq)
        actual = geometry._measure(solid)
        _verify(actual, parts[key])
        _verify(actual, geometry._measure(placed))
        geometry._check_bodies(key, geometry._bodies(placed), solid)
        if "local_size" in parts[key]:
            _verify(geometry._measure(local), {"size": parts[key]["local_size"]})
        world[key] = (solid, actual)
    if world.keys() != parts.keys():
        raise ValueError("总装 STEP 不完整")
    return world


def _overlaps(a, b):
    return all(lo < hi2 and lo2 < hi for lo, hi, lo2, hi2 in
               zip(a["min"], a["max"], b["min"], b["max"]))


def _box(cq, bounds):
    return cq.Solid.makeBox(*(b-a for a, b in zip(bounds["min"], bounds["max"])), pnt=tuple(bounds["min"]))


class _Budget:
    def __init__(self):
        self.left = _MAX_INTERSECTIONS
        self.until = monotonic() + _SECONDS

    def check_time(self):
        if monotonic() >= self.until:
            raise TimeoutError("包络求交超时")

    def common(self, cq, a, b):
        from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
        from OCP.TopTools import TopTools_ListOfShape
        self.check_time()
        if self.left <= 0:
            raise TimeoutError("包络求交计算预算已满")
        self.left -= 1
        args, tools = TopTools_ListOfShape(), TopTools_ListOfShape()
        args.Append(a.wrapped)
        tools.Append(b.wrapped)
        op = BRepAlgoAPI_Common()
        op.SetArguments(args)
        op.SetTools(tools)
        op.SetNonDestructive(True)
        op.SetRunParallel(False)
        op.Build()
        self.check_time()
        if not op.IsDone() or op.Shape().IsNull():
            raise ValueError("包络求交未完成")
        common = cq.Shape.cast(op.Shape())
        if not common.isValid():
            raise ValueError("包络求交形体无效")
        solids = common.Solids()
        if any(not 0 < s.Volume() < 1e15 for s in solids):
            raise ValueError("包络求交体积不可信")
        return solids


def _plan(size, actual):
    extra = [max(0., a-b) for a, b in zip(size, actual["size"])]
    splits = list(product(*[(.5, 0., 1.) if n > _EPS else (.5,) for n in extra]))
    # Start centered, then change as few axes as possible. Within that
    # group, try the smallest displacement from the original center first.
    splits.sort(key=lambda f: (sum(x != .5 for x in f), sum((d*(x-.5))**2 for x, d in zip(f, extra))))
    for split in splits:
        low = [d*x for x, d in zip(split, extra)]
        high = [d*(1-x) for x, d in zip(split, extra)]
        yield dict(min_mm=[a-b for a, b in zip(actual["min"], low)],
                   max_mm=[a+b for a, b in zip(actual["max"], high)],
                   extra_min_mm=low, extra_max_mm=high)


def _trials(cq, world, row, budget):
    key, size = row["part"], row["reserved_mm"]
    budget.check_time()
    part = world[key][1]
    if any(a > b+_EPS for a, b in zip(part["size"], size)):
        row["status"] = "oversize"
        return
    plan = list(_plan(size, part))
    row["planned"] = len(plan)
    # Clip each nearby obstruction once to the union of trial boxes. A
    # housing AABB can surround a completely empty cavity. It cannot itself
    # establish that the cavity is occupied.
    outer = {"min": [min(p["min_mm"][i] for p in plan) for i in range(3)],
             "max": [max(p["max_mm"][i] for p in plan) for i in range(3)]}
    cover = _box(cq, outer)
    obstacles = []
    for pid, (solid, bounds) in sorted(world.items()):
        if pid == key or not _overlaps(bounds, outer):
            continue
        for segment in budget.common(cq, solid, cover):
            obstacles.append((pid, segment, geometry._measure(segment)))
    blocked, clear = set(), []
    for option in plan:
        budget.check_time()
        bounds = dict(min=option["min_mm"], max=option["max_mm"])
        box = None
        hits = set()
        for pid, segment, b in obstacles:
            if pid in hits or not _overlaps(b, bounds):
                continue
            if bounds == outer or all(a <= c and d <= e for a, c, d, e in
                                      zip(bounds["min"], b["min"], b["max"], bounds["max"])):
                hits.add(pid)
            else:
                box = box or _box(cq, bounds)
                if budget.common(cq, segment, box):
                    hits.add(pid)
        budget.check_time()
        if not row["tested"]:
            row["center_blockers"] = sorted(hits)
        row["tested"] += 1
        blocked.update(hits)
        row["blockers"] = sorted(blocked)
        if not hits:
            clear.append(option)
            if "clear_options" not in row:
                break
    row.update(complete=row["tested"] == row["planned"],
               status="clear" if clear else "obstructed", best=clear[0] if clear else None)
    if "clear_options" in row:
        row["clear_options"] = clear


def worker(task):
    """Invoked only inside m1_geometry's isolated CAD worker."""
    import cadquery as cq
    budget = _Budget()
    world = _world(cq, task["parts"])
    results = {}
    for pid, size in task["reservations"].items():
        row = results[pid] = _empty(pid, size, task["alternatives"])
        try:
            _trials(cq, world, row, budget)
        except _UNAVAILABLE:
            # Keep counts for fully tested positions. Partial work cannot
            # establish obstruction of all trials or release a clear option.
            continue
    return results
