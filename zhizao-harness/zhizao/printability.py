"""Offline slicing of a single exported print part, with only a JSON report retained."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile


VERSION = "2.9.7"
RELEASE = "https://github.com/prusa3d/PrusaSlicer/releases/tag/version_" + VERSION
LICENSE = "https://github.com/prusa3d/PrusaSlicer/blob/version_" + VERSION + "/LICENSE"
WINDOWS_ARCHIVE_SHA256 = "5d4f395aeb6c344b300e0e1be37a0e1931622b642c3c3085eb19cdae211bc008"
MATERIALS = {"PETG": (240, 80, 1.27), "PLA": (210, 60, 1.24), "ABS": (250, 100, 1.04)}
WALL_ROLES = {"External perimeter", "Perimeter", "Overhang perimeter"}
OBJECT_ROLES = WALL_ROLES | {"Internal infill", "Solid infill", "Top solid infill",
                             "Bridge infill", "Gap fill", "Ironing"}
SUPPORT_ROLES = {"Support material", "Support material interface"}


def _executable(explicit):
    if explicit:
        return str(Path(explicit).resolve(strict=True))
    if os.name == "nt" and "LOCALAPPDATA" in os.environ:
        cached = Path(os.environ["LOCALAPPDATA"], "ZhizaoHarness", "slicer", VERSION,
                      "PrusaSlicer-"+VERSION, "prusa-slicer-console.exe")
        if cached.is_file():
            return str(cached)
    binary = shutil.which("prusa-slicer-console") or shutil.which("prusa-slicer")
    if binary:
        return binary
    raise FileNotFoundError(f"未找到 PrusaSlicer {VERSION}。可从 {RELEASE} 安装便携版，或提供可执行文件路径。")


def _run(executable, args, cwd, timeout):
    proc = subprocess.run([executable, *map(str,args)],cwd=cwd, capture_output=True, timeout=timeout)
    if proc.returncode:
        message = (proc.stderr or proc.stdout).decode("utf-8","replace")[-1000:]
        raise ValueError("PrusaSlicer 预检失败：" + message)
    return proc.stdout.decode("utf-8","replace")


def _profile(material):
    if material not in MATERIALS:
        raise ValueError("预检材料须为 " + " / ".join(MATERIALS))
    hot, bed, density = MATERIALS[material]
    return dict(layer_height=0.2, first_layer_height=0.2, nozzle_diameter=0.4, filament_diameter=1.75,
                perimeters=3, perimeter_generator="classic", extrusion_width=0.45, perimeter_extrusion_width=0.45,
                external_perimeter_extrusion_width=0.45, first_layer_extrusion_width=0.45, fill_density="15%",
                support_material=1, support_material_threshold=45, support_material_buildplate_only=0,
                bed_shape="0x0,200x0,200x200,0x200", max_print_height=200, skirts=0, brim_width=0,
                filament_type=material, temperature=hot, first_layer_temperature=hot, bed_temperature=bed,
                first_layer_bed_temperature=bed, filament_density=density, use_relative_e_distances=1,
                gcode_resolution=0.0125, binary_gcode=0)


def _overhang(stl, min_z):
    """Maximum downward-facing facet inclination from vertical, excluding the build plate."""
    with stl.open("rb") as stream:
        header = stream.read(84)
        if len(header)<84:
            return None
        n = struct.unpack_from("<I",header,80)[0]
        if stl.stat().st_size != 84+50*n:
            return None  # ASCII STL can still be sliced and reported by PrusaSlicer.
        max_angle = adverse_area = 0.
        for _ in range(n):
            values = struct.unpack("<12fH",stream.read(50))
            x,y,z = values[3:6]
            u,v,w = values[6]-x, values[7]-y, values[8]-z
            a,b,c = values[9]-x, values[10]-y, values[11]-z
            if max(z,values[8],values[11]) <= min_z+0.001:
                continue
            nx, ny, nz = v*c-w*b, w*a-u*c, u*b-v*a
            if nz >= 0:
                continue
            norm = math.sqrt(nx*nx+ny*ny+nz*nz)
            angle = math.degrees(math.asin(min(1.,-nz/norm)))
            max_angle = max(max_angle,angle)
            if angle > 45.0001:
                adverse_area += norm/2
        return dict(max_downward_degrees_from_vertical=round(max_angle,2),
                    facet_area_over_45_degrees_mm2=round(adverse_area,3))


def _split_mass(lengths, total_mm, total_g, settings):
    """Account for deposited filament only. Both independent rounded totals must agree."""
    if (not settings or not lengths or not lengths.keys() <= OBJECT_ROLES | SUPPORT_ROLES
            or any(type(v) not in (float,int) or not 0 < v <= 1e10
                   for v in (*lengths.values(), total_mm, total_g))):
        return None
    mm = sum(lengths.values())
    grams_per_mm = math.pi * (settings["filament_diameter"]/2)**2 * settings["filament_density"]/1000
    if abs(mm-total_mm) > .005001 or abs(mm*grams_per_mm-total_g) > .005001:
        return None
    obj = sum(v for k,v in lengths.items() if k in OBJECT_ROLES)
    if not obj:
        return None
    support = sum(v for k,v in lengths.items() if k in SUPPORT_ROLES)
    return dict(object_g=round(obj*grams_per_mm,8), support_g=round(support*grams_per_mm,8),
                reported_mm=total_mm, by_role_mm=dict(sorted(lengths.items())))


def extrusion_mass(stats, settings):
    """Validate the saved split against the same profile, role list and slicer totals."""
    raw = stats.get("extrusion_mass")
    if not isinstance(raw,dict):
        return None
    lengths = raw.get("by_role_mm")
    if (not isinstance(lengths,dict) or sorted(lengths)!=stats.get("extrusion_roles")
            or bool(lengths.keys() & SUPPORT_ROLES)!=bool(stats.get("support_layers"))):
        return None
    split = _split_mass(lengths,raw.get("reported_mm"),stats["estimates"].get("filament_g"),settings)
    if split and all(type(raw.get(k)) in (int,float) for k in ("object_g","support_g")) and split==raw:
        return split
    return None


def _statistics(toolpath, settings=None):
    # Read only local slicer-generated output. The file is discarded after extraction.
    with toolpath.open(encoding="utf-8",errors="replace") as f:
        layer_count=sum(1 for line in f if line.startswith(";LAYER_CHANGE"))
    if not layer_count:
        raise ValueError("切片器没有生成打印层")
    mid=(layer_count+1)//2
    moves, support_layers, object_layers, roles = [], set(), set(), set()
    z = sample_z = x = y = e = 0.
    layer = 0
    role = ""
    relative = False
    estimates = {}
    lengths = {}
    total_mm = None
    valid = True
    metric = absolute = False
    retracted = 0.
    with toolpath.open(encoding="utf-8",errors="replace") as f:
        for line in f:
            if line.startswith(";LAYER_CHANGE"):
                layer+=1
            elif line.startswith(";Z:"):
                z=float(line[3:])
                if layer==mid:
                    sample_z=z
            elif line.startswith(";TYPE:"):
                role=line[6:].strip()
            elif line.startswith("; filament used [mm] ="):
                if total_mm is not None:
                    valid = False
                total_mm = float(line.split("=",1)[1])
            elif line.startswith("; filament used [g] ="):
                if "filament_g" in estimates:
                    valid = False
                estimates["filament_g"]=float(line.split("=",1)[1])
            elif line.startswith("; estimated printing time (normal mode) ="):
                estimates["duration"]=line.split("=",1)[1].strip()
            elif not line.startswith(";"):
                words=line.partition(";")[0].split()
                if not words:
                    continue
                op=words[0]
                if op == "G21":
                    metric = True
                elif op == "G90":
                    absolute = True
                elif op in ("M82","M83"):
                    relative=op=="M83"
                elif op in ("G0","G1","G92"):
                    axes={s[0]:float(s[1:]) for s in words[1:] if s[0] in "XYE" and len(s)>1}
                    x2,y2=axes.get("X",x),axes.get("Y",y)
                    if op=="G92":
                        x,y,e=x2,y2,axes.get("E",e)
                        continue
                    e2=e+axes.get("E",0) if relative else axes.get("E",e)
                    # This profile emits G21, G90, M83, straight XY deposits and
                    # paired E-only retracts. Never treat unclassified material,
                    # primes, arcs or a wipe as the printed object.
                    if valid and "E" in axes:
                        extruded = axes["E"]
                        if not (metric and absolute and relative and math.isfinite(extruded)):
                            valid = False
                        elif x2==x and y2==y:
                            retracted -= extruded
                            if retracted < -1e-8:
                                valid = False
                        elif extruded > 0 and layer and abs(retracted)<1e-8 and "Z" not in line.partition(";")[0]:
                            lengths[role] = lengths.get(role,0.) + extruded
                        elif extruded:
                            valid = False
                    if e2-e>1e-8 and (x2!=x or y2!=y) and layer>0:
                        roles.add(role)
                        if role.lower().startswith("support"):
                            support_layers.add(layer)
                        elif role in WALL_ROLES or "infill" in role.lower() or role in {"Gap fill","Bridge infill","Ironing"}:
                            object_layers.add(layer)
                        if layer==mid and (role in WALL_ROLES or role=="Gap fill"):
                            moves.append((x,y,x2,y2,role))
                    x,y,e=x2,y2,e2
                elif op not in ("G28","M104","M106","M107","M109","M140","M190","M84"):
                    valid = False
    bands=[]
    probe=None
    if moves:
        ys=[y for _,y,_,_,_ in moves]+[y2 for _,_,_,y2,_ in moves]
        probe=(min(ys)+max(ys))/2
        hits=[]
        for x,y,x2,y2,role in moves:
            if (y<=probe<y2) or (y2<=probe<y):
                hits.append((x+(x2-x)*(probe-y)/(y2-y),role))
        for x,role in sorted(hits):
            if not bands or x-bands[-1]["last"]>0.7:
                bands.append(dict(first=x,last=x,paths=0,outer=0,gap_fill=0))
            band=bands[-1]
            band["last"]=x
            band["paths"]+=int(role in WALL_ROLES)
            band["outer"]+=int(role=="External perimeter")
            band["gap_fill"]+=int(role=="Gap fill")
        for band in bands:
            band["first"],band["last"]=round(band["first"],3),round(band["last"],3)
    result = dict(layer_count=layer_count,object_layers=len(object_layers),last_layer_z_mm=z,extrusion_roles=sorted(roles),support_layers=len(support_layers),
                layer_basis="layer_count 统计全部切片换层，object_layers 为有本体挤出的层，support_layers 为有支撑挤出的层；本体和支撑可以同层。",
                estimates=estimates, mid_layer_probe=dict(layer=mid,z_mm=sample_z,y_mm=round(probe,3) if probe is not None else None,
                bands=bands,description="在中间层的周界及填缝路径 Y 中点作水平截线，按相邻交点不超过 0.7 mm 分组。paths 为墙线交点数，outer 为其中外轮廓线交点数，gap_fill 为额外填缝交点数；仅代表这条截线。"))
    if settings:
        result["extrusion_accounting"] = 1
    if valid and (split:=_split_mass(lengths,total_mm,estimates.get("filament_g"),settings)):
        result["extrusion_mass"] = split
    return result


def preflight_stl(stl: Path, out: Path, *, material="PETG", executable=None):
    stl=Path(stl).resolve(strict=True)
    if stl.suffix.lower() != ".stl":
        raise ValueError("切片预检需要单个 STL 打印件")
    out=Path(out)
    engine=_executable(executable)
    settings=_profile(material)
    with tempfile.TemporaryDirectory(prefix="zhizao-slice-") as tmp:
        work=Path(tmp)
        config=["--datadir",work/"profile"]
        version=_run(engine,[*config,"--help"],work,15).splitlines()[0]
        if not re.search(r"PrusaSlicer-"+re.escape(VERSION)+r"(?:\s|$)",version):
            raise ValueError(f"切片预检要求 PrusaSlicer {VERSION}，检测到 {version}")
        ini=work/"slicing.ini"
        ini.write_text("\n".join(f"{k} = {v}" for k,v in settings.items())+"\n",encoding="utf-8")
        info=_run(engine,[*config,"--info",stl],work,30)
        fields=dict(line.strip().split(" = ",1) for line in info.splitlines() if " = " in line)
        size=[float(fields["size_"+k]) for k in "xyz"]
        if any(s<=0 or s>200.001 for s in size):
            raise ValueError("样件在导出方向超出本预检的 200 mm 立方打印范围")
        toolpath=work/"transient.gcode"
        _run(engine,[*config,"--load",ini,"--export-gcode","--output",toolpath,stl],work,120)
        sliced=_statistics(toolpath,settings)
        result=dict(engine="PrusaSlicer",version=VERSION,source=RELEASE,license=LICENSE,
                    windows_release_zip_sha256=WINDOWS_ARCHIVE_SHA256,
                    source_stl=stl.name,stl_sha256=hashlib.sha256(stl.read_bytes()).hexdigest(),settings=settings,
                    dimensions_mm=size,manifold=fields.get("manifold")=="yes",components=int(fields["number_of_parts"]),
                    facets=int(fields["number_of_facets"]),orientation="按 STL 导出方向，+Z 逐层成形，底部朝向热床。",
                    material_basis=f"{material} 为切片预检用的材料假设，实际丝材与牌号需由操作者核实。",
                    mesh_overhang=_overhang(stl,float(fields["min_z"])),slicing=sliced,
                    support_interpretation=("启用全模型自动支撑后未生成支撑挤出线，本组设置下无需拆内支撑。"
                        if not sliced["support_layers"] else "切片器生成了支撑挤出线；内腔可达性、拆除路径与工具空间需复核。"),
                    pending=["实际设备的挤出宽度、层间粘结、翘曲、内尺寸与配合松紧需试打印确认。"])
        if not result["manifold"]:
            result["pending"].append("切片器报告输入网格未闭合；复核修复后的几何与原设计后再试装。")
    out.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile("w",dir=out,encoding="utf-8",delete=False) as f:
        json.dump(result,f,ensure_ascii=False,indent=2)
        name=Path(f.name)
    try:
        os.replace(name,out/"print-preflight.json")
    finally:
        name.unlink(missing_ok=True)
    return result


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stl",type=Path)
    parser.add_argument("--out",type=Path,required=True)
    parser.add_argument("--material",choices=MATERIALS,default="PETG")
    parser.add_argument("--executable",type=Path)
    args=parser.parse_args()
    result=preflight_stl(args.stl,args.out,material=args.material,executable=args.executable)
    print(json.dumps(result,ensure_ascii=False,indent=2))
