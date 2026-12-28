"""Retain a nearby wall behind a bore so a trial coupon preserves the local recess.

Measure along the hole axis in the actual oriented print mesh. Do not infer
a threading path, a bend radius or material strength from these five chords.
"""
from . import m6_sample_walls as walls


def _depths(mesh,band,k):
    import numpy as np
    i,j=(k+1)%3,(k+2)%3
    # Cull far facets before intersection. Five rays must see both sides of
    # a flat wall. Coincident triangle edges may produce duplicate hits.
    c=band["center"]
    r=band["diameter"]/2
    keep=np.ones(len(mesh),dtype=bool)
    for a in (i,j):
        keep &= (mesh[:,:,a].min(axis=1)<=c[a]+r) & (mesh[:,:,a].max(axis=1)>=c[a]-r)
    tri=mesh[keep]
    if not 1<=len(tri)<=20000:
        return
    a=tri[:,0,:]
    u,v=tri[:,1,:]-a,tri[:,2,:]-a
    normals=np.cross(u,v)
    visible=np.abs(normals[:,k])>1e-9
    a,u,v,normals=(x[visible] for x in (a,u,v,normals))
    det=normals[:,k]
    face=det/np.linalg.norm(normals,axis=1)
    for x,y in ((0,0),(.61,0),(-.61,0),(0,.61),(0,-.61)):
        dx,dy=c[i]+x*r-a[:,i],c[j]+y*r-a[:,j]
        p=(dx*v[:,j]-dy*v[:,i])/det
        q=(dy*u[:,i]-dx*u[:,j])/det
        hit=(p>=-1e-9)&(q>=-1e-9)&(p+q<=1+1e-9)
        depths=a[hit,k]+p[hit]*u[hit,k]+q[hit]*v[hit,k]
        yield sorted(zip(depths,face[hit]))


def detect(mesh,request):
    bands=request["bands"]
    k="xyz".index(bands[0]["axis"])
    rays=list(_depths(mesh,bands[0],k))
    if len(rays)!=5:
        return
    found=[]
    for side,b in ((-1,bands[0]),(1,bands[-1])):
        end=b["center"][k]+side*b["length"]/2
        chords=[]
        for ray in rays:
            hits=[]
            for z,f in sorted(((z-end)*side,f*side) for z,f in ray if (z-end)*side>=-.001):
                if hits and abs(z-hits[-1][0])<1e-5 and abs(f-hits[-1][1])<1e-6:
                    continue
                hits.append((z,f))
            if len(hits)<2:
                break
            (entry,a),(exit_,bdir)=hits[:2]
            if (a>-.99999 or bdir<.99999 or entry<.4 or exit_-entry<.4
                    or not 2.001<exit_<=10):
                break
            chords.append((entry,exit_))
        if len(chords)!=5 or any(max(col)-min(col)>.001 for col in zip(*chords)):
            continue
        gap,outer=chords[0]
        found.append(dict(axis="xyz"[k],side=side,extent_mm=round(float(outer)+.1,3),
                          gap_mm=round(float(gap),3),wall_mm=round(float(outer-gap),3)))
    if len(found)==1:
        return found[0]


def probe(stage,source,request):
    try:
        return detect(walls._world_mesh(stage,source,request),request)
    except (OSError,ValueError,TypeError,KeyError,IndexError,ArithmeticError):
        return


def verify(stage,source,request,data,expected):
    """Recheck both meshes at export. Neither a label nor a slice alone is sufficient."""
    if (not expected or expected!=probe(stage,source,request) or
            detect(walls.oriented_mesh(data,source,request),request)!=expected):
        raise ValueError("整件与样件的孔后间隙、背壁或取样方向不一致。")


def describe(row):
    wall=row.get("backing")
    if not wall:
        return ""
    direction=("+" if wall["side"]==1 else "−")+wall["axis"].upper()
    return (f"样件保留孔后背壁。沿总装 {direction} 方向，孔口至背壁约 {wall['gap_mm']:g} mm，"
            f"壁厚约 {wall['wall_mm']:g} mm（网格五处抽查）。先清除内槽支撑，检查净空和实际进出路径。"
            "裁切边可能产生新开口，仍须在整件复核。")
