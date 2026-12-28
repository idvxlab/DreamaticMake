"""World-space STEP inspection and a second, independent manufacturing STL read."""
from __future__ import annotations

from hashlib import sha256
from pathlib import Path
from struct import unpack_from

from .m1_store import _check


def content(path,limit=96*1024*1024):
    _check(path)
    if path.stat().st_size>limit:
        raise ValueError("外观检查的几何文件超出允许大小")
    return path.read_bytes()


def load(folder,ids):
    import cadquery as cq
    import numpy as np
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.BRepTools import BRepTools
    source=Path(folder)/"assembly.step"
    file_hash=sha256(content(source)).hexdigest()
    shapes,meshes={},{}
    count=0
    for shape,name,pose,_ in cq.Assembly.load(str(source)):
        key=name.split("/")[-1]
        if key in shapes or key not in ids or not shape.Solids():
            raise ValueError("外观反读的总装零件与设计不符")
        cad=shape.moved(pose)
        # Re-mesh from the persisted BRep in physical units. The independent
        # STL below uses a different meshing tolerance.
        BRepTools.Clean_s(cad.wrapped)
        mesh=BRepMesh_IncrementalMesh(cad.wrapped,.015,False,.075,False)
        if not mesh.IsDone():
            raise ValueError("STEP 细分失败")
        vertices,faces=cad.tessellate(.03,.12)
        count+=len(faces)
        if not faces or count>350000:
            raise ValueError("外观验收需要有效细分，单次总计最多 350000 个三角面")
        coords=np.asarray([p.toTuple() for p in vertices],dtype=float)
        if not np.isfinite(coords).all():
            raise ValueError("反读几何含非有限坐标")
        meshes[key]=(coords,np.asarray(faces,dtype="int32"))
        shapes[key]=cad
    if set(shapes)!=set(ids):
        raise ValueError("外观检查缺少零件")
    return shapes,meshes,file_hash


def _read_stl(root,part):
    import cadquery as cq
    import numpy as np
    raw=content(root/(part["id"]+".stl"),32*1024*1024)
    n=unpack_from("<I",raw,80)[0] if len(raw)>=84 else 0
    if n<4 or n>350000 or len(raw)!=84+n*50:
        raise ValueError("制造 STL 的二进制长度或面数异常")
    coords=np.ndarray((n,3,3),dtype="<f4",buffer=raw,offset=96,strides=(50,12,4)).reshape((-1,3))
    if not np.isfinite(coords).all() or np.max(np.abs(coords))>1e6:
        raise ValueError("制造网格存在无效顶点")
    vertices,reverse=np.unique(coords,axis=0,return_inverse=True)
    faces=reverse.reshape((-1,3))
    tf=cq.Location(*part.get("offset",[0,0,0]),*part.get("rotation",[0,0,0])).wrapped.Transformation()
    mat=np.array([[tf.Value(i+1,j+1) for j in range(4)] for i in range(3)])
    world=vertices@mat[:,:3].T+mat[:,3]
    return (world,faces),mat.tolist(),sha256(raw).hexdigest()


def _surface(mesh):
    from vtkmodules.vtkCommonCore import vtkPoints
    from vtkmodules.vtkCommonDataModel import vtkPolyData,vtkCellArray,vtkStaticCellLocator
    from vtkmodules.util.numpy_support import numpy_to_vtk,numpy_to_vtkIdTypeArray
    import numpy as np
    vertices,faces=mesh
    points=vtkPoints()
    points.SetData(numpy_to_vtk(np.ascontiguousarray(vertices),deep=True))
    cells=vtkCellArray()
    cells.SetData(numpy_to_vtkIdTypeArray(np.arange(len(faces)+1,dtype=np.int64)*3,deep=True),
                  numpy_to_vtkIdTypeArray(np.ascontiguousarray(faces,dtype=np.int64).ravel(),deep=True))
    poly=vtkPolyData()
    poly.SetPoints(points)
    poly.SetPolys(cells)
    locator=vtkStaticCellLocator()
    locator.SetDataSet(poly)
    locator.BuildLocator()
    return locator


def _to_surface(from_mesh,to_mesh):
    from vtkmodules.vtkCommonCore import reference
    import numpy as np
    vertices,faces=from_mesh
    # Stratified sample of vertices and triangle centroids plus all six extrema.
    picked=vertices[np.linspace(0,len(vertices)-1,min(len(vertices),2048),dtype=int)]
    centers=vertices[faces[np.linspace(0,len(faces)-1,min(len(faces),2048),dtype=int)]].mean(axis=1)
    samples=np.concatenate((vertices[vertices.argmax(axis=0)],vertices[vertices.argmin(axis=0)],picked,centers))
    locator=_surface(to_mesh)
    d2,cell,sub=reference(0.),reference(0),reference(0)
    closest=[0.,0.,0.]
    distances=[]
    for point in samples:
        locator.FindClosestPoint(point,closest,cell,sub,d2)
        if cell.get()<0 or not 0<=d2.get()<1e15:
            raise ValueError("制造网格无法匹配 STEP 表面")
        distances.append(d2.get()**.5)
    return {"count":len(samples),"max_mm":float(max(distances)),
            "rms_mm":round(float(np.mean(np.square(distances))**.5),7)}


def write_obj(root,part,step,tolerance):
    """OBJ mirrors the manufacturing triangles, never substitutes for the BRep."""
    import numpy as np
    stl,mat,stl_hash=_read_stl(root,part)
    key=part["id"]
    vertices,faces=stl
    edges=np.concatenate((faces[:,[0,1]],faces[:,[1,2]],faces[:,[2,0]]))
    closed=bool(np.all(np.unique(np.sort(edges,axis=1),axis=0,return_counts=True)[1]==2))
    a,b=_to_surface(stl,step),_to_surface(step,stl)
    deviation=max(a["max_mm"],b["max_mm"])
    dest=f"appearance/{key}-world.obj"
    with (root/dest).open("x",encoding="ascii",newline="\n") as stream:
        stream.write(f"# units mm, assembly frame, derived from {key}.stl\no {key}\n")
        for p in vertices:
            stream.write("v %.12g %.12g %.12g\n"%tuple(p))
        for tri in faces:
            stream.write("f %d %d %d\n"%tuple(tri+1))
    return {"part":key,"obj":dest,"sha256":sha256(content(root/dest)).hexdigest(),
            "stl":key+".stl","stl_sha256":stl_hash,"pose_3x4":mat,"frame":"总装坐标 / mm",
            "from_stl":a,"from_step":b,"faces":len(faces),"two_faces_per_edge":closed,
            "tolerance_mm":tolerance,"max_mm":round(deviation,7),
            "status":"pass" if closed and deviation<=tolerance else "fail",
            "detail":f"STL 与 STEP 细分表面双向采样最大偏差 {deviation:.5g} mm，限 {tolerance:g} mm。"
                     +("每条网格边关联两面。" if closed else "存在非两面共用边。")
                     +"采样不证明连续曲面全局上界或可打印性。"}
