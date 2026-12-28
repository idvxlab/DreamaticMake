"""Bounded, off-screen CAD review. Orthographic Z-buffer, no browser or GPU."""
from __future__ import annotations

from hashlib import sha256
from io import BytesIO
import re


SIZE = 384
EDGE = SIZE * 2
IMAGE = "appearance/cad-review.png"
SCOPE = ("由当前装配 STEP 三角化并按同版零件颜色着色。四格分别独立等比缩放，"
         "右下图按标注平面去掉靠近观察者的一侧，只显示余下表面，切口不封面。"
         "只评估可见比例、配色、轮廓和布局，不据此测量、证实内部净距或代表用户确认。")


def _runs(start, end, budget):
    """Expand integer spans, rejecting pathological overdraw before allocation."""
    import numpy as np
    first = np.ceil(start).astype(np.int32)
    n = np.maximum(0, np.floor(end).astype(np.int32)-first+1)
    total = int(n.sum())
    if total > min(1_500_000, budget):
        raise ValueError("投影复杂度超过预算")
    owner = np.repeat(np.arange(len(n),dtype=np.int32), n)
    pos = np.arange(total,dtype=np.int32) + (first+n-np.cumsum(n,dtype=np.int32))[owner]
    return owner, pos


def _paint(pixels, depth, triangles, rgb, cut, budget):
    """Rasterize all fragments of a bounded batch, including back faces for cuts."""
    import numpy as np
    pts = triangles[np.arange(len(triangles))[:,None], np.argsort(triangles[:,:,1],axis=1)]
    a,b,c = pts[:,0],pts[:,1],pts[:,2]
    normal = np.cross(b-a,c-a)
    length = np.linalg.norm(normal,axis=1)
    ok = (length>1e-12) & (np.abs(normal[:,2])>1e-10)
    if not ok.any():
        return
    a,b,c,normal = a[ok],b[ok],c[ok],normal[ok]/length[ok,None]
    # A one-channel target records visible part IDs, independent of lighting.
    if pixels.ndim==2:
        normal[normal[:,2]<0] *= -1
        light = np.maximum(0, normal @ np.array([-.38,-.53,.755]))
        colors = np.clip(rgb*(.66 + .36*light[:,None]) + 6*light[:,None],0,255).astype("uint8")
    ids,ys = _runs(a[:,1],c[:,1],budget[0])
    budget[0] -= len(ids)
    if not len(ids):
        return
    a,b,c = a[ids],b[ids],c[ids]
    split = ys < b[:,1]

    def intersect(p,q):
        denom = q[:,1]-p[:,1]
        factor = (ys-p[:,1])/np.where(denom>1e-12,denom,1)
        return p[:,0]+(q[:,0]-p[:,0])*factor, p[:,2]+(q[:,2]-p[:,2])*factor

    x0,z0 = intersect(a,c)
    x1,z1 = intersect(np.where(split[:,None],a,b),np.where(split[:,None],b,c))
    # Limit the temporary fragment arrays even for broad, overlapping triangles.
    chunk = max(1, 260_000//EDGE)
    for lo in range(0,len(ys),chunk):
        s = slice(lo,lo+chunk)
        row,xs = _runs(np.minimum(x0[s],x1[s]),np.maximum(x0[s],x1[s]),budget[1])
        budget[1] -= len(row)
        if not len(row):
            continue
        row += lo
        dx = x1[row]-x0[row]
        z = z0[row]+(xs-x0[row])*(z1[row]-z0[row])/np.where(np.abs(dx)>1e-10,dx,1)
        if cut is not None:
            keep = z <= cut
            row,xs,z = row[keep],xs[keep],z[keep]
        index = ys[row]*EDGE+xs
        np.maximum.at(depth,index,z)
        visible = depth[index]==z
        pixels[index[visible]] = colors[ids[row[visible]]] if pixels.ndim==2 else rgb


def _view(meshes,parts,eye,cut=None):
    from PIL import Image
    import numpy as np
    eye = np.asarray(eye,dtype=float)
    eye /= np.linalg.norm(eye)
    right = np.cross([0,0,1],eye)
    right /= np.linalg.norm(right)
    basis = np.stack((right,np.cross(right,eye),eye),axis=1)
    screen = {k:v@basis for k,(v,f) in meshes.items()}
    low = np.min([v.min(axis=0) for v in screen.values()],axis=0)
    high = np.max([v.max(axis=0) for v in screen.values()],axis=0)
    scale = (EDGE-60)/max((high-low)[:2])
    pixels = np.full((EDGE*EDGE,3), (236,241,241),dtype="uint8")
    depth = np.full(EDGE*EDGE,-np.inf)
    budget = [4_000_000,12_000_000]
    for key,points in screen.items():
        color = parts[key]["color"]
        if not re.fullmatch("#[a-fA-F0-9]{6}",color):
            raise ValueError("零件配色无效")
        rgb = np.asarray(list(bytes.fromhex(color[1:])),dtype=float)
        points[:,:2] = (points[:,:2]-(low+high)[:2]/2)*scale + (EDGE-1)/2
        points[:,2] *= scale
        faces = meshes[key][1]
        for i in range(0,len(faces),1024):
            _paint(pixels,depth,points[faces[i:i+1024]],rgb,
                   None if cut is None else cut*scale,budget)
    if not np.isfinite(depth).any():
        raise ValueError("视角没有可见表面")
    return Image.fromarray(pixels.reshape(EDGE,EDGE,3)).resize((SIZE,SIZE),Image.Resampling.LANCZOS)


def render(meshes,design):
    """The section is an observation suggestion, never a clearance predicate."""
    from PIL import Image,ImageDraw
    import numpy as np
    parts = {p["id"]:p for p in design["parts"]}
    if set(parts)!=set(meshes):
        raise ValueError("装配与零件配色不匹配")
    devices = [c["part"] for c in design.get("systems",{}).get("components",[])
               if isinstance(c,dict) and c.get("role") in ("controller","actuator","driver") and c.get("part") in parts]
    centers = [(meshes[k][0][:,1].min()+meshes[k][0][:,1].max())/2 for k in devices or parts]
    cut = float(np.median(centers))
    views = [("FRONT",(0,-1,0)),("FRONT / LEFT",(-.82,-1,.58)),
             ("BACK / RIGHT",(.82,1,.58)),(f"CUT   Y <= {cut:.2f} mm",(0,1,0))]
    sheet = Image.new("RGB",(SIZE*2,(SIZE+24)*2),"white")
    draw = ImageDraw.Draw(sheet)
    for i,(label,eye) in enumerate(views):
        x,y = i%2*SIZE,i//2*(SIZE+24)
        draw.text((x+9,y+5),label,fill=(26,65,75))
        sheet.paste(_view(meshes,parts,eye,cut if i==3 else None),(x,y+24))
    output = BytesIO()
    sheet.save(output,format="PNG")
    return output.getvalue(),[name for name,_ in views]


def save(root,meshes,design,step_hash):
    try:
        data,views = render(meshes,design)
        (root/IMAGE).write_bytes(data)
        return {"status":"available","image":IMAGE,"sha256":sha256(data).hexdigest(),
                "source_sha256":step_hash,"views":views,"scope":SCOPE}
    except (ArithmeticError,ValueError,TypeError,OSError,MemoryError,KeyError,IndexError,ImportError):
        return {"status":"pending","scope":"当前装配未能在资源限制内生成彩色视图，外观需复核。"}
