"""Static candidate-to-assembly distances inside the existing isolated CAD worker.

The caller supplies an already placed, read-back candidate shape. Only the original
assembly and original part STEP files in the worker's current directory are read.
No placement search, mounting judgment, purchase decision or project write occurs.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from itertools import combinations
from math import fsum, isfinite
from pathlib import Path
import re
from types import MappingProxyType

from . import m1_geometry as geometry, m1_reserve_solids as reserve
from .m1_store import _check


_MAX_POSES = 24
_MAX_BODY_PAIRS = 65536
_CONTACT_MM = 1e-6
_SCOPE = ("仅比较当前姿态下候选件与其余已建模实体的静态净距和相交体积。"
          "接触可能是配合面，也可能需要留隙。未验证采购规格、安装位置、承托、装入路径、线束、运动和公差。")


@dataclass
class _World:
    part: str
    assembly_sha256: str
    pieces: MappingProxyType
    budget: reserve._Budget
    attempts: int = 0


def _digest(path):
    _check(path)
    if not 32 <= path.stat().st_size <= geometry._MAX_ARTIFACTS:
        raise ValueError("总装 STEP 不完整或超过读取上限")
    return sha256(path.read_bytes()).hexdigest()


def load_world(cq, part, parts, *, assembly_sha256):
    """Read and bind the trusted assembly once. Reject an incomplete declaration or import."""
    budget = reserve._Budget()
    try:
        part = geometry._identifier(part)
        declared = reserve._evidence({"parts": parts})
        if part not in declared or len(declared) < 2:
            raise ValueError("需要待替换件和至少一个其他零件")
        if any(not {"min", "max", "size", "volume", "solids"} <= p.keys() for p in declared.values()):
            raise ValueError("原版零件的边界、尺寸、体积或实体数声明不完整")
        root = Path.cwd()
        path = root / "assembly.step"
        if (not isinstance(assembly_sha256, str) or not re.fullmatch("[a-f0-9]{64}", assembly_sha256)
                or _digest(path) != assembly_sha256):
            raise ValueError("总装 STEP 与指定版本的摘要不符")
        remaining = geometry._MAX_ARTIFACTS - path.stat().st_size
        for key in declared:
            file = root / (key + ".step")
            _check(file)
            size = file.stat().st_size
            if not 32 <= size <= remaining:
                raise ValueError("分件 STEP 不完整或总读取量超限")
            remaining -= size
        # Verify ID uniqueness, all original poses, local solids and their per-body
        # centres/volumes. The read-back replacement target is kept only as a datum.
        pieces = reserve._world(cq, declared)
        # XCAF may omit a root. Verify that the independent plain reader transfers
        # every body, even for a damaged assembly whose name list appears complete.
        raw = geometry._read_component(path, cq)
        expected = [body for solid, _ in pieces.values() for body in geometry._bodies(solid)]
        geometry._check_bodies("总装", expected, raw)
        if _digest(path) != assembly_sha256:
            raise ValueError("总装 STEP 在读取期间发生变化")
        budget.check_time()
        return _World(part, assembly_sha256, MappingProxyType(pieces), budget)
    except Exception as exc:
        raise ValueError("总装声明、分件或 STEP 读回不完整，无法复核净距") from exc


def original(world):
    """Return the old component in assembly coordinates without exposing a mutable datum."""
    return world.pieces[world.part][0].copy()


def _distance(a, b):
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    op = BRepExtrema_DistShapeShape()
    # Parallelise only this read-only OCC query, within the isolated CAD job.
    # Boolean operations remain serial and non-destructive as in the reserve worker.
    op.SetMultiThread(True)
    op.LoadS1(a.wrapped)
    op.LoadS2(b.wrapped)
    op.Perform()
    if not op.IsDone() or op.NbSolution() < 1:
        raise ValueError("未得到实体间最小距离")
    value = op.Value()
    if not isfinite(value) or value < 0:
        raise ValueError("最小距离无效")
    return value


def _bodies(shape, bounds):
    if bounds["solids"] == 1:
        return [(shape, bounds)]
    return [(s, geometry._measure(s)) for s in shape.Solids()]


def _overlap(cq, candidate_bodies, other, bounds, budget):
    """Boolean each potentially interacting solid; do not double count overlapping components."""
    peer_bodies = _bodies(other, bounds)
    if len(candidate_bodies) * len(peer_bodies) > _MAX_BODY_PAIRS:
        raise ValueError("候选与零件的实体组合超限")
    fragments = []
    for a, ab in candidate_bodies:
        for b, bb in peer_bodies:
            if reserve._overlaps(ab, bb):
                fragments.extend(budget.common(cq, a, b))
                if len(fragments) > 256:
                    raise ValueError("相交区域过多")
    if len(fragments) > 1:
        # Purchased STEP models may contain interpenetrating sub-solids. A sum
        # would overstate the common volume if their clipped regions also overlap.
        pieces = [(s, geometry._measure(s)) for s in fragments]
        for (a, ab), (b, bb) in combinations(pieces, 2):
            if reserve._overlaps(ab, bb) and budget.common(cq, a, b):
                raise ValueError("多实体相交区域重叠，无法可靠合计体积")
    volume = fsum(s.Volume() for s in fragments)
    if not isfinite(volume) or volume < 0:
        raise ValueError("相交体积无效")
    return volume


def _unknown(part, digest, reason):
    return dict(status="unknown", complete=False, part=part if isinstance(part, str) else "",
                assembly_sha256=digest, candidate_mm=None, pairs=[], blockers=[], contacts=[],
                min_distance_mm=None, scope=_SCOPE, reason=reason)


def compare_world(cq, candidate, world, *, replacement=None):
    """Test one finite world-frame pose against every peer; no partial clearances on failure."""
    if not isinstance(world, _World):
        return _unknown("", None, "缺少已复核的总装")
    try:
        budget = world.budget
        budget.check_time()
        world.attempts += 1
        if world.attempts > _MAX_POSES:
            raise TimeoutError("候选姿态数超限")
        placed = geometry._component([candidate], cq)
        if (len(candidate.Edges()) != len(placed.Edges()) or
                len(candidate.Vertices()) != len(placed.Vertices())):
            raise ValueError("候选几何存在独立线段或点")
        measured = geometry._measure(placed)
        bodies = _bodies(placed, measured)
        pairs, blockers, contacts = [], [], []
        for key, (other, bounds) in world.pieces.items():
            if key == world.part:
                if replacement is None:
                    continue
                # For a clearance probe, test the replacement itself as well
                # as every neighbour, never the original stand-in at this slot.
                other,bounds=replacement,geometry._measure(replacement)
            budget.check_time()
            distance = _distance(placed, other)
            volume = (_overlap(cq, bodies, other, bounds, budget)
                      if reserve._overlaps(measured, bounds) else 0.)
            budget.check_time()
            if volume > 0:
                status = "interference"
                distance = 0.
                blockers.append(key)
            elif distance <= _CONTACT_MM:
                status = "contact"
                contacts.append(key)
            else:
                status = "clear"
            pairs.append(dict(part=key, status=status, distance_mm=distance, intersection_mm3=volume))
        if not pairs or len(pairs) + int(replacement is None) != len(world.pieces):
            raise ValueError("零件间比较不完整")
        status = "interference" if blockers else "contact" if contacts else "clear"
        reason = {"interference": "候选件与其他零件有正体积相交。",
                  "contact": "未见正体积相交，有接触或距离在数值容差内。",
                  "clear": "当前姿态下与其余已建模实体分离。"}[status]
        return dict(status=status, complete=True, part=world.part, assembly_sha256=world.assembly_sha256,
                    candidate_mm=measured, pairs=pairs, blockers=blockers, contacts=contacts,
                    min_distance_mm=min(row["distance_mm"] for row in pairs),
                    contact_tolerance_mm=_CONTACT_MM, scope=_SCOPE, reason=reason)
    except TimeoutError:
        reason = "姿态、计算次数或时间超出复核上限。"
    except Exception:
        reason = "候选实体、最小距离或相交体积未完整确认。"
    return _unknown(world.part, world.assembly_sha256, reason)


def compare(cq, candidate, part, parts, *, assembly_sha256):
    """One-shot wrapper. A caller testing multiple poses should reuse load_world()."""
    try:
        world = load_world(cq, part, parts, assembly_sha256=assembly_sha256)
    except ValueError as exc:
        return _unknown(part, None, str(exc))
    return compare_world(cq, candidate, world)
