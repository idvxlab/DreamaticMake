"""Axis-only advice for one manufacturer's envelope. Never a CAD or purchase reference."""
from itertools import permutations
from math import isfinite

from . import m2_fit


_WORLD = "XYZ"
_LOCAL = ("length", "width", "height")


def _current_map(info):
    """CadQuery Location uses extrinsic XYZ. A box cannot identify the placement."""
    slot = info["slot"]
    parts = info.get("design", {}).get("parts", [])
    matches = [p for p in parts if p.get("id") == slot["part"]]
    if not slot.get("mount") or len(matches) != 1:
        return None
    part = matches[0]
    if any(k in part for k in ("mirror", "mirrored", "transform", "matrix", "scale")):
        return None
    # A canonical design omits the identity rotation, but includes the position.
    if "rotation" not in part and "offset" not in part:
        return None
    angles = part.get("rotation", (0, 0, 0))
    if not isinstance(angles, (tuple, list)) or len(angles) != 3:
        return None
    mapping = _WORLD
    for angle, pair in zip(angles, ("YZ", "XZ", "XY")):
        if type(angle) not in (int, float) or not isfinite(angle) or angle % 90:
            return None
        if angle % 180:
            mapping = mapping.translate(str.maketrans(pair, pair[::-1]))
    return mapping


def compare(ctx, axes, boxes):
    """Compare all six orthogonal assignments, without disclosing dimensions.

    An unlabelled triple can locate tight world axes. It can never establish
    which edge is the length, width or height, even if a local STEP box agrees.
    """
    info = ctx.get("installation") or {}
    slot = info.get("slot") or {}
    size = slot.get("size")
    pid = ctx.get("part")
    if not pid or slot.get("part") != pid or not m2_fit._xyz(size) or ctx.get("sheet_stock"):
        return None
    layout = info.get("design", {}).get("layout") or {}
    if "slots" in layout and [s for s in layout["slots"] if s.get("part") == pid] != [slot]:
        return None
    named = all(k in axes for k in _LOCAL)
    dims = [axes[k]["mm"] for k in _LOCAL] if named else next(iter(boxes), None)
    if not m2_fit._xyz(dims):
        return None
    # The caller already checked the merchant and operator. Reject incompatible
    # drawings here too, before using a single complete set from one publication.
    if any(not m2_fit._xyz(b) or sorted(b) != sorted(dims) for b in boxes):
        return None
    current = _current_map(info) if named else None
    result = dict(basis="manufacturer", axes="named" if named else "unlabelled")
    options = []
    for perm in permutations(_WORLD):
        mapping = "".join(perm)
        over = [axis for axis, limit in zip(_WORLD, size) if dims[mapping.index(axis)] > limit]
        if mapping == current:
            result.update(current_map=current, current_over=over)
        option = dict(over=over)
        if named:
            option["map"] = mapping
        if option not in options:
            options.append(option)
    fitting = [o for o in options if not o["over"]]
    if not fitting:
        result["status"] = "oversize"
        # For each alternative retain only minimal sets of axes to revisit.
        result["options"] = [o for o in options
                             if not any(set(p["over"]) < set(o["over"]) for p in options)]
    else:
        result["status"] = ("orientation_check" if not current else
                            "reorient" if result["current_over"] else "within_reservation")
        result["options"] = fitting if named else []
    return result


def explain(review):
    """Describe a reversible layout comparison without promising clearance."""
    status=review.get("status")
    if status=="source_conflict" or review.get("basis")!="manufacturer":
        return ""
    options=review.get("options") or []
    current=review.get("current_map")
    if status=="oversize":
        alternatives=list(dict.fromkeys("、".join(o["over"]) for o in options if o.get("over")))
        directions=" 或 ".join(alternatives)
        return ("按厂家外形，沿三个轴换向仍会超出预留。"+
                (f"可比较沿 {directions} 方向调整内部空间的方案。" if directions else "")+
                "先比较更小的款式，保留已确认的外形。")
    if status=="within_reservation":
        return "按厂家长宽高与模型局部轴对应的假设，当前方向的外形未超出预留。还要复核固定孔、接头和活动间隙。"
    if status=="reorient" and current and review.get("current_over"):
        fitting=[o["map"] for o in options if o.get("map") and not o["over"]]
        if fitting:
            suggested=min(fitting,key=lambda s:sum(x!=y for x,y in zip(current,s)))
            over="、".join(review["current_over"])
            length,width,height=suggested
            return (f"按厂家长宽高与模型局部轴对应的假设，当前沿 {over} 轴超出预留。"
                    f"可先试排，让长沿 {length} 轴、宽沿 {width} 轴、高沿 {height} 轴。"
                    "改外壳前先检查安装孔、出线和运动间隙。")
    if status=="orientation_check" or status=="reorient":
        return ("厂家未标明三边分别对应哪个方向。" if review.get("axes")=="unlabelled" else "尚未确认零件的安装方向。") + (
                "至少一种摆放方式能容纳外形，先核对尺寸图、安装面和出线。")
    return ""
