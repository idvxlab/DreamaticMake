"""Restricted CadQuery programs and independent STEP assembly inspection for M1."""
from __future__ import annotations

import ast
from contextvars import ContextVar
import json
import math
import operator
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory


_child_watcher=ContextVar("cad_child_watcher",default=None)


GUIDE = """part.code 可直接填已提供的 asset:完整摘要以原样装入资产（包括多实体组件），不能填写文件路径。
自建件的 part.code 是 CadQuery 的受限 Python 程序，单位 mm，无 import，cq 已提供。
以换行分隔简单赋值，变量只能是数值、坐标元组/列表或 Workplane。允许 + - * / 和布尔常量。
最后给 result 赋一个恰含一个有效实体的 Workplane。禁止循环、函数、推导式、下标、文件及系统操作。
位姿先绕局部原点按固定 X、Y、Z 轴依次旋转 rotation=[rx,ry,rz]（度），再用 offset 平移至总装坐标。
box 和 cylinder 默认三轴居中，正向拉伸从草图平面开始。
使用 cq.Workplane('XY'/'YZ'/'XZ')，可带 origin=(x,y,z)。
允许 box, cylinder(height,radius), sphere, circle, ellipse, rect, polygon, slot2D, polyline, close,
moveTo, lineTo, line, hLine, vLine, hLineTo, vLineTo, threePointArc, radiusArc, spline, center,
extrude, revolve, loft, workplane, transformed, faces, edges, vertices, fillet, chamfer, shell,
hole, cboreHole, cskHole, pushPoints, cutThruAll, cutBlind, cut, union, intersect, clean, mirror,
translate, rotate。布尔运算的刀具用独立 Workplane。避免重复叠加 offset 和 translate。
示例（注意使用实际项目的尺寸）：
w = 32
body = cq.Workplane("XY").box(w, 20, 5).edges("|Z").fillet(2)
result = body.faces(">Z").workplane().pushPoints([(-10,0),(10,0)]).hole(3)
"""


# Only these methods may be called, and only on an actual Workplane.
_METHODS = frozenset("""
    box cylinder sphere circle ellipse rect polygon slot2D polyline close moveTo lineTo
    line hLine vLine hLineTo vLineTo threePointArc radiusArc spline center extrude revolve
    loft workplane transformed faces edges vertices fillet chamfer shell hole cboreHole
    cskHole pushPoints cutThruAll cutBlind cut union intersect clean mirror translate rotate
""".split())
_ARITHMETIC = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
_RESERVED = re.compile(r"(?:assembly|m1_assembly|aux|con|prn|nul|com[0-9]|lpt[0-9])", re.I)
_MAX_SOURCE = 12_000
MAX_PARTS = 16
_MAX_NODES = 1600
_MAX_CALLS = 96
_TIMEOUT = 90
_INSPECTION_TIMEOUT = 300
_MAX_ARTIFACTS = 96 * 1024 * 1024


def _number(value):
    if type(value) not in (int, float) or not abs(value) <= 100_000:
        raise ValueError("数值超出范围，需为有限数且绝对值不超过 100000")
    return value


def _identifier(name):
    if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]{0,47}", name) or _RESERVED.fullmatch(name):
        raise ValueError("非法或保留的零件 ID")
    return name


def _counts(tree):
    nodes=list(ast.walk(tree))
    return len(nodes),sum(isinstance(n,ast.Call) for n in nodes)


def capacity(parts):
    """Report the current CAD budget using the execution limits, without running any code."""
    used={}
    for part in parts:
        code=part.get("code")
        if not isinstance(code,str) or not code.strip() or len(code)>_MAX_SOURCE or code.startswith("asset:"):
            continue
        try:
            nodes,calls=_counts(ast.parse(code))
        except (SyntaxError,RecursionError,ValueError):
            continue
        if max(nodes/_MAX_NODES,calls/_MAX_CALLS,len(code)/_MAX_SOURCE)>=.75:
            used[part["id"]]=dict(calls=calls,nodes=nodes,characters=len(code))
    return dict(max_parts=MAX_PARTS,remaining_parts=MAX_PARTS-len(parts),
                per_part=dict(calls=_MAX_CALLS,nodes=_MAX_NODES,characters=_MAX_SOURCE),near_limit=used)


def _program(code):
    if not isinstance(code, str) or len(code) > _MAX_SOURCE or not code.strip():
        raise ValueError("建模程序不能为空，最多 12000 字符")
    try:
        tree = ast.parse(code)
    except (SyntaxError, RecursionError) as exc:
        raise ValueError(f"程序语法错误：{exc}") from None
    count,calls=_counts(tree)
    if count>_MAX_NODES or calls>_MAX_CALLS:
        raise ValueError(f"程序过于复杂，CAD 调用 {calls}/{_MAX_CALLS}，语法节点 {count}/{_MAX_NODES}。"
                         "可复用刀具或使用 pushPoints 合并同平面同规格孔，保留全部功能和配合检查。")
    assigned = set()
    for stmt in tree.body:
        if (not isinstance(stmt, ast.Assign) or len(stmt.targets) != 1
                or not isinstance(stmt.targets[0], ast.Name)
                or stmt.targets[0].id == "cq" or stmt.targets[0].id.startswith("_")):
            raise ValueError(f"第 {stmt.lineno} 行只接受普通变量赋值，不允许导入和其他语句")
        for n in ast.walk(stmt.value):
            if isinstance(n, ast.Call):
                if not isinstance(n.func, ast.Attribute) or any(not k.arg or k.arg.startswith("_") for k in n.keywords):
                    raise ValueError(f"第 {n.lineno} 行只支持 cq.Workplane 和允许的 CAD 方法")
                if n.func.attr == "Workplane":
                    if not isinstance(n.func.value, ast.Name) or n.func.value.id != "cq":
                        raise ValueError("只能用 cq.Workplane 创建工作平面")
                elif n.func.attr not in _METHODS:
                    raise ValueError(f"第 {n.lineno} 行不允许调用 {n.func.attr}")
                if len({k.arg for k in n.keywords}) != len(n.keywords):
                    raise ValueError("重复关键字参数")
            elif isinstance(n, ast.Name):
                if n.id != "cq" and n.id not in assigned:
                    raise ValueError(f"第 {n.lineno} 行未知变量 {n.id}")
            elif isinstance(n, ast.Constant):
                if isinstance(n.value, str):
                    if len(n.value) > 120 or not n.value.isprintable():
                        raise ValueError("平面或选择器字符串超长或含非法控制字符")
                elif n.value is not None and type(n.value) is not bool:
                    _number(n.value)
            elif isinstance(n, (ast.List, ast.Tuple)):
                if len(n.elts) > 128:
                    raise ValueError("点列过长")
            elif not isinstance(n, (ast.Attribute, ast.Load, ast.keyword, ast.UnaryOp, ast.USub, ast.UAdd,
                                    ast.BinOp, ast.Add, ast.Sub, ast.Mult, ast.Div)):
                raise ValueError(f"不支持的建模语法 {type(n).__name__}")
            if isinstance(n, ast.Attribute) and n.attr not in _METHODS | {"Workplane"}:
                raise ValueError("不允许访问此属性")
        assigned.add(stmt.targets[0].id)
    if tree.body[-1].targets[0].id != "result":
        raise ValueError("最后一条语句必须是 result = ...")
    return tree


def validate_program(code):
    """Cheap syntax preflight. No CAD or execution takes place here."""
    if isinstance(code,str) and code.startswith("form:"):
        from zhizao.m5 import validate_form
        validate_form(code)
        return
    _program(code)


def _call_error(code, node, args, kwargs, base, exc):
    """Point at the failed method in a chain without echoing source or traversing CAD objects."""
    method=node.func.attr
    line=node.func.end_lineno
    # AST columns use UTF-8 bytes. The attribute ends at the method name,
    # whereas the call starts at the beginning of the entire chain.
    prefix=code.splitlines()[line-1].encode("utf-8")[:node.func.end_col_offset]
    col=len(prefix.decode("utf-8"))-len(method)+1
    details=f"第 {line} 行第 {col} 列 {method}"
    hint=""
    if method in ("fillet","chamfer"):
        key="radius" if method=="fillet" else "length"
        value=args[0] if args else kwargs.get(key)
        if type(value) in (int,float):
            details+=f"（{'圆角半径' if method=='fillet' else '倒角长度'} {value} mm）"
        selector=node.func.value
        if isinstance(selector,ast.Call) and selector.func.attr=="edges":
            details+=f"，已选 {base.size()} 条边"
        else:
            details+=f"，选择集含 {base.size()} 个对象"
        hint="先核对原实体、短边和轮廓相切性。可分组选边或在设计允许时减小圆角半径或倒角长度，再复查同类特征。"
    elif method=="extrude":
        value=args[0] if args else kwargs.get("until")
        if type(value) in (int,float):
            details+=f"（拉伸距离 {value} mm）"
        hint="请核对草图闭合、自交、拉伸方向及与原实体的连接。"
    elif method in ("cut","union","intersect"):
        hint="请核对两个实体的位置和相交范围，检查是否仅在边或顶点接触。"
    reason=" ".join(str(exc)[:160].split()) or type(exc).__name__
    return f"{details} 失败。{reason}"+(f"。{hint}" if hint else "")


def _evaluate(code, cq, *, snapshots=None):
    if code.startswith("form:"):
        from zhizao.m5 import solid
        return _single(solid(code,cq),cq)
    # The model text is never run by a Python interpreter. Each operation is
    # dispatched on an existing Workplane, with arithmetic on plain numbers.
    bindings = {}

    def expr(node):
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name) and node.id in bindings:
            return bindings[node.id]
        if isinstance(node, (ast.List, ast.Tuple)):
            values = [expr(v) for v in node.elts]
            return values if isinstance(node, ast.List) else tuple(values)
        if isinstance(node, ast.UnaryOp):
            x = _number(expr(node.operand))
            return -x if isinstance(node.op, ast.USub) else x
        if isinstance(node, ast.BinOp):
            left, right = _number(expr(node.left)), _number(expr(node.right))
            return _number(_ARITHMETIC[type(node.op)](left, right))
        if not isinstance(node, ast.Call):
            raise ValueError("只允许常量、局部变量、坐标、算术和 CAD 调用")
        method = node.func.attr
        if method == "Workplane":
            base = None
            target = cq.Workplane
        else:
            base = expr(node.func.value)
            if type(base) is not cq.Workplane or method not in _METHODS:
                raise ValueError(f"{method} 只能在 Workplane 上调用")
            target = getattr(base, method)
        args = [expr(arg) for arg in node.args]
        kwargs = {k.arg: expr(k.value) for k in node.keywords}
        if method == "polygon":
            sides = args[0] if args else kwargs.get("nSides")
            if type(sides) is not int or not 3 <= sides <= 128:
                raise ValueError("polygon 边数范围 3 至 128")
        try:
            out = target(*args, **kwargs)
        except Exception as exc:
            raise ValueError(_call_error(code,node,args,kwargs,base,exc)) from None
        if type(out) is not cq.Workplane or out.size() > 256:
            raise ValueError("CAD 操作未返回 Workplane 或选择了过多对象")
        return out

    program = _program(code)
    targets = _receiver_steps(program) if snapshots is not None else {}
    for stmt in program.body:
        try:
            value = expr(stmt.value)
            bindings[stmt.targets[0].id] = value
            if stmt in targets and type(value) is cq.Workplane and value.size() == 1:
                # Later booleans can heal shared edges or tolerances. Freeze
                # intermediate topology before the next statement runs.
                shape = value.val()
                if isinstance(shape, cq.Shape):
                    snapshots.append((stmt.lineno, targets[stmt], shape.copy(), shape.isValid()))
        except Exception as exc:
            raise ValueError(f"第 {stmt.lineno} 行 {stmt.targets[0].id}：{str(exc)[:380]}") from None
    result = bindings["result"]
    if type(result) is not cq.Workplane or result.size() != 1:
        raise ValueError("result 应为单个实体的 Workplane")
    return _single(result.val(), cq)


def _receiver_steps(program):
    """Trace only the assignments producing result, not tools on other branches."""
    name = "result"
    targets = {}
    for stmt in reversed(program.body):
        if stmt.targets[0].id != name:
            continue
        expr = stmt.value
        if isinstance(expr, ast.Call):
            targets[stmt] = expr.func.attr
        while isinstance(expr, ast.Call):
            expr = expr.func.value
        if len(targets) >= 6 or not isinstance(expr, ast.Name) or expr.id == "cq":
            break
        name = expr.id
    return targets


def _same_volume(expected, actual):
    return math.isclose(expected, actual, rel_tol=1e-5, abs_tol=1e-5)


def _step_volume_error(part, expected, actual, cq):
    """Diagnose a rejected build only. Local probes can never approve a failed assembly."""
    limit = max(1e-5, 1e-5 * max(abs(expected), abs(actual)))
    reason = (f"{part['id']} STEP 反读后的体积与设计不符。源模型 {expected:.9g} mm³，"
              f"总装读回 {actual:.9g} mm³，差 {actual-expected:+.6g} mm³，容许差 {limit:.6g} mm³。")
    if part.get("asset") or part.get("reuse") or part["code"].startswith("form:"):
        return reason
    # The ordinary, accepted path has no extra exports. The original worker
    # resource limits and restricted interpreter still apply on this path.
    try:
        snapshots = []
        _evaluate(part["code"], cq, snapshots=snapshots)
        previous = ""
        with TemporaryDirectory(prefix="step-check-") as folder:
            for index, (line, method, shape, valid) in enumerate(snapshots):
                try:
                    if not valid and shape.Solids():
                        return (reason + "单件分步复测中，" + previous +
                                f"第 {line} 行 {method} 后出现无效中间形体。请复查该步边界，再核对最终 STEP。")
                    solid = _single(shape, cq)
                    path = Path(folder) / f"stage-{index}.step"
                    cq.exporters.export(solid, str(path))
                    read = _read_component(path, cq)
                    if len(read.Solids()) != 1:
                        previous = ""
                        continue
                    before, after = solid.Volume(), read.Volume()
                except Exception:
                    previous = ""
                    continue
                if not _same_volume(before, after):
                    return (reason + "单件分步复测中，" + previous +
                            f"第 {line} 行 {method} 后已超差（{after-before:+.6g} mm³）。"
                            "优先复查这一段的轮廓、圆角或相交边界，保留安装接口、造型要求和其他通过项。")
                previous = f"第 {line} 行 {method} 后体积一致，"
    except Exception:
        pass
    return reason + "单件复测未定位到具体操作，请保留接口并复查曲面和装配位姿。"


def _single(shape, cq):
    if not isinstance(shape, cq.Shape) or shape.isNull() or not shape.isValid():
        raise ValueError("CAD 内核未生成有效形体")
    solids = shape.Solids()
    if len(solids) != 1 or len(shape.Faces()) != len(solids[0].Faces()):
        raise ValueError("每个零件必须恰含一个连通实体，请分成多个零件或先 union")
    s = solids[0]
    if not 1e-8 < s.Volume() <= 1e12 or len(s.Faces()) > 4096:
        raise ValueError("零件体积或复杂度超限")
    return s


def _component(shapes, cq):
    """Keep every body and its original location, never silently drop shells."""
    solids = []
    faces = 0
    for obj in shapes:
        if not isinstance(obj, cq.Shape) or obj.isNull() or not obj.isValid():
            raise ValueError("STEP 含无效形体")
        bodies = obj.Solids()
        count = len(obj.Faces())
        if not bodies or count != sum(len(s.Faces()) for s in bodies):
            raise ValueError("STEP 需要闭合实体，不支持独立曲面或空组件")
        solids.extend(bodies)
        faces += count
        if len(solids) > 1024 or faces > 24000:
            raise ValueError("组件最多 1024 个实体及 24000 个面，请拆分模型")
    if not solids or any(not 1e-10 < s.Volume() <= 1e12 for s in solids):
        raise ValueError("STEP 为空或存在无效实体体积")
    return solids[0] if len(solids) == 1 else cq.Compound.makeCompound(solids)


def _read_component(path, cq):
    # Use the plain geometry reader, never the XCAF assembly reader on an
    # external file. The latter may try to open external STEP dependencies.
    from OCP.STEPControl import STEPControl_Reader
    from OCP.IFSelect import IFSelect_RetDone
    reader = STEPControl_Reader()
    if reader.ReadFile(str(path)) != IFSelect_RetDone:
        raise ValueError("STEP 解析失败")
    count = reader.NbRootsForTransfer()
    if not 1 <= count <= 1024 or not all(reader.TransferRoot(i + 1) for i in range(count)):
        raise ValueError("无法完整导入 STEP 根组件")
    return _component((cq.Shape.cast(reader.Shape(i + 1)) for i in range(reader.NbShapes())), cq)


def _measure(shape):
    # Never derive dimensions from a triangulation cached by STL export.
    from OCP.BRepBndLib import BRepBndLib
    from OCP.Bnd import Bnd_Box
    bounds = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape.wrapped, bounds, False, False)
    values = bounds.Get()
    low, high = list(values[:3]), list(values[3:])
    size = [b - a for a, b in zip(low, high)]
    if any(not 1e-6 < n <= 10000 for n in size) or any(not abs(n) <= 100000 for n in low + high):
        raise ValueError("零件尺寸或位姿超出建模范围")
    return {"min": low, "max": high, "size": size, "volume": shape.Volume(),
            "solids": len(shape.Solids())}


def _axis(direction):
    major = max(range(3), key=lambda i: abs(direction[i]))
    if any(abs(x) > 1e-8 for i, x in enumerate(direction) if i != major):
        return "oblique"
    return "xyz"[major]


def _features(shape, cq):
    measured = _measure(shape)
    measured["side_profile_version"]=1
    measured["cylinder_profile_version"]=2
    def windows(face,k):
        """Rectangular cells of a rectilinear planar face, including cut-outs.

        Sweep its real STEP boundary. Face bounding boxes alone would fill a
        through slot, or bridge two disjoint areas of support across empty space.
        """
        edges=face.Edges()
        if not 4<=len(edges)<=128:
            return None
        u,v=[j for j in range(3) if j!=k]
        segments=[]
        for edge in edges:
            if edge.geomType()!="LINE":
                return None
            a,b=edge.startPoint().toTuple(),edge.endPoint().toTuple()
            if abs(a[u]-b[u])<=1e-7:
                continue
            if abs(a[v]-b[v])>1e-7:
                return None
            segments.append((min(a[u],b[u]),max(a[u],b[u]),a[v]))
        cuts=sorted({s for lo,hi,_ in segments for s in (lo,hi)})
        result=[]
        for left,right in zip(cuts,cuts[1:]):
            if right-left<=1e-7:
                continue
            hits=sorted(z for lo,hi,z in segments if lo<(left+right)/2<hi)
            if len(hits)%2:
                return None
            for low,high in zip(hits[::2],hits[1::2]):
                if high-low>1e-7:
                    result.append([left,right,low,high])
            if len(result)>256:
                return None
        area=sum((u1-u0)*(v1-v0) for u0,u1,v0,v1 in result)
        if not result or not math.isclose(area,face.Area(),abs_tol=1e-6,rel_tol=1e-7):
            return None
        return result
    planes = []
    for face in shape.Faces():
        if face.geomType() == "PLANE":
            normal = list(face.normalAt().toTuple())
            planes.append({"axis": _axis(normal), "normal": normal, "center": list(face.Center().toTuple()),
                           "area": face.Area()})
            if planes[-1]["axis"]!="oblique":
                planes[-1]["windows"]=windows(face,"xyz".index(planes[-1]["axis"]))
    measured["planes"] = sorted(planes, key=lambda p: (-p["area"], p["center"]))
    bands = []
    measured["cylinders"] = _cylinders(shape, cq, bands)
    if bands:
        measured["cylindrical_bands"] = bands
    return measured


def _ring_span(face, edges, cylinder, v0, v1):
    """Prove a 360-degree band even when a tangent or a boss splits the rim.

    Unroll the wall. A complete base ring and a stepped opposite rim each
    span one circumference. Only the distance to the *nearest* step is
    guaranteed around the entire axis. Exclude cuts, extra wires and
    non-axial trim, and independently reconcile the analytic surface area.
    """
    from OCP.BRep import BRep_Tool
    if len(face.Wires()) != 1:
        return None
    axis = cylinder.Axis().Direction().Coord()
    origin = cylinder.Location().Coord()
    def height(point):
        return sum((x-o)*a for x,o,a in zip(point,origin,axis))
    r = cylinder.Radius()
    arcs, sides, seams = [], [], []
    for edge in edges:
        if edge.geomType() == "CIRCLE":
            center = edge.arcCenter().toTuple()
            v = height(center)
            if (abs(edge.radius()-r)>1e-7 or v<v0-1e-7 or v>v1+1e-7
                    or math.dist(center,[o+v*a for o,a in zip(origin,axis)])>1e-7):
                return None
            arcs.append((v,edge.Length()))
        elif edge.geomType() == "LINE":
            lo,hi = sorted(height(p.toTuple()) for p in (edge.startPoint(),edge.endPoint()))
            if abs(hi-lo-edge.Length())>1e-7:
                return None
            (seams if BRep_Tool.IsClosed_s(edge.wrapped,face.wrapped) else sides).append((lo,hi))
        else:
            return None
    if len(seams)!=1 or not math.isclose(sum(w for _,w in arcs),2*math.tau*r,rel_tol=1e-7):
        return None
    for base in (v0,v1):
        if not math.isclose(sum(w for v,w in arcs if abs(v-base)<=1e-7),math.tau*r,rel_tol=1e-7):
            continue
        other = [(abs(v-base),w) for v,w in arcs if abs(v-base)>1e-7]
        if not other or not math.isclose(sum(d*w for d,w in other),face.Area(),rel_tol=1e-7,abs_tol=1e-10):
            return None
        span = min(d for d,_ in other)
        lo,hi = (v0,v0+span) if base==v0 else (v1-span,v1)
        if (span<1e-6 or seams[0][0]>lo+1e-7 or seams[0][1]<hi-1e-7
                or any(min(b,hi)-max(a,lo)>1e-7 for a,b in sides)):
            return None
        return lo,hi
    return None


def _cylinders(shape, cq, bands=None):
    """Full, unbroken analytic cylindrical walls in model coordinates.

    Exclude fillets, partial or cross-drilled faces and
    approximations. Length refers to this straight wall, not overall hole
    depth. An inward normal does not by itself establish a through-hole.
    """
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_Cylinder
    features, split = [], {}
    for face in shape.Faces():
        surface = BRepAdaptor_Surface(face.wrapped, True)
        if surface.GetType() != GeomAbs_Cylinder:
            continue
        u0, u1 = surface.FirstUParameter(), surface.LastUParameter()
        v0, v1 = surface.FirstVParameter(), surface.LastVParameter()
        angle = u1 - u0
        if not 0 < angle <= math.tau + 1e-7 or v1 - v0 < 1e-6:
            continue
        cylinder = surface.Cylinder()
        axis = cylinder.Axis().Direction().Coord()
        k = max(range(3), key=lambda i: abs(axis[i]))
        r, length = cylinder.Radius(), v1 - v0
        # A complete wall may be split into two half-cylinders by STEP.
        # Merge only faces sharing both physical seam edges, never two
        # unrelated fillets or superimposed faces from different bodies.
        edges = face.Edges()
        full = abs(angle - math.tau) <= 1e-7
        rims = [e for e in edges if e.geomType() == "CIRCLE" and (not full or e.IsClosed())
                and math.isclose(e.Length(), angle * r, rel_tol=1e-7)]
        seams = [e for e in edges if e.geomType() == "LINE"
                 and math.isclose(e.Length(), length, rel_tol=1e-7)]
        partial = False
        if (len(rims) != 2 or len(seams) != (1 if full else 2) or len(edges) != 2 + len(seams)
                or not math.isclose(face.Area(), angle * r * length, rel_tol=1e-7, abs_tol=1e-10)):
            span = _ring_span(face, edges, cylinder, v0, v1) if full else None
            if span is None:
                continue
            partial = abs(span[0]-v0)>1e-7 or abs(span[1]-v1)>1e-7
            v0,v1 = span
            length = v1-v0
        mid = (v0 + v1) / 2
        center = [a + mid*b for a, b in zip(cylinder.Location().Coord(), axis)]
        point = cq.Vector(surface.Value((u0+u1)/2, mid))
        sign = face.normalAt(point).dot(point - cq.Vector(*center))
        if not math.isclose(abs(sign), r, rel_tol=1e-7, abs_tol=1e-10):
            continue
        direction = [x if axis[k] > 0 else -x for x in axis]
        info = {"diameter": 2*r, "length": length, "internal": sign < 0,
                "axis": _axis(direction), "direction": direction, "center": center}
        if partial:
            # A locally extended rim is not a full-face hole for count/pitch
            # rules. Only shaft-fit may use the proven continuous subspan.
            if bands is not None:
                bands.append(info)
            continue
        if not full:
            key = frozenset(seams)
            if key not in split:
                split[key] = (angle, info)
                continue
            prior_angle, prior = split.pop(key)
            if (abs(prior_angle + angle - math.tau) > 1e-7 or prior["internal"] != info["internal"]
                    or abs(prior["diameter"] - 2*r) > 1e-7 or abs(prior["length"] - length) > 1e-7
                    or math.dist(prior["center"], center) > 1e-7
                    or math.dist(prior["direction"], direction) > 1e-7):
                continue
        features.append(info)
    return sorted(features, key=lambda f: (f["axis"], f["internal"], f["center"], f["diameter"]))


def _inspect(path, cq):
    world, parts, pairs = {}, {}, []
    for obj, name, loc, _ in cq.Assembly.load(str(path)):
        key = _identifier(name.split("/")[-1])
        if key in parts:
            raise ValueError(f"STEP 反读得到重复零件 ID {key}")
        world[key] = _component([obj.moved(loc)], cq)
        parts[key] = _features(world[key], cq)
        for other in list(parts)[:-1]:
            a, b = world[other], world[key]
            distance = a.distance(b)
            common = a.intersect(b)
            overlap = sum(s.Volume() for s in common.Solids())
            if not (math.isfinite(distance) and math.isfinite(overlap)) or distance < 0 or overlap < -1e-8:
                raise ValueError(f"{other} / {key} 的最小距离或相交体积无法测定")
            pairs.append({"a": other, "b": key, "clearance": 0.0 if overlap > 1e-8 else distance,
                          "overlap": max(0.0, overlap)})
    if not parts:
        raise ValueError("总装 STEP 不含零件")
    size = [max(p["max"][axis] for p in parts.values()) - min(p["min"][axis] for p in parts.values())
            for axis in range(3)]
    return {"parts": parts, "pairs": pairs, "size": size}, world


def inspect_step(path):
    """Measure a trusted previously generated assembly, independently of design inputs."""
    import cadquery as cq
    return _inspect(Path(path), cq)[0]


def _preview(folder, design, world):
    from types import SimpleNamespace
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from zhizao.cad_viewer import write_viewer
    parts = [SimpleNamespace(id=p["id"], name=p["name"], color=p["color"], stage=1,
                             moving=False, approach=(0, 0, 0), shape=world[p["id"]])
             for p in design["parts"]]
    output = folder / "preview.html"
    steps = [{"title": design["title"], "instruction": "静态总装 · 拖动旋转，单击下方零件名显示或隐藏。"}]
    if design.get("motion",{}).get("joints"):
        steps[0]["instruction"]="运动示意 · 拖动进度条查看声明姿态。负载、传动闭合与连续避让仍需验证。"
    write_viewer(output, "m1", parts, steps, 0,kinematics=design.get("motion"))


def _asset_model(code):
    import cadquery as cq
    path = Path.cwd() / "model.step"
    if code is not None:
        model = _evaluate(code, cq)
        _measure(model)
        cq.exporters.export(model, str(path))
    return _features(_read_component(path, cq), cq)


def _bodies(shape):
    return [(s.Center().toTuple(), s.Volume()) for s in shape.Solids()]


def _check_bodies(key, expected, world):
    # Exporters may reorder bodies. Check a one-to-one match so that losing
    # or moving an internal body cannot be masked by the outer envelope.
    actual = _bodies(world)
    if len(actual) != len(expected):
        raise ValueError(f"{key} STEP 反读后的实体数与源模型不符")
    for center, volume in expected:
        candidates = ((math.dist(point, center), i) for i, (point, v) in enumerate(actual)
                      if math.isclose(v, volume, rel_tol=1e-5, abs_tol=1e-6))
        distance, index = min(candidates, default=(float("inf"), None))
        if distance > .0005:
            raise ValueError(f"{key} STEP 反读后的实体质心或体积与源模型不符")
        actual.pop(index)


def _generate(design):
    import cadquery as cq
    cwd = Path.cwd()
    assembly = cq.Assembly(name="m1_assembly")
    expected, bodies = {}, {}
    for part in design["parts"]:
        key = part["id"]
        try:
            step, stl = cwd / f"{key}.step", cwd / f"{key}.stl"
            if part["asset"]:
                shape = _read_component(step, cq)
            elif part["reuse"]:
                shape = _single(cq.importers.importStep(str(step)).val(), cq)
            else:
                shape = _evaluate(part["code"], cq)
                _measure(shape)
                cq.exporters.export(shape, str(step))
            freeform=part["code"].startswith("form:")
            if not part["reuse"] and not shape.exportStl(
                    str(stl), tolerance=0.01 if freeform else 0.03,
                    angularTolerance=0.10 if freeform else 0.15, relative=False, parallel=False):
                raise ValueError("STL 导出失败")
            if step.stat().st_size < 32 or stl.stat().st_size <= 84:
                raise ValueError("STEP 或 STL 文件不完整")
            pos = cq.Location(*part["offset"], *part["rotation"])
            assembly.add(shape, name=key, loc=pos, color=cq.Color(part["color"]))
            placed = shape.moved(pos)
            expected[key] = _measure(placed)
            if part["asset"]:
                bodies[key] = _bodies(placed)
        except Exception as exc:
            raise ValueError(f"{key}（{part['name']}）：{str(exc)[:600]}") from None
    assembly.export(str(cwd / "assembly.step"))
    report, world = _inspect(cwd / "assembly.step", cq)
    if expected.keys() != world.keys():
        raise ValueError("STEP 反读得到的零件 ID 与设计不符")
    for part in design["parts"]:
        key = part["id"]
        got = report["parts"][key]
        # Reversing the assembly placement keeps a rotated local dimension
        # distinct from a world-axis installation envelope.
        if any(part["rotation"]):
            pos=cq.Location(*part["offset"], *part["rotation"])
            got["local_size"]=_measure(world[key].moved(pos.inverse))["size"]
        else:
            got["local_size"]=list(got["size"])
        if part["asset"]:
            _check_bodies(key, bodies[key], world[key])
            got["body_centroids_verified"] = len(bodies[key])
        elif got["solids"] != 1:
            raise ValueError(f"{key} STEP 反读后的实体数与源模型不符")
        for axis in ("min", "max", "size"):
            if any(abs(a-b) > 0.0005 for a, b in zip(expected[key][axis], got[axis])):
                raise ValueError(f"{key} STEP 反读后的 {axis} 与设计差异超过 0.0005 mm")
        if not _same_volume(expected[key]["volume"], got["volume"]):
            raise ValueError(_step_volume_error(part, expected[key]["volume"], got["volume"], cq))
        got["reused"] = part["reuse"]
    _preview(cwd, design, world)
    return report


def _limit_resources():
    # Apply before importing the native CAD kernel. A parent-side wall timeout
    # also covers native hangs where the process cannot handle Python signals.
    if os.name == "nt":
        import ctypes as c
        from ctypes import wintypes as w

        class Basic(c.Structure):
            _fields_ = [("process_time", c.c_int64), ("job_time", c.c_int64),
                        ("flags", w.DWORD), ("min_ws", c.c_size_t), ("max_ws", c.c_size_t),
                        ("active", w.DWORD), ("affinity", c.c_size_t), ("priority", w.DWORD),
                        ("scheduling", w.DWORD)]

        class Extended(c.Structure):
            _fields_ = [("basic", Basic), ("io", c.c_uint64 * 6), ("process_memory", c.c_size_t),
                        ("job_memory", c.c_size_t), ("peak_process", c.c_size_t), ("peak_job", c.c_size_t)]

        kernel = c.WinDLL("kernel32", use_last_error=True)
        kernel.CreateJobObjectW.restype = w.HANDLE
        kernel.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
        kernel.SetInformationJobObject.argtypes = [w.HANDLE, c.c_int, w.LPVOID, w.DWORD]
        job = kernel.CreateJobObjectW(None, None)
        info = Extended()
        info.basic.flags = 0x100 | 0x8  # PROCESS_MEMORY and ACTIVE_PROCESS
        info.basic.active = 1
        info.process_memory = 2 * 1024 ** 3
        if not (job and kernel.SetInformationJobObject(job, 9, c.byref(info), c.sizeof(info))
                and kernel.AssignProcessToJobObject(job, w.HANDLE(-1))):
            raise OSError(f"无法设置 CAD 子进程资源限制 (winerror={c.get_last_error()})")
        # The worker owns the handle until process exit.
    elif sys.platform.startswith("linux"):
        import resource
        for kind, maximum in ((resource.RLIMIT_AS, 6 * 1024 ** 3), (resource.RLIMIT_FSIZE, _MAX_ARTIFACTS),
                              (resource.RLIMIT_CPU, _INSPECTION_TIMEOUT)):
            hard = resource.getrlimit(kind)[1]
            n = maximum if hard == resource.RLIM_INFINITY else min(hard, maximum)
            resource.setrlimit(kind, (n, n))


def _prepare(design, temp, previous, folder):
    if not isinstance(design, dict) or not isinstance(design.get("parts"), list) or not 1 <= len(design["parts"]) <= MAX_PARTS:
        raise ValueError(f"M1 总装需要 1–{MAX_PARTS} 个零件")
    title = design.get("title", "三维总装")
    if not isinstance(title, str) or len(title) > 256:
        raise ValueError("总装名称无效")
    ids, parts = set(), []
    (temp / "models").mkdir()
    for part in design["parts"]:
        if not isinstance(part, dict):
            raise ValueError("每个零件必须为对象")
        key = _identifier(part.get("id"))
        if key.lower() in ids:
            raise ValueError(f"零件 ID 重复：{key}")
        ids.add(key.lower())
        name, color = part.get("name", key), part.get("color", "#168583")
        if not isinstance(name, str) or len(name) > 160 or not isinstance(color, str) or not re.fullmatch("#[0-9a-fA-F]{6}", color):
            raise ValueError(f"{key} 的名称或颜色无效，颜色需 #RRGGBB")
        offset = part.get("offset", [0, 0, 0])
        if not isinstance(offset, (list, tuple)) or len(offset) != 3:
            raise ValueError(f"{key} 需要三个坐标的 offset")
        rotation = part.get("rotation", [0, 0, 0])
        if not isinstance(rotation, (list, tuple)) or len(rotation) != 3:
            raise ValueError(f"{key} 需要三个角度的 rotation")
        code = part.get("code")
        asset = isinstance(code, str) and code.startswith("asset:")
        try:
            if asset:
                from .m2_assets import _packet
                record, files = _packet(folder / "assets", code[6:])
                (temp / f"{key}.step").write_bytes(files["model.step"])
                source = ("from pathlib import Path\nimport cadquery as cq\n\n"
                          f"# {code}\n"
                          f"step = Path(__file__).resolve().parents[1] / 'assets' / '{record['id']}' / 'model.step'\n"
                          "result = cq.importers.importStep(str(step))\n")
            else:
                validate_program(code)
                if code.startswith("form:"):
                    source = ("import cadquery as cq\nfrom zhizao.m5 import solid\n\n"
                              f"result = cq.Workplane('XY').newObject([solid({code!r},cq)])\n")
                else:
                    source = "import cadquery as cq\n\n" + code.strip("\r\n") + "\n"
        except ValueError as exc:
            raise ValueError(f"{key}：{exc}") from None
        model = Path("models") / f"{key}.py"
        (temp / model).write_text(source, encoding="utf-8", newline="\n")
        reuse = False
        files = [Path(key + ".stl")] if asset else [Path(key + ".step"), Path(key + ".stl")]
        if previous and all((previous / f).is_file() for f in [model, *files]):
            # Caller passes a previously integrity-checked revision only.
            reuse = (previous / model).read_bytes() == (temp / model).read_bytes()
            if reuse:
                for f in files:
                    shutil.copyfile(previous / f, temp / f)
        parts.append(dict(id=key, name=name, color=color, code=code, offset=[_number(x) for x in offset],
                          rotation=[_number(x) for x in rotation], reuse=reuse, asset=asset))
    from .kinematics import normalize
    return dict(title=title, parts=parts,motion=normalize(design.get("motion"),parts))


def _run_worker(temp, clean):
    with TemporaryDirectory(prefix="zhizao-cad-cache-") as home:
        return _isolated_worker(temp,clean,home)


def _isolated_worker(temp, clean, work):
    limit=_INSPECTION_TIMEOUT if clean.get("action")=="inspection" and clean.get("design",{}).get("motion") else _TIMEOUT
    env = {k: v for k, v in os.environ.items() if k.upper() in {"SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "LANG"}}
    env.update(TEMP=work, TMP=work, TMPDIR=work, HOME=work, USERPROFILE=work, XDG_CACHE_HOME=work, OPENBLAS_NUM_THREADS="1",
               MKL_NUM_THREADS="1", OMP_NUM_THREADS="1")
    try:
        cmd=[sys.executable,"-I","-B","-X","utf8",str(Path(__file__).resolve())]
        options=dict(cwd=temp,env=env,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0),
                     stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        payload=json.dumps(clean).encode()
        if track:=_child_watcher.get():
            with subprocess.Popen(cmd,stdin=subprocess.PIPE,**options) as child:
                track(child)
                try:
                    child.communicate(payload,timeout=limit)
                except BaseException:
                    child.kill()
                    child.wait()
                    raise
        else:
            child=subprocess.run(cmd,input=payload,timeout=limit,**options)
        if child.returncode or not (temp / "result.json").exists():
            raise ValueError(f"CAD 子进程异常退出（{child.returncode}）。请检查资源和几何复杂度。")
        packet = json.loads((temp / "result.json").read_text(encoding="utf-8"))
    except subprocess.TimeoutExpired:
        scope="装配路径和外观复查" if clean.get("action")=="inspection" else "几何构建"
        raise ValueError(f"CAD 子进程{scope}超过 {limit} 秒，检查未完成。请简化几何。") from None
    if "error" in packet:
        raise ValueError(packet["error"])
    return packet["measurements"]


def build(folder: Path, design: dict, previous: Path | None = None) -> dict:
    """Build artifacts into a fresh candidate directory, never a published one."""
    folder = Path(folder)
    previous = Path(previous) if previous else None
    if previous and previous.resolve() == folder.resolve():
        raise ValueError("候选目录和已发布版必须分开")
    with TemporaryDirectory(prefix="zhizao-geometry-") as work:
        temp = Path(work)
        clean = _prepare(design, temp, previous, folder)
        measurements = _run_worker(temp, clean)
        files = [Path("assembly.step"), Path("preview.html")]
        for part in clean["parts"]:
            k = part["id"]
            files.extend((Path(k + ".step"), Path(k + ".stl"), Path("models") / f"{k}.py"))
        if sum((temp / f).stat().st_size for f in files) > _MAX_ARTIFACTS:
            raise ValueError("本轮 CAD 产物超过 96 MiB")
        (folder / "models").mkdir(parents=True, exist_ok=True)
        for f in files:
            shutil.copyfile(temp / f, folder / f)
        return measurements


if __name__ == "__main__":
    try:
        _limit_resources()
        task = json.load(sys.stdin)
        sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
        if task.get("action")=="inspection":
            from zhizao.visual_input import worker
            result=worker(task)
        elif task.get("action")=="radial_fit":
            from zhizao.m1_radial import worker
            result=worker(task)
        elif task.get("action")=="fit_samples":
            from zhizao.m6_sample_shape import worker
            result=worker(task)
        elif task.get("action")=="drive_load":
            from zhizao.m6_drive_load import worker
            result=worker(task)
        elif task.get("action")=="candidate_fit":
            from zhizao.m2_candidate_fit import worker
            result=worker(task)
        elif task.get("action")=="reserve_solids":
            from zhizao.m1_reserve_solids import worker
            result=worker(task)
        elif task.get("action")=="support_solids":
            from zhizao.m1_support_solids import worker
            result=worker(task)
        else:
            result = _asset_model(task["code"]) if task.get("action") == "asset" else _generate(task)
        reply = json.dumps({"measurements": result}, allow_nan=False)
    except Exception as exc:
        reply = json.dumps({"error": f"{type(exc).__name__}: {str(exc)[:850]}"})
    Path("result.json").write_text(reply, encoding="utf-8")
