"""Read the candidate STL, rotate to the requested build direction and slice that exact mesh."""
from __future__ import annotations

from hashlib import sha256
import json
import subprocess
import struct
import time

from . import materials, printability
from .m6_types import check, file_hash, ident, label, num, obj, seq


def _orient(source, target, up):
    """Right-handed axis permutations with no scaling or winding change."""
    import numpy as np
    if source.is_symlink() or not source.is_file() or source.stat().st_size>50000084:
        raise ValueError("打印件需要本次 CAD 导出的本地 STL，最多一百万个面")
    data = source.read_bytes()
    count = struct.unpack_from("<I",data,80)[0] if len(data)>=84 else 0
    if not count or len(data)!=84+count*50:
        raise ValueError("打印件需要有效的二进制 STL")
    dtype = np.dtype([("normal","<f4",(3,)),("triangle","<f4",(3,3)),("attribute","<u2")])
    mesh = np.frombuffer(data, dtype=dtype, count=count, offset=84)
    if not all(np.isfinite(mesh[n]).all() for n in ("triangle","normal")):
        raise ValueError("STL 存在无效坐标")
    axis = "XYZ".index(up[1])
    order = [(axis+1)%3,(axis+2)%3,axis]
    signs = [1,1,1] if up[0]=="+" else [1,-1,-1]
    if up!="+Z":
        mesh = mesh.copy()
        for key in ("triangle","normal"):
            mesh[key] = mesh[key][...,order]*signs
        binary = data[:84]+mesh.tobytes()
    else:
        binary=data
    target.write_bytes(binary)
    return mesh["triangle"], {"source_stl":source.name,"source_sha256":sha256(data).hexdigest(),
                             "stl_sha256":sha256(binary).hexdigest(),"axis_order":order,"axis_sign":signs}


def _wall_sample(poly):
    """Estimate chords between opposed axis-normal patches. Ignore oblique edges.

    Use oriented ray crossings, not just the bounding box. Only count entry -> exit
    spans and skip shared edges and rays whose winding is inconsistent.
    """
    import numpy as np
    if len(poly)>200000:
        return {"rays":0,"spans":0,"minimum_mm":None,"reason":"网格超过截线预检上限"}
    samples = 15 if len(poly)<15000 else 7 if len(poly)<60000 else 4
    t=poly.astype(float)
    a,b,c=t[:,0,:],t[:,1,:],t[:,2,:]
    b,c=b-a,c-a
    normals = np.cross(b,c)
    norm=np.linalg.norm(normals,axis=1)
    points=t.reshape(-1,3)
    lower,upper=points.min(axis=0),points.max(axis=0)
    best,spans,rays,used=None,0,0,0
    for k in range(3):
        i,j = (k+1)%3,(k+2)%3
        keep=np.abs(normals[:,k])>1e-9
        start,du,dv=a[keep],b[keep],c[keep]
        det=normals[keep,k]
        face=det/norm[keep]
        for ix in range(samples):
            u=lower[i]+(upper[i]-lower[i])*(ix+.372)/samples
            dx=u-start[:,i]
            for iy in range(samples):
                v=lower[j]+(upper[j]-lower[j])*(iy+.631)/samples
                dy=v-start[:,j]
                rays+=1
                s=(dx*dv[:,j]-dy*dv[:,i])/det
                f=(dy*du[:,i]-dx*du[:,j])/det
                hit=np.flatnonzero((s>=-1e-9)&(f>=-1e-9)&(s+f<=1+1e-9))
                if not len(hit) or len(hit)%2:
                    continue
                z=start[hit,k]+s[hit]*du[hit,k]+f[hit]*dv[hit,k]
                order=np.argsort(z)
                depth=z[order]
                facing=face[hit[order]]
                if (np.any(np.diff(depth)<1e-6) or np.any(facing[::2]>=0)
                        or np.any(facing[1::2]<=0)):
                    continue
                used+=1
                for q in range(0,len(order),2):
                    if facing[q]>-0.999999 or facing[q+1]<0.999999:
                        continue
                    spans+=1
                    val=float(depth[q+1]-depth[q])
                    if best is None or val<best[0]:
                        best=(val,"XYZ"[k],float(u),float(v))
    return {"rays":rays,"usable_rays":used,"spans":spans,
            "minimum_mm":round(best[0],6) if best else None,
            "ray_axis_uv":list(best[1:]) if best else None,
            "scope":"三轴均匀截线，只统计相对且近似垂直于轴的成对面。非全域最小壁厚。"}


def _inspect(row,mesh,measure,checks):
    import numpy as np
    pid=row["part"]
    dimensions=[float(v) for v in np.ptp(mesh.reshape(-1,3),axis=0)]
    if min(dimensions)<=0:
        raise ValueError(f"{pid} STL 没有三维体积")
    valid = max(dimensions)<=200.001
    check(checks, f"bed/{pid}",f"{pid} 预检成形尺寸",valid,
          row["up"]+" 朝上时尺寸 "+" × ".join(f"{s:.3f}" for s in dimensions)+" mm，预检使用 200 mm 立方成形范围。"
          +("" if valid else "请分件或换用更大设备并重新验算。"),[pid],max(dimensions),"mm")
    row["dimensions_mm"]=dimensions
    # The STEP is in assembly coordinates and the STL in local coordinates.
    # An oriented volume is independent of any intervening rigid transforms.
    origin=mesh[0,0].astype(float)
    volume=0.
    for offset in range(0,len(mesh),16384):
        t=mesh[offset:offset+16384].astype(float)-origin
        volume+=float(np.einsum("ij,ij->", t[:,0], np.cross(t[:,1], t[:,2])))/6
    reference=measure.get("volume")
    same=None if reference is None else volume>0 and abs(reference-volume)<=max(1e-6,reference*0.03)
    row.update(stl_signed_volume_mm3=volume,step_volume_mm3=reference)
    check(checks, f"mesh/{pid}",f"{pid} 网格与总装 STEP 体积",same,
          (f"STL 有向体积 {volume:.4f} mm³，STEP 读回 {reference:.4f} mm³，按 3% 粗筛。"
           "仅检查体积量级和网格方向，等体积不能证明两个模型完全相同。" if reference is not None
           else "缺少该零件的 STEP 体积，请重新导出并读回。"), [pid],volume,"mm³")
    row["wall_sample"]=_wall_sample(mesh)
    wall=row["wall_sample"]["minimum_mm"]
    required = row.get("min_wall_mm")
    caution = wall is not None and wall < 2*printability._profile(row["material"])["extrusion_width"]-1e-5
    status = (None if wall is None or required is None else wall>=required-1e-5)
    why = f"已采样的平行面最小弦长 {wall:g} mm。" if wall is not None else "没有可靠的平行面对。"
    if required is not None:
        why+=f"要求至少 {required:g} mm。"
    if caution:
        why+="该处小于两倍挤出线宽，请检查薄壁在切片中的保留情况。"
    check(checks,f"wall/{pid}",f"{pid} 薄壁抽检",status,why+"不覆盖所有斜面、曲面和细小特征。",[pid],wall,"mm")
    holes=[h["diameter"] for h in measure.get("cylinders",[]) if h["internal"]]
    row["hole_candidates_mm"]=holes
    if holes or "min_hole_mm" in row:
        hole=min(holes) if holes else None
        limit=row.get("min_hole_mm")
        status=None if hole is None or limit is None else hole>=limit-1e-5
        why=f"总装 STEP 有 {len(holes)} 个完整内圆柱面。"
        if limit is not None:
            why+=f"指定最小直径 {limit:g} mm。"
        check(checks,f"holes/{pid}",f"{pid} 孔径筛查",status,why+"不证明孔贯通，打印收缩和插配需试印。",
              [pid],hole,"mm")
    return valid and same is not False


def _material(row,checks):
    pid=row["part"]
    temperature=row.get("ambient_c")
    limit=row.get("max_service_c")
    grade=row.get("grade")
    why="未提供最高环境温度和材料连续使用温度的完整对照。"
    tested=None
    if limit is not None and temperature is not None:
        tested=temperature<=limit
        why=f"按申报环境 {temperature:g} ℃ 与申报连续使用上限 {limit:g} ℃ 比较。"
    if grade and grade.casefold()==materials.PETG["grade"].casefold():
        if row["material"]!="PETG":
            raise ValueError(f"{pid} 牌号和切片材料不一致")
        row["material_reference"]=dict(materials.PETG)
        why+="该牌号资料中的热变形温度不作为持续使用上限。"
    check(checks,f"heat/{pid}",f"{pid} 温度条件",tested,why+"尚需核对具体牌号、热源和温升。",[pid],temperature,"℃")
    if "load_n" in row and "area_mm2" in row:
        stress=row["load_n"]/row["area_mm2"]
        row["nominal_stress_mpa"]=stress
        allowed=row.get("allow_mpa")
        check(checks, f"stress/{pid}",f"{pid} 轴向均布应力估算",None if allowed is None else stress<=allowed,
              f"按声明载荷 {row['load_n']:g} N 和截面 {row['area_mm2']:g} mm² 算得 {stress:g} MPa。"
              +("未提供对应方向的许用值。" if allowed is None else f"声明许用值 {allowed:g} MPa。")
              +"不含弯曲、冲击、疲劳和应力集中。",[pid],stress,"MPa")
    load = f"按申报载荷 {row['load_n']:g} N" if "load_n" in row else "先明确载荷，再"
    check(checks,f"trial/{pid}",f"{pid} 打印和载荷试验",None,
          f"{load}在 {row['up']} 成形方向上核对层间受力，试印后测关键配合并按最不利工况加载。",[pid])


def _profile_check(row,settings,checks):
    key=row["part"]
    row["process"]={k:settings[k] for k in ("temperature","bed_temperature","layer_height",
                                            "nozzle_diameter","fill_density","perimeters")}
    limits=row.get("material_reference",{}).get("process_window_c")
    valid=None
    note=f"试切采用喷嘴 {settings['temperature']} ℃、热床 {settings['bed_temperature']} ℃。"
    if limits:
        valid=all(limits[where][0]<=settings[k]<=limits[where][1] for where,k in (
            ("nozzle","temperature"),("bed","bed_temperature"),
            ("nozzle","first_layer_temperature"),("bed","first_layer_bed_temperature")))
        note+=f"与 {row['grade']} 数据表的喷嘴、热床范围比较，不推断层间强度。"
    else:
        note+="未核实具体丝材的加工温度范围。请按牌号和设备重新校准。"
    check(checks,"process/"+key,f"{key} 牌号与试切温度",valid,note,[key])


def build(stage, raw, report, checks, files):
    """Returns compact data. Evidence files keep complete settings and toolpath estimates."""
    parts = {part["id"]:part for part in report["design"]["parts"]}
    output = {}
    start=time.monotonic()
    for item in seq(raw,16,"打印件",1):
        obj(item, "part material up ambient_c load_n grade max_service_c area_mm2 allow_mpa "
                  "min_wall_mm min_hole_mm basis filament_color", "打印件")
        key=ident(item.get("part"))
        measures=report["measurements"]["parts"]
        if key not in parts or key not in measures or key.casefold() in {p.casefold() for p in output}:
            raise ValueError(f"{key} 打印件 ID 重复或未在总装 STEP 中读到")
        if parts[key].get("code","").startswith("asset:") or any(
                p.get("part")==key for p in report["design"]["systems"].get("components",[])):
            raise ValueError(f"{key} 是外部组件或电气模块，不得把参考模型当作自制打印件")
        if item.get("material") not in tuple(printability.MATERIALS):
            raise ValueError(f"{key} 请选择 PLA、PETG 或 ABS 预检配置")
        up=item.get("up","+Z")
        if up not in ("+Z","-Z","+X","-X","+Y","-Y"):
            raise ValueError("打印方向应为 +Z、-Z、+X、-X、+Y、-Y")
        row=output[key]={**item,"up":up}
        if "filament_color" in row:
            from .m6_filament import color_label
            row["filament_color"]=color_label(row["filament_color"])
        for field in ("ambient_c","max_service_c","load_n","area_mm2","allow_mpa","min_wall_mm","min_hole_mm"):
            if field in row:
                if field.endswith("_c"):
                    num(row[field],field,-273.15,600)
                else:
                    num(row[field],field,0 if field=="load_n" else 1e-8)
        for field in ("grade","basis"):
            if field in row:
                label(row[field],220)
        row.setdefault("basis","设计假设，未实测")
        _material(row,checks)
        output_dir=stage/"print"/key
        output_dir.mkdir(parents=True, exist_ok=True)
        source=stage/(key+".stl")
        target=output_dir/"print.stl"
        mesh,manifest=_orient(source,target,up)
        row.update(manifest)
        row["print_stl"]=target.relative_to(stage).as_posix()
        files.append(row["print_stl"])
        if not _inspect(row,mesh,measures[key],checks):
            row["slice_status"]="skipped"
            continue
        try:
            if time.monotonic()-start>90:
                raise TimeoutError
            data=printability.preflight_stl(target,output_dir,material=row["material"])
        except (OSError, ValueError, subprocess.SubprocessError, KeyError, IndexError, UnicodeError) as exc:
            row["slice_status"]="pending"
            check(checks,"slice/"+key,f"{key} 真实 STL 切片",None,
                  f"未获取有效切片结果（{type(exc).__name__}），请核对安装的 PrusaSlicer 版本、设备范围及网格。",[key])
            continue
        preflight=output_dir/"print-preflight.json"
        if (row["source_sha256"]!=file_hash(source) or row["stl_sha256"]!=file_hash(target)
                or data.get("stl_sha256")!=row["stl_sha256"] or data.get("source_stl")!=target.name
                or data.get("settings")!=printability._profile(row["material"])
                or not preflight.is_file() or data!=json.loads(preflight.read_bytes())):
            raise ValueError(f"{key} 切片输入、材料、设置、回执或网格摘要不一致")
        _profile_check(row,data["settings"],checks)
        row["report"]=preflight.relative_to(stage).as_posix()
        files.append(row["report"])
        row["report_sha256"]=file_hash(preflight)
        stats=data["slicing"]
        est=stats["estimates"]
        row.update(engine=data["engine"],version=data["version"],estimates=est,
                   object_layers=stats["object_layers"],support_layers=stats["support_layers"],
                   mesh_overhang=data["mesh_overhang"],manifold=data["manifold"])
        if split:=printability.extrusion_mass(stats,data["settings"]):
            row["extrusion_mass"]=split
        ok=bool(data["manifold"] and stats["object_layers"] and est.get("filament_g") and est.get("duration"))
        row["slice_status"]="pass" if ok else "pending"
        check(checks,"slice/"+key,f"{key} 实际切片估算",True if ok else None,
              f"{row['material']}，局部 {up} 朝上。{stats['object_layers']} 层本体，{stats['support_layers']} 层支撑。"
              f"耗材 {est.get('filament_g','未知')} g，时间 {est.get('duration','未知')}。"
              +(data["support_interpretation"] if ok else "未确认网格、层数或完整估算。"),[key],est.get("filament_g"),"g")
    return output
