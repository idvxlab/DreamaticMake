"""Deterministic orthographic projections. Never send derived metrics as user preferences."""
from __future__ import annotations

import math
from pathlib import Path
from hashlib import sha256
from io import BytesIO

from .m5_form import number, rows

# Positive screen x,y axes. The camera is fixed for each view.
AXES = {"front":(0,2,1,-1,"正面","右 +X，上 +Z"),
        "side": (1,2,1,-1,"右侧","右 +Y，上 +Z"),
        "top":  (0,1,1,-1,"顶部","右 +X，上 +Y"),
        "back": (0,2,-1,-1,"背面","右 −X，上 +Z")}
SIZE = 512
PAD = 22
FIT = SIZE-2*PAD-1


def camera(points, view):
    i,j,dx,dy,*_ = AXES[view]
    low = points.min(axis=0)
    high = points.max(axis=0)
    scale = max(high[i]-low[i],high[j]-low[j])/FIT
    if not scale>1e-10:
        raise ValueError("外观投影没有有效尺度")
    return {"mm_per_pixel":float(scale),"center":[float((low[k]+high[k])/2) for k in (i,j)]}


def project(points, view, cam):
    import numpy as np
    i,j,dx,dy,*_ = AXES[view]
    return (points[..., [i,j]]-cam["center"])*np.array([dx,dy])/cam["mm_per_pixel"]+(SIZE-1)/2


def silhouette(meshes, view, cam, part=""):
    from PIL import Image,ImageDraw
    import numpy as np
    image = Image.new("L",(SIZE,SIZE),0)
    draw = ImageDraw.Draw(image)
    for name,(verts,faces) in meshes.items():
        if part and name!=part:
            continue
        pts=np.rint(project(verts, view, cam)).astype(np.int32)
        for p in pts[faces].reshape((-1,6)).tolist():
            draw.polygon(p,fill=255)
    return np.asarray(image)>0


def save_mask(mask, root, name):
    import numpy as np
    from PIL import Image
    dest="appearance/"+name+".png"
    Image.fromarray(np.where(mask[...,None],[24,102,106],[247,249,249]).astype("uint8")).save(root/dest)
    return dest


def save_diff(a,b,root,name,roi=None):
    """Teal shared silhouette, warm = reference only, blue = current only."""
    import numpy as np
    from PIL import Image, ImageDraw
    colors=np.array([[247,249,249],[219,111,44],[47,108,206],[34,97,97]],dtype="uint8")
    image=Image.fromarray(colors[a.astype('uint8')+b.astype('uint8')*2])
    if roi is not None:
        ImageDraw.Draw(image).rectangle(roi,outline=(108,62,144),width=2)
    dest="appearance/"+name+".png"
    image.save(root/dest)
    return dest


def _normalize(mask):
    """Only a common scale and a 2D translation are free. No stretching."""
    import numpy as np
    from PIL import Image
    y,x=np.nonzero(mask)
    if len(x)<12:
        raise ValueError("剪影像素不足")
    roi=mask[y.min():y.max()+1,x.min():x.max()+1]
    h,w=roi.shape
    tw,th=max(1,round(FIT*w/max(w,h))),max(1,round(FIT*h/max(w,h)))
    result=np.zeros((SIZE,SIZE),dtype=bool)
    x0,y0=(SIZE-tw)//2,(SIZE-th)//2
    resized=Image.fromarray(roi.astype("uint8")*255).resize((tw,th), Image.Resampling.BILINEAR)
    result[y0:y0+th,x0:x0+tw]=np.asarray(resized)>=128
    return result, round(w/h,6)


def _image(ref):
    """A flattened image with a uniform background, or a non-empty alpha silhouette."""
    from PIL import Image, ImageOps
    import numpy as np
    path=Path(ref["path"])
    from .m1_store import _check
    _check(path)
    if path.stat().st_size > 12*1024*1024:
        raise ValueError("参考图片超过 12 MiB")
    raw=path.read_bytes()
    try:
        with Image.open(BytesIO(raw),formats=["PNG","JPEG"]) as source:
            if source.width*source.height>16_777_216 or min(source.size)<16 or getattr(source,"n_frames",1)!=1:
                raise ValueError("需要单帧 PNG/JPEG，至少 16×16 且不超过 1677 万像素")
            im=ImageOps.exif_transpose(source).convert("RGBA")
            im.thumbnail((1536,1536),Image.Resampling.LANCZOS)
            rgba=np.asarray(im,dtype=np.float32)
    except (Image.DecompressionBombError,OSError,SyntaxError):
        raise ValueError("无法解码参考图") from None
    alpha=rgba[:,:,3]
    if (alpha<80).mean()>.015:
        mask=alpha>=128
        method="透明通道"
    else:
        rgb=rgba[:,:,:3]
        edges=np.concatenate((rgb[0],rgb[-1],rgb[:,0],rgb[:,-1]))
        bg=np.median(edges,axis=0)
        noise=float(np.percentile(np.linalg.norm(edges-bg,axis=1),90))
        if noise>38:
            raise ValueError("背景复杂或主体超出画面，请提供正投影和单色背景或透明底图")
        mask=np.linalg.norm(rgb-bg,axis=-1)>max(23,noise+15)
        method="边缘背景估计"
    if not .002<mask.mean()<.995:
        raise ValueError("未能分离参考图中的主体与背景")
    normalized,aspect=_normalize(mask)
    return normalized,{"segmentation":method,"image_sha256":sha256(raw).hexdigest(),"aspect":aspect}


def _landmarks(a,b):
    """Measure left and right contour endpoints at fixed object-relative heights."""
    import numpy as np
    def profile(mask):
        y,x = np.nonzero(mask)
        if not len(y):
            return {}
        pts={}
        for p in (.02,.10,.25,.5,.75,.90,.98):
            j=round(y.min()+(y.max()-y.min())*p)
            xs=np.flatnonzero(mask[j])
            if len(xs):
                pts[p]=[int(xs[0]),int(j),int(xs[-1])]
        return pts
    left,right=profile(a),profile(b)
    pairs=[]
    for p in sorted(left.keys()|right.keys()):
        x,y=left.get(p),right.get(p)
        deviation=max(math.hypot(x[k]-y[k],x[1]-y[1]) for k in (0,2))/FIT if x and y else 1.
        pairs.append({"fraction":p,"reference_px":x,"actual_px":y,"deviation":round(deviation,6)})
    return pairs


def compare_masks(a,b):
    union=int((a|b).sum())
    if not union:
        return {"iou":None,"landmarks":[],"max_landmark":None}
    points=_landmarks(a,b)
    return {"iou":round(int((a&b).sum())/union,8),"landmarks":points,
            "max_landmark":max((p["deviation"] for p in points),default=None)}


def reference_check(root,index,ref,candidate):
    """Comparison without invented scale or depth. A numeric gate must be explicit."""
    threshold,maximum=ref.get("min_iou"),ref.get("max_landmark")
    hard=threshold is not None or maximum is not None
    if threshold is not None:
        number(threshold,0,1,"剪影重叠率下限")
    if maximum is not None:
        number(maximum,0,1,"标志点误差上限")
    item={"view":ref["view"],"part":ref.get("part",""),"min_iou":threshold,"max_landmark_limit":maximum,
          "method":"最长边等比缩放，中心对齐，按七个相对高度对比左右边界。无尺度和透视校正。"}
    try:
        mask,data=_image(ref)
        actual,aspect=_normalize(candidate)
    except (ValueError,OSError,KeyError) as exc:
        reason=str(exc)[:120] if isinstance(exc,ValueError) else "参考图不可用，请重新上传。"
        item.update(status="fail" if hard else "pending",iou=None,detail="参考图待核对。"+reason)
        return item
    item.update(data,**compare_masks(mask,actual),model_aspect=aspect)
    item["image"]=save_mask(mask,root,f"ref{index}")
    item["diff"]=save_diff(mask,actual,root,f"ref{index}-diff")
    item["status"]="fail" if (threshold is not None and item["iou"]<threshold or
                              maximum is not None and item["max_landmark"]>maximum) else "pass" if hard else "pending"
    detail=f"等比剪影重叠 {item['iou']:.1%}，七组轮廓标志点最大偏移为长边的 {item['max_landmark']:.1%}。"
    if threshold is not None:
        detail+=f"重叠要求 ≥{threshold:.1%}。"
    if maximum is not None:
        detail+=f"偏移要求 ≤{maximum:.1%}。"
    if not hard:
        detail+="未约定验收阈值，风格待本人确认。"
    item["detail"]=detail
    return item


def _rectangle(rect,view,base,cam):
    """Rect lies on the baseline 512×512 projection, not a viewport auto-fit of the new revision."""
    import numpy as np
    x,y,w,h=rows(rect,4,4,"锁定框")
    for n in (x,y,w,h):
        number(n,0,1,"锁定框坐标")
    if x+w>1.000001 or y+h>1.000001 or min(w,h)<.005:
        raise ValueError("锁定框需在原视图内且宽高至少 0.005")
    i,j,dx,dy,*_=AXES[view]
    origin=(SIZE-1)/2
    center=(np.array(base["center"])-cam["center"])*[dx,dy]/cam["mm_per_pixel"]+origin
    a,b=np.rint((np.array([[x,y],[x+w,y+h]])*(SIZE-1)-origin)*base['mm_per_pixel']/cam['mm_per_pixel']+center).astype(int)
    return tuple(map(int,(*a,*b)))


def lock_check(root,index,spec,old,new,base,camera_common):
    view,part=spec["view"],spec.get("part","")
    threshold=number(spec.get("min_iou",.995),0,1,"锁定剪影最低重叠率")
    peak=spec.get("max_landmark")
    if peak is not None:
        number(peak,0,1,"锁定轮廓标志点偏移")
    roi=None
    if spec.get('rect') is not None:
        roi=_rectangle(spec['rect'],view,base,camera_common)
        x0,y0,x1,y1=roi
        selected=(slice(max(0,y0),max(0,y1+1)),slice(max(0,x0),max(0,x1+1)))
    else:
        selected=(slice(None),slice(None))
    a,b=old[selected],new[selected]
    report=compare_masks(a,b)
    ok=(int(a.sum())>=12 and report["iou"] is not None and report["iou"]>=threshold and
        (peak is None or report["max_landmark"] is not None and report["max_landmark"]<=peak))
    return {**report,"status":"pass" if ok else "fail","min_iou":threshold,"view":view,"part":part,
            "rect":spec.get("rect"),"max_landmark_limit":peak,"camera":camera_common,
            "diff":save_diff(old,new,root,f"lock{index}",roi),
            "detail":f"同位置剪影重叠 {report['iou']:.2%}，要求 ≥{threshold:.2%}。"
                     +(f"标志点偏移上限为长边的 {peak:.2%}。" if peak is not None else "")
                     if report["iou"] is not None and int(a.sum())>=12 else "锁定区域缺乏足够的原始轮廓，无法确认保留。"}
