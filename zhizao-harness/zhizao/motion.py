"""Single world-coordinate revolute joint, with geometric interval certificates."""
import json
import math
from itertools import product
from pathlib import Path


def moving_group(joint, parts):
    parents = {p["id"]:p.get("parent") for p in parts}
    fixed, moving = joint["fixed"], joint["moving"]
    if fixed not in parents or moving not in parents:
        raise ValueError("旋转关节的 fixed 和 moving 须为已建模零件 ID")
    if math.hypot(*joint["axis"]) < 1e-8:
        raise ValueError("转轴方向不能为零向量")
    low, high = joint["min_deg"], joint["max_deg"]
    if not low <= 0 <= high or not .1 <= high-low <= 360:
        raise ValueError("转角范围须包含装配零位 0°，跨度须在 0.1–360° 内")
    group = set()
    for key in parents:
        node = key
        while node is not None:
            if node == moving:
                group.add(key)
                break
            node = parents[node]
    if fixed in group:
        raise ValueError("固定件不能属于旋转件或其后代")
    return group


def _angles(low,high):
    def leg(end):
        n=math.ceil(abs(end)/10)
        return [end*i/n for i in range(1,n+1)]
    return list(reversed(leg(low))) + [0.] + leg(high)


def _envelope(shape, origin, axis):
    import cadquery as cq
    b=shape.BoundingBox()
    points=[cq.Vector(pt)-origin for pt in product((b.xmin,b.xmax),(b.ymin,b.ymax),(b.zmin,b.zmax))]
    projections=[pt.dot(axis) for pt in points]
    return min(projections),max(projections),max(pt.cross(axis).Length for pt in points)


def _coaxial_cylinder(shape,origin,axis):
    """An actual round pin on the joint axis is invariant under rotation about that axis."""
    import cadquery as cq
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    faces=shape.Faces()
    if sorted(f.geomType() for f in faces)!=["CYLINDER","PLANE","PLANE"]:
        return False
    for f in faces:
        if f.geomType()=="PLANE":
            if f.normalAt().cross(axis).Length>1e-11:
                return False
        else:
            cylinder=BRepAdaptor_Surface(f.wrapped).Cylinder().Axis()
            d,p=cylinder.Direction(),cylinder.Location()
            if (cq.Vector(d.X(),d.Y(),d.Z()).cross(axis).Length>1e-11 or
                    (cq.Vector(p.X(),p.Y(),p.Z())-origin).cross(axis).Length>1e-9):
                return False
    return True


def assess(joint,parts,out):
    import cadquery as cq
    from .cad import check,pending
    from .recipe import _intersection
    origin=cq.Vector(joint["origin"])
    axis=cq.Vector(joint["axis"]).normalized()
    angles=_angles(joint["min_deg"],joint["max_deg"])
    fixed=[p for p in parts if not p.moving]
    moving=[p for p in parts if p.moving]
    extents={p.id:_envelope(p.shape,origin,axis) for p in parts}
    invariant={p.id:_coaxial_cylinder(p.shape,origin,axis) for p in parts}
    details,checks=[],[]
    for mover in moving:
        lo,hi,radius=extents[mover.id]
        poses={}
        for stationary in fixed:
            a,b,_=extents[stationary.id]
            label=f"{mover.id} / {stationary.id}"
            scalar=max(a-hi,lo-b)
            rec=dict(moving=mover.id,fixed=stationary.id)
            if scalar>=0:
                rec.update(method="axial_projection",lower_bound_mm=scalar)
                basis="两实体沿转轴的投影区间分离；旋转保持轴向坐标，所给值为全程间距下界。"
            elif invariant[stationary.id] or invariant[mover.id]:
                volume=_intersection(mover.shape,stationary.shape)
                rec.update(method="coaxial_cylinder",lower_bound_mm=mover.shape.distance(stationary.shape),
                           collision_mm3=volume)
                basis="同轴完整圆柱绕该轴旋转后几何不变，零位距离适用于整个转角范围。"
            else:
                readings=[]
                for angle in angles:
                    if angle not in poses:
                        poses[angle]=mover.shape.rotate(origin,origin+axis,angle) if angle else mover.shape
                    pose=poses[angle]
                    d=pose.distance(stationary.shape)
                    volume=_intersection(pose,stationary.shape) if d<1e-6 else 0.
                    readings.append(dict(angle_deg=angle,gap_mm=d,overlap_mm3=volume))
                    if volume>1e-6:
                        rec.update(method="sampled_collision",collision_mm3=volume,angle_deg=angle)
                        break
                rec["samples"]=readings
                if "method" not in rec:
                    # All points move at most this chord distance from the nearer sampled pose.
                    bound=min(min(x["gap_mm"],y["gap_mm"])-2*radius*math.sin(math.radians(y["angle_deg"]-x["angle_deg"])/4)
                              for x,y in zip(readings,readings[1:]))
                    rec.update(method="chord_bound" if bound>1e-6 else "sampled_only",
                               sampled_min_mm=min(x["gap_mm"] for x in readings),radius_bound_mm=radius)
                    if bound>1e-6:
                        rec["lower_bound_mm"]=bound
                basis=f"{len(readings)} 个实际 BRep 位姿；最大角间隔 10°。"
                if rec["method"]=="chord_bound":
                    basis+="各相邻实测距离扣除任一点至最近采样姿态的最大弦长位移，所得下界仍为正。"
            if not (mover.printable and stationary.printable):
                basis+=" 涉及的采购件以当前 CAD 包络为准。"
            if rec.get("collision_mm3",0)>1e-6:
                at=rec.get("angle_deg",0)
                info=f"{basis} {at:g}° 检出正体积相交。"
                if mover.printable and stationary.printable:
                    checks.append(check("转角干涉 "+label,False,round(rec["collision_mm3"],5),"mm³",info))
                else:
                    checks.append(pending("转角采购包络干涉 "+label,info))
            elif rec["method"]=="sampled_only":
                checks.append(check("离散转角位姿 "+label,True,len(readings),"个",basis))
                checks.append(pending("相邻转角间净空 "+label,"已测姿态间仍存在未经证明的区间。"))
            else:
                distance=max(0.,rec["lower_bound_mm"])
                # Display kernel measurements to precision; round conservative bounds down.
                mm=round(distance,4) if rec["method"]=="coaxial_cylinder" else math.floor(distance*10000)/10000
                checks.append(check("连续转角几何间距 "+label,True,mm,"mm",basis))
            details.append(rec)
    checks.append(pending("旋转机构实物验收","验证实际紧固和轴向防脱、游隙、摩擦、受力、扭矩及外部线束。"))
    evidence=dict(joint=joint,angle_convention="在装配零位上绕总装坐标轴按右手定则旋转，单位为度。",
                  fixed_ids=[p.id for p in fixed],moving_ids=[p.id for p in moving],sample_grid_deg=angles,pairs=details)
    out=Path(out)
    out.mkdir(parents=True,exist_ok=True)
    (out/"joint-motion.json").write_text(json.dumps(evidence,ensure_ascii=False,indent=2),encoding="utf-8")
    return checks
