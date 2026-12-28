"""Single-part proposals from specialists. Only the host executes and adopts code."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from . import m1_geometry
from .m1_rules import digest
from .m2_resources import brief_measurement


def check_assignment(part, reserved):
    if part == "":
        return
    m1_geometry._identifier(part)
    if part.casefold() in reserved:
        raise ValueError(f"{part} 与已绑定的接口或其他任务的零件 ID 冲突")
    reserved.add(part.casefold())


def observe(part, program):
    """Isolated single-solid CAD build. No access to project files or assets."""
    design = {"title": "候选零件独立检查", "parts": [
        {"id": part, "name": part, "code": program, "offset": [0, 0, 0], "color": "#487776"}]}
    with TemporaryDirectory(prefix="zhizao-team-part-") as temp:
        measured = m1_geometry.build(Path(temp), design)["parts"][part]
    return brief_measurement(measured)


def artifact(report, item, measurement):
    """Bind a usable reference to the exact inputs, worker output and observation."""
    version = digest({"project": report["project_key"], "revision": report["revision"],
                      "context": report["context_digest"], "task": item["task_digest"],
                      "basis": item["basis"], "upstream": item["depends"], "source_run": item["source_run"],
                      "part": item["part_id"], "output": item["output"], "measurement": measurement})
    return {"part_id": item["part_id"], "revision": report["revision"], "reference": "team:" + version,
            "program_digest": digest(item["output"]["program"]), "measurement": measurement,
            "scope": "局部坐标下单个实体的 STEP 读回，长度 mm、体积 mm³。装配、运动和实物仍待验证。"}


def valid(report, item, task):
    part = task.get("part_id", "")
    if not part:
        return "artifact" not in item and "program" not in item["output"] and "part_id" not in item
    if item.get("part_id") != part:
        return False
    if item["output"].get("conflicts"):
        return "artifact" not in item
    obj = item.get("artifact")
    return (isinstance(obj, dict) and isinstance(obj.get("measurement"), dict)
            and bool(obj["measurement"].get("size")) and obj == artifact(report, item, obj["measurement"]))


def public_result(item):
    """Downstream consumers receive measured data and a reference, never executable text."""
    if "program" not in item.get("output", {}):
        return item
    safe = deepcopy(item)
    safe["output"].pop("program")
    return safe
