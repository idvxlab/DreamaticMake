"""Extract one identified bearing stack from the fixed Voron STEP, retaining instance placements."""
import gzip
import hashlib
import json
import os
import tempfile
from pathlib import Path


def _extract(step):
    import cadquery as cq
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPCAFControl import STEPCAFControl_Reader
    from OCP.TCollection import TCollection_ExtendedString
    from OCP.TDataStd import TDataStd_Name
    from OCP.TDF import TDF_Label, TDF_LabelSequence
    from OCP.TDocStd import TDocStd_Document
    from OCP.XCAFDoc import XCAFDoc_DocumentTool

    reader = STEPCAFControl_Reader()
    reader.SetNameMode(True)
    reader.SetColorMode(False)
    reader.SetLayerMode(False)
    if reader.ReadFile(str(step)) != IFSelect_RetDone:
        raise ValueError("无法读入 Voron STEP")
    doc = TDocStd_Document(TCollection_ExtendedString("XCAF"))
    if not reader.Transfer(doc):
        raise ValueError("无法还原 Voron 的组件实例")
    tool = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    roots = TDF_LabelSequence()
    tool.GetFreeShapes(roots)

    def instance_name(label):
        attr = TDataStd_Name()
        return attr.Get().ToExtString() if label.FindAttribute(TDataStd_Name.GetID_s(), attr) else ""

    def children(label):
        seq = TDF_LabelSequence()
        tool.GetComponents_s(label, seq)
        for instance in seq:
            ref = TDF_Label()
            if tool.GetReferredShape_s(instance, ref):
                yield instance_name(instance), ref, cq.Location(tool.GetLocation_s(instance))

    matches = []
    def search(label, path, loc):
        for name, ref, placement in children(label):
            child_path = path + [name]
            world = loc * placement
            if "A Drive:1" in child_path and child_path[-2:] == ["Bearing Stacks:1", "F623 Stack:1"]:
                matches.append((ref, child_path, world))
            elif tool.IsAssembly_s(ref):
                search(ref, child_path, world)

    for root in roots:
        search(root, [instance_name(root)], cq.Location(tool.GetLocation_s(root)))
    if len(matches) != 1:
        raise ValueError(f"无法唯一识别 A Drive 第一组 F623 Stack：{len(matches)}")
    stack, path, stack_location = matches[0]
    pieces = []
    for name, ref, loc in children(stack):
        shape = cq.Shape.cast(tool.GetShape_s(ref)).moved(stack_location * loc)
        verts, faces = shape.tessellate(0.08,0.18)
        pieces.append(dict(instance=name, center_mm=list(shape.Center().toTuple()), volume_mm3=shape.Volume(),
                           vertices=[[round(a,4) for a in v.toTuple()] for v in verts], faces=faces))
    if len(pieces) != 4 or sorted(p["instance"].lower().split(":")[0] for p in pieces) != ["f623-rs"]*2 + ["m3_washer"]*2:
        raise ValueError("轴承组的实例名称或数量与固定版本不符")
    # The vector between the bearing centres follows the actual stack axis in the assembly.
    bearings = [p for p in pieces if p["instance"].lower().startswith("f623")]
    direction = [b-a for a,b in zip(bearings[0]["center_mm"],bearings[1]["center_mm"])]
    length = sum(v*v for v in direction)**0.5
    if length <= 0.01:
        raise ValueError("轴承组中心重合，无法取得展开轴")
    axis = [v/length for v in direction]
    pieces.sort(key=lambda p: sum(a*b for a,b in zip(p["center_mm"],axis)))
    for i, part in enumerate(pieces):
        is_bearing = part["instance"].lower().startswith("f623")
        part.update(name=part["instance"], color="#577685" if is_bearing else "#bc873c",stage=i+1,
                    moving=False, approach=[round(v*8,4) for v in axis])
    return dict(instance_path=path, axis=axis, parts=pieces)


def write_drive_view(out,cache,source_sha):
    """Cache only verified derived mesh data. Labels and instance transforms come from the STEP."""
    source = out/"upstream/V0.2r1.step"
    key = cache/f"drive-F623-v1-{source_sha}.json.gz"
    data = None
    if key.exists():
        try:
            with gzip.open(key,"rt",encoding="utf-8") as f:
                envelope=json.load(f)
            raw=envelope["payload"].encode()
            if envelope["sha256"]==hashlib.sha256(raw).hexdigest():
                data=json.loads(raw)
        except (ValueError, OSError, KeyError, EOFError):
            pass
    if data is None:
        data = _extract(source)
        raw=json.dumps(data,ensure_ascii=False,separators=(",",":"))
        compressed=gzip.compress(json.dumps(dict(payload=raw,sha256=hashlib.sha256(raw.encode()).hexdigest())).encode())
        with tempfile.NamedTemporaryFile(dir=cache,delete=False) as f:
            f.write(compressed)
            tmp=Path(f.name)
        try:
            os.replace(tmp,key)
        finally:
            tmp.unlink(missing_ok=True)
    pieces=data["parts"]
    labels=["下垫片","第一只 F623 法兰轴承","第二只 F623 法兰轴承","上垫片"]
    for i, piece in enumerate(pieces, 1):
        piece["id"] = f"instance-{i}"
        if i == 3:
            piece["color"]="#8297a3"
    steps=[dict(title=label+" · "+p["instance"], instruction="模型按整机坐标由下向上展开，终点取自原厂 STEP，8 mm 入场位移用于展示。实物倒置装配及螺钉、打印隔套见手册第 70–71 页。")
           for label,p in zip(labels,pieces)]
    viewer_data=json.dumps(dict(kind="voron_drive_stack",parts=pieces,steps=steps,travel=0),ensure_ascii=False,separators=(",",":"))
    page=Path(__file__).with_name("cad-viewer.html").read_text("utf-8").replace("/*CAD_DATA*/",viewer_data)
    page=page.replace("装配与行程","Voron A 驱动 · F623 轴承组").replace("拖动模型旋转视角",
        '四个采购件位于上游整机坐标系中。拖动可旋转。 <a href="drive-sequence.html">查看官方图解</a> · <a href="upstream/Manuals/VORON_V0.2r1_Assembly_Manual.pdf#page=70">原手册第 70 页</a>')
    (out/"drive-assembly.html").write_text(page,"utf-8")
    return dict(source_sha256=source_sha,instance_path=data["instance_path"],axis=data["axis"],
                parts=[{k:p[k] for k in ("instance","center_mm","volume_mm3","stage")} for p in pieces],
                display_translation_mm=8,manual_pages=[70,71])
