"""Industrial design checks from the delivered assembly, not from a rendered concept."""
from __future__ import annotations

import json
from pathlib import Path
import re

from .m5_form import number, rows, solid, validate_form
from .m5_views import AXES, SIZE


GUIDE = """外观、参考图、局部修改时，build 的 appearance 填 JSON 字符串，其余空串沿用。先按实际分件选择：
多件拼成的壳体、开口壳和活动分件优先用 {"intent":"轮廓、配色、分件与接口"}，按需加 mesh。分别在 mates、rules 和运动检查里声明真实配合、间隙和扫掠范围，不把多个壳件当成一个闭合壳。未指定单壳 shell 时，省略 inside、sections、gap、wall（包括零值）；part.code 中 form 的壁厚与此独立。
仅当存在可单独核验的壳件才按需用下面的字段，示意
{"intent":"轮廓、配色、分件和不确定项","shell":"case","inside":["board"],"gap":0.5,"wall":1.5,"sections":[4,10],"mesh":["case"],"mesh_tolerance":0.15}。
shell 指定单个壳件。inside 只列完全内置于闭合横截面的零件 ID，gap 为它们与壳的净距，wall 为各给定世界 Z 和内件中心的 XY 截面最小材料宽度，未闭合处不可断言通过。mesh 列需另交总装坐标 OBJ 的零件，mesh_tolerance 单位 mm。新增或删改约束应遵循用户要求。
有机外形可在 part.code 填 form: 后接 JSON，如 form:{"sections":[[0,0,0,42,32,3],[25,2,0,38,28,3],[42,3,0,32,24,2]],"wall":2,"floor":2}。每行 [局部z,中心x,y,全宽,全深,超椭圆指数2圆至4圆角方,可选扭角度]，2–14个严格升序截面。可替换成 rings:[[z,[[x,y],...]],...] 逆时针同序同数5–64点，不重复首点。周期样条平滑放样。wall 为水平缩进量，非实际最小法向壁厚，缺省实心，指定时顶部开口且 floor 为可选底厚。可加 ports:[[x,y,z,宽,深,高]] 开矩形窗口，bores:[["x"或"y"或"z",x,y,z,直径,长度]] 打孔，均为局部中心坐标。
front 从−Y看，右+X上+Z，side 从+X看，右+Y上+Z，top 右+X上+Y，back 右−X上+Z。单图不可确定深度、比例尺、遮挡和背面，请列假设与备选。外观偏好由用户确认，按实际检查结果报告。"""


def normalize(raw,parts,prior=None):
    """Only design intentions and bounded numbers come from the model.
    Uploaded paths, reference thresholds and operator locks are host inputs.
    """
    if raw is None or raw=="":
        raw=prior or {}
    if isinstance(raw,str):
        if len(raw)>8192:
            raise ValueError("外观约束过长")
        try:
            raw=json.loads(raw)
        except (RecursionError,ValueError):
            raise ValueError("appearance 需为有效 JSON 对象字符串") from None
    allowed={"intent","shell","inside","gap","wall","sections","mesh","mesh_tolerance"}
    if not isinstance(raw,dict) or raw.keys()-allowed:
        raise ValueError("appearance 仅支持 "+", ".join(sorted(allowed)))
    spec={**(prior or {}),**raw}
    ids={p["id"] for p in parts}
    mesh=[p["id"] for p in parts if str(p.get("code","")).startswith("form:")]
    if mesh and "mesh" not in spec:
        spec["mesh"]=mesh
    if not spec:
        return {}
    if not isinstance(spec.get("intent",""),str) or len(spec.get("intent",""))>1000:
        raise ValueError("外观要求请控制在 1000 字内")
    shell=spec.get("shell","")
    if not isinstance(shell,str) or shell and shell not in ids:
        raise ValueError("外壳必须对应本次总装中的零件 ID")
    for key in ("inside","mesh"):
        names=rows(spec.get(key,[]),0,16,key)
        if any(not isinstance(n,str) or n not in ids for n in names) or len(set(names))!=len(names):
            raise ValueError(f"外观 {key} 只能包含本次总装中不重复的零件 ID")
    if shell in spec.get("inside",[]):
        raise ValueError("外壳不能同时是自己的内件")
    if not shell and any(k in spec for k in ("gap","wall")) or not shell and (spec.get("inside") or spec.get("sections")):
        raise ValueError("appearance 中的 inside、sections、gap、wall 需要给出单个外壳 shell 的零件 ID。"
                         "分体开口壳不能按单壳断言包覆，请按真实约束改用分件配合与间隙检查。")
    if "gap" in spec and not spec.get("inside"):
        raise ValueError("净距 gap 需要指定内部件 inside")
    for key in ("gap","wall","mesh_tolerance"):
        if key in spec:
            number(spec[key],0 if key=="gap" else .001,1000,key)
    for v in rows(spec.get("sections",[]),0,10,"外观截面"):
        number(v,-100000,100000,"总装 Z")
    return spec


def _part_view(spec,ids):
    if not isinstance(spec,dict) or spec.get("view") not in AXES:
        raise ValueError("需指定 front、side、top 或 back 正投影视图")
    name=spec.get("part") or ""
    if name and name not in ids:
        raise ValueError("外观检查引用的零件已缺失，需重新确认")
    return spec["view"],name


def suggest(references,height=100,depth=None):
    """Recover envelope sections using only the reference(s). No geometry lookup.

    Orthographic silhouettes constrain lateral position and width but do not
    determine an unseen axis, cutouts, texture or the section exponent.
    """
    import numpy as np
    from .m5_views import _image
    number(height,1,4000,"示例高度")
    if depth is not None:
        number(depth,.2,4000,"假设深度")
    refs=rows(references or [],0,8,"参考图")
    by_view={}
    errors=[]
    for ref in refs:
        view=ref.get("view")
        if view not in ("front","side","back") or view in by_view:
            continue
        try:
            mask,_=_image(ref)
            ys,xs=np.nonzero(mask)
            scale=height/(ys.max()-ys.min()+1)
            middle=(xs.min()+xs.max())/2
            positions=[]
            for k in range(7):
                j=round(ys.max()-(ys.max()-ys.min())*k/6)
                # Very top and bottom rows can contain a single antialias
                # pixel. Use the median across an inward neighbourhood.
                neighbors=[]
                for y in range(max(0,j-2),min(SIZE,j+3)):
                    span=np.flatnonzero(mask[y])
                    if span.size:
                        neighbors.append([((span[0]+span[-1])*.5-middle)*scale,
                                          (span[-1]-span[0]+1)*scale])
                if not neighbors:
                    raise ValueError("主体在截面处断开，不宜自动拟合")
                c,w=np.median(neighbors,axis=0)
                positions.append([float(-c if view=="back" else c),max(.2,float(w))])
            by_view[view]=positions
        except (OSError,ValueError,KeyError):
            errors.append("部分轮廓无法可靠分离，应根据参考图重新判断。")
    front=by_view.get("front") or by_view.get("back")
    side=by_view.get("side")
    if not front:
        return {"unknown":["缺少可分离的正面或背面，无法自动拟合，需模型判断。",*errors]}
    width=max(w for x,w in front)
    if width>5000 or side and max(w for x,w in side)>5000:
        return {"unknown":["图像比例或给定尺度超出拟合范围。"]}
    assumptions=["正投影，按给定示例高度等比缩放，深度遮挡和凹槽仍未知。","截面指数和最大宽度之外的形状均为假设。"]
    if not side:
        assumptions.append("无可测侧视图，深度未确认，先按宽度变化试排。")
    if side:
        depths=[max(d for y,d in side)]
    elif depth:
        depths=[depth]
    else:
        depths=[.55*width,.85*width]
    choices=[]
    for d in depths:
        sections=[]
        for i,(x,w) in enumerate(front):
            y,dy=side[i] if side else (0,w*d/width)
            sections.append([round(xx,3) for xx in (height*i/6,x,y,w,max(.2,dy),2.5)])
        choices.append({"depth_mm":round(d,3),"sections":sections})
    return {"example_height_mm":height,"source_views":list(by_view),"alternatives":choices,
            "unknown":[*assumptions,*errors],"usage":"按真实尺寸同比缩放截面并结合内件调整，用于 form: 初始外形。"}


def _previous(folder,with_features=False):
    from .m1_store import _check
    from .m5_mesh import content,load
    _check(folder,directory=True)
    design=json.loads(content(folder/"design.json",2*1024*1024))
    parts={p["id"]:p for p in design["parts"]}
    shapes,meshes,hash_=load(folder,parts)
    features={}
    if with_features:
        import cadquery as cq
        from .m1_geometry import _cylinders
        features={name:{"cylinders":_cylinders(shape,cq)} for name,shape in shapes.items()}
    return meshes,parts,hash_,features


def _feature_lock(prior,parts,previous,current,targets):
    """Confirm analytic hole geometry in world space and freeform cut definitions.

    A silhouette alone cannot confirm a hidden bore. When no qualifying features
    can be measured, an explicit lock cannot be considered satisfied.
    """
    import math
    def holes(features,key):
        return [c for c in features.get(key,{}).get("cylinders",[]) if c["internal"]]

    def opening(part):
        code=part.get("code","")
        if not code.startswith("form:"):
            return None
        data=json.loads(code[5:])
        if not (data.get("ports") or data.get("bores")):
            return None
        return {"ports":sorted(data.get("ports",[])),"bores":sorted(data.get("bores",[])),
                "offset":part.get("offset",[0,0,0]),"rotation":part.get("rotation",[0,0,0])}

    def same(a,b):
        return (math.dist(a["center"],b["center"])<=.001
                and math.dist(a["direction"],b["direction"])<=1e-6
                and all(abs(a[k]-b[k])<=.001 for k in ("diameter","length")))

    changed=[]
    count=0
    for key in targets:
        before=holes(previous,key)
        after=holes(current,key)
        cut=opening(prior.get(key,{}))
        count+=len(before)+(len(cut["ports"])+len(cut["bores"]) if cut else 0)
        ok=cut==opening(parts.get(key,{}))
        for old in before:
            match=next((f for f in after if same(old,f)),None)
            if match is None:
                ok=False
                break
            after.remove(match)
        if not ok or after:
            changed.append(key)
    summary=("完整圆柱内壁按 STEP 的轴线、中心、直径、直段长度复核，尺寸容差 0.001 mm，方向向量差 ≤0.000001。"
             "自由外形开口复核切削参数及零件位姿，未证明贯通、插拔或接线可用。")
    if not count:
        summary="基线无可测完整圆柱内壁或自由外形开口，不能确认锁定。"+summary
    if changed:
        summary="接口发生变化："+", ".join(changed)+"。"+summary
    return {"kept":bool(count and not changed),"records":count,"changed":changed,"detail":summary}


def review(stage,design,measured,previous=None,references=None,locks=None,*,integrated=False,preservation=None):
    """Called from a resource-limited worker with host-owned paths and references."""
    refs=rows(references or [],0,8,"风格参考")
    locks=rows(locks or [],0,16,"外观锁定")
    parts={p["id"]:p for p in design["parts"]}
    spec=normalize(design.get("appearance"),design["parts"])
    if not any((spec,refs,locks,integrated,preservation)):
        return {"checks":[]}
    from .m5_mesh import load,write_obj
    from .m5_views import camera,silhouette,reference_check,save_mask,save_diff,lock_check,compare_masks
    from .m5_sections import inspect
    from .m1_store import _check
    import numpy as np
    if not 1<=len(parts)<=16 or any(not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]{0,47}",p) for p in parts):
        raise ValueError("外观检查的零件 ID 无效")
    root=Path(stage)
    _check(root,directory=True)
    (root/"appearance").mkdir(exist_ok=False)
    shapes,meshes,step_hash=load(root,parts)
    checks=[]
    def record(name,targets,status,value,unit,detail,*,criterion=None):
        checks.append({"id":f"appearance/{len(checks)+1}","name":name,"parts":sorted(targets),
                       "status":status,"value":value,"unit":unit,"detail":detail,
                       **({"criterion":criterion} if criterion is not None else {})})
    baselines={}
    def load_version(path):
        version=Path(path)
        if root.resolve()==version.resolve():
            raise ValueError("外观基线必须是独立的既有版本")
        if version not in baselines:
            baselines[version]=_previous(version,any(entry.get("features") for entry in locks))
        return baselines[version]
    baseline=load_version(previous) if previous is not None else None
    vertices=np.concatenate([v for v,_ in meshes.values()])
    union=np.concatenate([vertices,*[v for v,_ in baseline[0].values()]]) if baseline else vertices
    maps,views={},{}
    for view,(_,_,_,_,label,axes) in AXES.items():
        cam=camera(vertices,view)
        image=silhouette(meshes,view,cam)
        maps[view]=image
        entry={**cam,"label":label,"axes":axes,"pixels":[SIZE,SIZE],"image":save_mask(image,root,view)}
        if baseline:
            paired=camera(union,view)
            a=silhouette(baseline[0],view,paired)
            b=silhouette(meshes,view,paired)
            entry.update(diff=save_diff(a,b,root,view+"-diff"),diff_camera=paired,previous_iou=compare_masks(a,b)["iou"])
        views[view]=entry

    references=[]
    for index,ref in enumerate(refs):
        view,part=_part_view(ref,parts)
        mask=silhouette(meshes,view,views[view],part) if part else maps[view]
        item=reference_check(root,index,ref,mask)
        record(AXES[view][4]+"参考轮廓",[part] if part else parts,item["status"],item["iou"],"IoU",item["detail"],
               criterion={"image_sha256":item.get("image_sha256",ref.get("file","")[:64]),
                          "min_iou":item["min_iou"],"max_landmark":item["max_landmark_limit"]})
        references.append(item)
    confirmed=[]
    for index,lock in enumerate(locks):
        view,part=_part_view(lock,parts)
        source=load_version(lock["_baseline"]) if lock.get("_baseline") else baseline
        if not source:
            raise ValueError("没有已发布的基线几何，不能确认已锁定的外观")
        old,prior,old_hash,prior_features=source
        if part and part not in prior:
            raise ValueError("已锁定部件缺少可核对的上一版基线")
        if lock.get("base_sha256") and lock["base_sha256"]!=old_hash:
            raise ValueError("外观锁定基线摘要不符，请重新核对原图")
        old_vertices=np.concatenate([v for v,_ in old.values()])
        paired=camera(np.concatenate([vertices,old_vertices]),view)
        previous_cam=camera(old_vertices,view)
        a=silhouette(old,view,paired,part)
        b=silhouette(meshes,view,paired,part)
        item=lock_check(root,index,lock,a,b,previous_cam,paired)
        item["base_sha256"]=old_hash
        if "revision" in lock:
            item["revision"]=lock["revision"]
        item["target_sha256"]=step_hash
        targets=[part] if part else sorted(parts)
        if lock.get("color"):
            color_kept=(bool(part) or set(prior)==set(parts)) and all(
                k in prior and parts[k]["color"].lower()==prior[k]["color"].lower() for k in targets)
            item["color_kept"]=color_kept
            if not color_kept:
                item["status"]="fail"
                item["detail"]+="已锁定配色发生改变。"
        if lock.get("features"):
            feature_keys=[part] if part else sorted(set(prior)|set(parts))
            item["features"]=_feature_lock(prior,parts,prior_features,measured["parts"],feature_keys)
            item["detail"]+=item["features"]["detail"]
            if not item["features"]["kept"]:
                item["status"]="fail"
        record("保留"+AXES[view][4]+"轮廓",targets,item["status"],item["iou"],"IoU",item["detail"],
               criterion={"base_sha256":old_hash,"rect":item["rect"],"min_iou":item["min_iou"],
                          "max_landmark":item["max_landmark_limit"],"color":bool(lock.get("color")),
                          "features":bool(lock.get("features"))})
        confirmed.append(item)
    continuity=None
    if preservation:
        from . import m5_preservation
        original=load_version(preservation["_baseline"]) if preservation.get("_baseline") else None
        continuity=m5_preservation.review(preservation,original,parts,meshes,step_hash,record)
    planar=inspect(root,spec,shapes,measured,views["top"],record)
    geometry=[]
    for k in spec.get("mesh",[]):
        item=write_obj(root,parts[k],meshes[k],spec.get("mesh_tolerance",.15))
        record("曲面与制造网格对照",[k],item["status"],item["max_mm"],"mm",item["detail"],
               criterion={"tolerance_mm":float(spec.get("mesh_tolerance",.15))})
        geometry.append(item)
    unseen=[label for view,(*_,label,axes) in AXES.items() if view not in {r["view"] for r in refs}]
    from .m5_feedback import save
    feedback=save(root,meshes,design,step_hash)
    if not checks:
        record("外观确认",parts,"pending",None,"","已生成投影，未声明可量化的外观约束。风格和造型待确认。")
    if feedback["status"]!="available":
        record("彩色装配视图",parts,"pending",None,"",feedback["scope"])
    status="fail" if any(c["status"]=="fail" for c in checks) else "pending" if any(c["status"]=="pending" for c in checks) else "pass"
    report={"status":status,"source":"assembly.step","sha256":step_hash,"units":"mm","intent":spec.get("intent",""),
            "baseline_sha256":baseline[2] if baseline else None,"style_approval":"pending",
            "summary":f"由总装 STEP 生成四个正投影、{len(planar)} 个截面，比较 {len(refs)} 张参考图和 {len(locks)} 处锁定。",
            "scope":"实物风格由本人确认。剪影不验证遮挡、纹理、透视或内部尺寸。截图的比例尺和隐藏深度待核实。"
                    "截面壁厚仅为所切平面内内外边界间距，不代表全局法向厚度。装入、紧固、线束、运动和强度需另验。",
            "legend":"差异图中深绿为一致，橙色仅在基线或参考中，蓝色仅在当前版本，紫框标注锁定区域。截面图以黄色表示内件。",
            "authority":"接口与外形以毫米制 STEP 为准，OBJ 为同版 STL 在总装坐标下的派生网格。自由截面通过周期样条和曲面放样成体。",
            "unseen":unseen,"views":views,"references":references,"locks":confirmed,"sections":planar,
            "geometry":geometry,"checks":checks,"feedback":feedback}
    if continuity:
        report["preservation"]=continuity
        verdict={"pass":"受检可见件通过数字筛查","pending":"外观保留尚待复核","fail":"受检外观有变化"}
        report["summary"]+=f" 对照 r{continuity['revision']:03d}，{verdict[continuity['status']]}，风格仍待本人确认。"
        if count:=continuity.get("allowed_pixels"):
            report["summary"]+=f" 经确认，{continuity['aperture']['part']} 原有通孔后方的 {count} 个变化像素单列，不计入其余外观差异。"
    (root/"appearance.json").write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf-8")
    return report
