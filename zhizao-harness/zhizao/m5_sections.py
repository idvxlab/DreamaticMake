"""Assembly-frame cuts, material thickness and internal packaging at selected heights."""
from __future__ import annotations

from .m5_views import camera, project, SIZE


def _draw(path,faces,components,cam):
    import numpy as np
    from PIL import Image,ImageDraw
    image=Image.new("RGB",(SIZE,SIZE),"#f7f9f9")
    draw=ImageDraw.Draw(image)
    def paint(wire,fill):
        points=wire.sample(.03)[0]
        if len(points)<3:
            points=wire.sample(64)[0]
        pts=project(np.array([p.toTuple() for p in points]),"top",cam)
        draw.polygon(pts.reshape(-1).tolist(),fill=fill,outline="#123c51")
    for group,color in ((faces,"#18666a"),(components,"#edb359")):
        for f in group:
            paint(f.outerWire(),color)
            for hole in f.innerWires():
                paint(hole,"#f7f9f9")
    image.save(path)


def _fit(faces,cavities):
    area=sum(f.Area() for f in faces)
    if area<=1e-8 or not cavities:
        return None
    overhang=0.
    for f in faces:
        # A component may contain several disconnected cross-sections.
        overhang+=min(max(0.,f.Area()-f.intersect(hole).Area()) for hole in cavities)
    return {"area_mm2":round(area,6),"outside_mm2":round(overhang,6),"contained":overhang<=1e-5}


def _span(shape):
    b=shape.BoundingBox()
    return [[round(v,5) for v in s] for s in ((b.xmin,b.xmax),(b.ymin,b.ymax))]


def _crossing(shape,z):
    import cadquery as cq
    return shape.intersect(cq.Face.makePlane(basePnt=(0,0,z),dir=(0,0,1))).Faces()


def _alternatives(components,cavities,gap):
    """Try translations on this cross-section without moving the candidate."""
    if len(cavities)!=1 or not components:
        return []
    import cadquery as cq
    centered=cq.Compound.makeCompound(components).BoundingBox().center
    center=cavities[0].BoundingBox().center
    delta=center-centered
    if delta.Length<.05:
        return []
    moved=[f.translate((delta.x,delta.y,0)) for f in components]
    outside=_fit(moved,cavities)
    if not outside:
        return []
    clearance=min(f.distance(cavities[0].outerWire()) for f in moved) if outside["contained"] else 0.
    return [{"move_mm":[round(delta.x,4),round(delta.y,4),0],"gap_mm":round(clearance,5),
             "fits_cut":bool(outside["contained"] and clearance+1e-6>=gap),
             "scope":"仅此截面中心试排，未修改设计，未核对其他内件和装入路径"}]


def inspect(root,spec,shapes,measured,cam,record):
    import cadquery as cq
    shell=spec.get("shell")
    if not shell:
        return []
    members=spec.get("inside",[])
    gap=spec.get("gap",0.)
    wall=spec.get("wall")
    shell_box=measured["parts"][shell]
    center=lambda box:(box["min"][2]+box["max"][2])/2
    planes=list(spec.get("sections",[]))
    for part in members:
        # Evaluate the actual BRep pair, including when the shell is open.
        data=next((p for p in measured["pairs"] if {p["a"],p["b"]}=={part,shell}),None)
        if data is None:
            raise ValueError("缺少壳体和内件的 STEP 净距")
        ok=data["overlap"]<1e-5 and data["clearance"]+1e-6>=gap
        detail=(f"{part} 与 {shell} 的 STEP 实体重叠 {data['overlap']:.6g} mm³，不能视为零间隙接触。"
                if data["overlap"]>=1e-5 else
                f"{part} 与 {shell} 的 STEP 最小净距为 {data['clearance']:.5g} mm，要求 ≥{gap:g} mm。")
        record("内件与外壳净距",[shell,part],"pass" if ok else "fail",data["clearance"],"mm",
               detail
               +("" if ok else "请调整布局、放宽对应截面或更换部件后再验证。"),
               criterion={"shell":shell,"gap_mm":float(gap)})
        if not any(abs(z-center(measured["parts"][part]))<1e-5 for z in planes):
            planes.append(center(measured["parts"][part]))
    if not planes:
        planes.append(center(shell_box))
    cuts=[]
    evidence={k:[] for k in members}
    for idx,z in enumerate(sorted(set(planes))):
        faces=_crossing(shapes[shell],z)
        cavities=[cq.Face.makeFromWires(wire) for f in faces for wire in f.innerWires()]
        # Measure across each cavity-to-outside span and cavity-to-cavity spans.
        distances=[]
        for f in faces:
            holes=f.innerWires()
            for i,opening in enumerate(holes):
                distances.extend(opening.distance(b) for b in [f.outerWire(),*holes[:i]])
        thickness=min(distances,default=None)
        item={"z_mm":z,"image":f"appearance/cut-{idx}.png",
              "wall_mm":round(thickness,7) if thickness is not None else None,
              "cavities":[_span(face) for face in cavities],"members":{}}
        if wall is not None:
            ok=thickness is not None and thickness+1e-6>=wall
            detail=(f"Z={z:g} mm 截面中内外边界及孔间最小距离 {thickness:.5g} mm，要求 ≥{wall:g} mm。"
                    if thickness is not None else f"Z={z:g} mm 未得到闭合内腔，不能证明壁厚满足 {wall:g} mm。")
            record("截面壁厚",[shell],"pass" if ok else "fail",item["wall_mm"],"mm",detail,
                   criterion={"z_mm":float(z),"wall_mm":float(wall)})
        drawing=[]
        for part in members:
            b=measured["parts"][part]
            if not b["min"][2]+1e-6<z<b["max"][2]-1e-6:
                continue
            sections=_crossing(shapes[part],z)
            drawing.extend(sections)
            if not sections:
                continue
            placement=_fit(sections,cavities)
            if placement is not None:
                placement["alternatives"]=_alternatives(sections,cavities,gap)
                evidence[part].append(placement["contained"])
            item["members"][part]=placement
        _draw(root/item["image"],faces,drawing,cam)
        cuts.append(item)
    for part,rows in evidence.items():
        b=measured["parts"][part]
        inside_z=(b["min"][2]>=shell_box["min"][2]-1e-5 and b["max"][2]<=shell_box["max"][2]+1e-5)
        ok=bool(rows and all(rows) and inside_z)
        record("内件截面试排",[shell,part],"pass" if ok else "fail",sum(rows),"处",
               f"{part} 的 {len(rows)} 个可测切面中，有 {sum(rows)} 个处于闭合内腔。"
               +("高度在壳体范围内。" if inside_z else "高度越出壳体。")
               +("仅代表采样截面和高度。" if ok else "请核对开口、试排截面、零件位置与外壳宽深。"),
               criterion={"shell":shell,"sections_mm":sorted(map(float,spec.get("sections",[])))})
    return cuts
