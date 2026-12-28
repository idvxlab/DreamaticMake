"""Piecewise ruled, parallel-section lofts in the recipe part's local coordinates."""
from math import sqrt


def validate(part):
    sections = part.get("sections")
    if not sections:
        raise ValueError(f"{part['id']} 放样需要独立定义截面 sections")
    width, height, length = part["size"]
    if sections[0]["z"] != 0 or sections[-1]["z"] != length:
        raise ValueError("放样首截面须为 Z=0，末截面须等于 size[2]")
    wall = part.get("wall", 0)
    last_z = None
    for s in sections:
        if last_z is not None and s["z"] - last_z < 0.1:
            raise ValueError("放样截面须按 Z 顺序排列且间距至少 0.1 mm")
        last_z = s["z"]
        a,b = s["width"],s["height"]
        x,y = s["center"]
        if x-a/2 < -1e-7 or y-b/2 < -1e-7 or x+a/2 > width+1e-7 or y+b/2 > height+1e-7:
            raise ValueError("放样截面超出局部 size 包络")
        if min(a,b) - 2*wall < 0.1:
            raise ValueError("内缩后截面没有足够的有效内腔")
        if s["profile"] == "circle" and abs(a-b)>1e-7:
            raise ValueError("圆形截面的宽高须相同")
        if s["profile"] == "rounded_rect":
            r = s.get("radius", 0)
            if r-wall < 0.05 or min(a,b)/2-r < 0.05:
                raise ValueError("圆角矩形的圆角半径须大于内缩量，且小于短边的一半")
        elif "radius" in s:
            raise ValueError("只有圆角矩形截面接收 radius")
    if "flange" in part:
        f=part["flange"]
        x,y=sections[0]["center"]
        a,b=f["width"],f["height"]
        if (min(a,b)/2-f["radius"] < 0.05 or f["thickness"] >= length or
                x-a/2 < -1e-7 or y-b/2 < -1e-7 or x+a/2 > width+1e-7 or y+b/2 > height+1e-7):
            raise ValueError("法兰半径、厚度或外廓超出放样的有效尺寸")
        if a < sections[0]["width"] or b < sections[0]["height"]:
            raise ValueError("法兰宽高须包住入口截面的宽高")


def contour(section, inset=0):
    import cadquery as cq
    cx,cy=section["center"]
    z=section["z"]
    a,b=section["width"]/2-inset,section["height"]/2-inset
    if section["profile"] == "rounded_rect":
        r=section["radius"]-inset
        # Four straight sides alternate with four exact quarter-circles. All wires start on the right.
        ends=[(a,-b+r),(a,b-r),(a-r,b),(-a+r,b),(-a,b-r),(-a,-b+r),(-a+r,-b),(a-r,-b)]
        k=r/sqrt(2)
        mids=[(a-r+k,b-r+k),(-a+r-k,b-r+k),(-a+r-k,-b+r-k),(a-r+k,-b+r-k)]
        def point(pt):
            return cq.Vector(cx+pt[0],cy+pt[1],z)
        edges=[]
        for i,start in enumerate(ends):
            end=ends[(i+1)%8]
            if i%2:
                edges.append(cq.Edge.makeThreePointArc(point(start),point(mids[i//2]),point(end)))
            else:
                edges.append(cq.Edge.makeLine(point(start),point(end)))
    else:
        edges=[]
        for index in range(8):
            start = index*45-22.5
            if abs(a-b)<1e-9:
                edge=cq.Edge.makeCircle(a,(cx,cy,z),angle1=start,angle2=start+45)
            else:
                edge=cq.Edge.makeEllipse(a,b,(cx,cy,z),angle1=start,angle2=start+45)
            edges.append(edge)
    return cq.Wire.assembleEdges(edges)


def _body(sections,inset):
    import cadquery as cq
    from OCP.BRepOffsetAPI import BRepOffsetAPI_ThruSections
    builder=BRepOffsetAPI_ThruSections(True, True)
    # Each contour has eight ordered, non-degenerate edges with matching compass sectors.
    builder.CheckCompatibility(False)
    for s in sections:
        builder.AddWire(contour(s,inset).wrapped)
    builder.Build()
    if not builder.IsDone():
        raise ValueError("Open CASCADE 无法完成放样，请复核相邻截面的尺寸和偏心")
    return _single(cq.Shape.cast(builder.Shape()))


def _single(shape):
    solids=shape.Solids()
    if len(solids)!=1 or not shape.isValid() or solids[0].Volume()<1e-6:
        raise ValueError("放样须生成一个有效且连续的正体积实体")
    return solids[0]


def _side_faces(shape):
    import cadquery as cq
    return cq.Compound.makeCompound([f for f in shape.Faces() if f.BoundingBox().zlen>1e-5])


def solid(part):
    import cadquery as cq
    sections=part["sections"]
    outer=_body(sections,0)
    body=outer
    if "flange" in part:
        flange=part["flange"]
        wire=contour(dict(**flange,profile="rounded_rect",center=sections[0]["center"],z=0))
        # Keep the inlet wholly within the flange even near its rounded corners.
        inlet=cq.Face.makeFromWires(contour(sections[0]))
        if inlet.cut(cq.Face.makeFromWires(wire)).Area()>1e-5:
            raise ValueError("法兰圆角切入入口截面，请增大法兰或减小圆角")
        plate=cq.Solid.extrudeLinear(wire,[],(0,0,flange["thickness"]))
        body=_single(outer.fuse(plate).clean())
    if "wall" not in part:
        return body,None
    inner=_body(sections,part["wall"])
    gap=_side_faces(outer).distance(_side_faces(inner))
    if gap<=1e-5:
        raise ValueError("放样内外侧面接触或相交")
    shell=_single(body.cut(inner).clean())
    if abs((body.Volume()-shell.Volume())-inner.Volume())>max(1e-4,inner.Volume()*1e-6):
        raise ValueError("放样内腔部分超出外实体")
    ends=[f for f in shell.Faces() if f.BoundingBox().zlen<1e-5
          and min(abs(f.Center().z-z) for z in (0,part["size"][2]))<1e-5]
    if len(ends)!=2 or not all(len(f.innerWires())==1 for f in ends):
        raise ValueError("放样入口和出口须各保留一个开口")
    return shell,gap
