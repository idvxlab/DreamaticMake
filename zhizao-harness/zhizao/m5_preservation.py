"""One-change appearance comparisons against a verified, user-selected baseline."""
from hashlib import sha256
import re

from .m5_feedback import EDGE, _paint

# These are digital screening tolerances, not manufacturing or user acceptance.
VIEWS={"front":((0,2,1),(1,-1,-1),"正面"),"side":((1,2,0),(1,-1,1),"右侧"),
       "top":((0,1,2),(1,-1,1),"顶部"),"back":((0,2,1),(-1,-1,1),"背面")}
SCOPE=("按同一坐标系比较正面、右侧、顶部和背面的可见零件。"
       "仅覆盖四个正投影与设计配色，不证明隐藏面、其他角度、材质或用户满意度。")
_MIN_PIXELS=12
_DIFF=.005
_QUALIFIER=r"(?:整机|整体|原有|原来|原本|当前|原版|原|现有|现在|产品|的|这款|这版|这一版|这个版本|上一版|黑白|原先|之前|r\d{1,4})*"
_LOOK=r"(?:外观|造型|外形)"
_OTHER=r"(?:动作|功能|运动(?:轨迹|方式|规律|行程)?|供电(?:方式)?|配色|颜色|尺寸|结构|接口|性能)"
_AND=r"(?:和|与|及|以及|、)"
_SUBJECT=_QUALIFIER+r"(?:"+_OTHER+_AND+_QUALIFIER+r"){0,6}"
# A trailing predicate may apply to a list in either order. Only recognise
# global subjects, never a phrase ending in e.g. '背盖的外观和动作不变'.
_FOLLOWING=r"(?:"+_AND+_QUALIFIER+_OTHER+r"){0,6}"
_TOPIC=(r"(?:^|(?<=但)|(?<=并且)|(?<=同时))(?:请你|请|希望|我希望|让|确保|要求|务必|同时|其余|其他|这次|本次|但|并且|并|仍然|要){0,4}"
        +_SUBJECT+_LOOK+_FOLLOWING+r"(?:全都|都|均|一律|也|仍)?")
_PARTIAL=re.compile(_LOOK+_FOLLOWING+r"(?:中|的)?(?:一小部分|一部分|部分|局部|某些|个别)")
_QUESTION=re.compile(r"尽量|尽可能|不一定|能否|是否|可否|能不能|可不可以|如果|假如|为什么|[?？]|(?:吗|么|呢)$")
_PRESERVE=re.compile(r"(?:保留|保持|维持|沿用|锁定|(?:不要|别|不)(?:改[变动]?|动))"+_SUBJECT+_LOOK+
                     r"(?!风格|设计思路|方向|参考|元素|的?部分)|"+_TOPIC+
                     r"(?:基本)?(?:(?:不要|别|不能|不可)(?:变|动|改)|不(?:动|改|变)|(?:保持|维持)(?:不变|原样|原状|现状)|照旧|沿用|保留|和原来一样)")
_CANCEL=re.compile(r"(?:不(?:用|必|需要|要|再|打算|想)?|无需|没必要|取消|放弃)(?:再)?(?:保留|保持|维持|沿用|锁定)"
                   +_SUBJECT+_LOOK+r"|"+_TOPIC+r"(?:(?:可以|允许|可|需要|要|想)(?:再)?(?:变|调整|修改|改动|重做|改变|改)"
                   r"|(?:不用|无需|不必|不再|不需要)(?:保持|维持|保留|锁定))"
                   r"|(?:重新设计|换掉|重做|重画)"+_SUBJECT+_LOOK)
_COLOR=re.compile(r"(?:更换|调整|换|改|改变|改动|重做)(?:一下)?(?:颜色|配色|色彩|色)|"
                  r"(?:颜色|配色|色彩)(?:可|允许|可以|要|需要)?(?:调整|换|改|变|重做)|"
                  r"(?:改|换|变|涂|刷)(?:成|为|到)[^，。；]{0,8}(?:色|#[0-9a-fA-F]{6})")


def _project_subject(clause,title,brief):
    """Identify the whole named product, never a single view or a subcomponent."""
    title=re.sub(r"\s+","",title.lower())
    brief=re.sub(r"\s+","",brief.lower())
    if not title:
        return clause
    def replace(m):
        name=m["name"]
        if re.search(r"(?:正面|背面|前面|侧面|顶部|底部|局部|内部|部分|轮廓|风格|配色)",name):
            return m[0]
        if name==title or (title.endswith(name) and name in brief):
            return m["verb"]+"产品的"
        return m[0]
    name=r"(?P<name>[a-z0-9\u4e00-\u9fff_-]{2,32})的(?="+_LOOK+r")"
    # Resolve explicit verbs first, so introductory or negative words such
    # as “请保留” and “不用保留” are never swallowed as part of a product name.
    clause=re.sub(r"(?P<verb>保持|保留|维持|沿用|锁定|不要改动|不要改变|重新设计|重做)"+name,replace,clause)
    return re.sub(r"(?P<verb>^(?:请让|请|让|这版|这款|这一版){0,2})"+name,replace,clause)


_COVERS={"背盖":"back","后盖":"back","前盖":"front","顶盖":"top","右侧盖":"side"}
_OPENINGS=re.compile(
    r"(?:我)?(?:同意|允许|接受|可以接受)(?:仅|只)?(?:从|透过|通过)(?P<cover>背盖|后盖|前盖|顶盖|右侧盖)"
    r"(?:的)?(?:原有|现有|原来)(?:的)?(?:全部|所有)?(?:开孔|通孔|孔洞)(?:里|内)?"
    r"(?:看到的|看见的|露出的|可见的)(?:内部零件|内部件|内部结构|内部器件)(?:可以|有所|发生|有些)?"
    r"(?:变化|改变|不同|差异|调整)")


def _aperture(text,parts):
    # A model cannot opt out of appearance checks with a design property.
    # Scope the exception to a single named cover in the verified baseline.
    clauses=re.split(r"[，,。；;！!\n]",re.sub(r"[ \t]+","",text))
    matches=[m for c in clauses if (m:=_OPENINGS.fullmatch(c))]
    if len(matches)!=1 or re.search(r"如果|假如|是否|能否|可否|[?？]|不允许|不能接受|取消授权|不再同意|只有|仅限|只限",text):
        return
    cover=matches[0]["cover"]
    ids=[p["id"] for p in parts if cover in p.get("name","")]
    if len(ids)==1:
        return dict(part=ids[0],view=_COVERS[cover],request_sha256=sha256(text.encode("utf-8")).hexdigest())


def request(texts,base,*,title="",brief="",parts=()):
    """Only explicit, global change instructions. No preferences inferred from a description."""
    if not base:
        return None
    policy=None
    for text in texts:
        recolor=False
        for clause in re.split(r"[，,。；;！!\n]",re.sub(r"[ \t]+","",text.lower())):
            clause=_project_subject(clause,title,brief)
            if _QUESTION.search(clause):
                continue
            if _CANCEL.search(clause):
                policy=None
                continue
            match=_PRESERVE.search(clause)
            if match and not _PARTIAL.search(clause) and not re.search(
                    r"(?:不|无需|别|取消|不必|不用|不想|不要|不能|无需再)$",clause[:match.start()]):
                named=re.search(r"r(\d{1,4})",match.group())
                revision=int(named[1]) if named else base
                if not 1<=revision<=base:
                    raise ValueError("未找到此次要求保留外观的已发布版本，请核对版号。")
                policy={"revision":revision,"color":True}
            if _COLOR.search(clause) and not re.search(
                    r"(?:不|不用|不要|不能|无需|别)(?:再)?(?:改|换|调|变|涂|刷|更换)",clause):
                recolor=True
        if policy and recolor:
            policy["color"]=False
        if policy and parts:
            if re.search(r"(?:取消|撤销|不再|禁止|不允许|不接受).{0,16}(?:孔|授权|变化)|(?:透过|孔内).{0,28}(?:不变|一致|不许变)",text):
                policy.pop("aperture",None)
            elif allowed:=_aperture(text,parts):
                policy["aperture"]=allowed
    return policy


def _layers(meshes,keys,axes,sign,center,scale):
    import numpy as np
    visible=np.zeros(EDGE*EDGE,dtype=np.uint8)
    depth=np.full(EDGE*EDGE,-np.inf)
    budget=[4_000_000,12_000_000]
    for index,key in enumerate(keys,1):
        if key not in meshes:
            continue
        verts,faces=meshes[key]
        points=(verts[:,axes]*sign-center)*scale
        points[:,:2]+=(EDGE-1)/2
        for i in range(0,len(faces),1024):
            _paint(visible,depth,points[faces[i:i+1024]],index,None,budget)
    if not visible.any():
        raise ValueError("投影无可见表面")
    return visible,depth


def _changed_surface(mask,depth,axes,sign,center,scale):
    """World XYZ range of affected *visible* samples, never an inferred solid."""
    import numpy as np
    indices=np.flatnonzero(mask)
    if not len(indices):
        return None
    coords=(indices%EDGE-(EDGE-1)/2,indices//EDGE-(EDGE-1)/2,depth[indices])
    ranges=[None]*3
    for i,axis in enumerate(axes):
        span=[round(float((n/scale+center[i])*sign[i]),3) for n in (coords[i].min(),coords[i].max())]
        ranges[axis]=sorted(span)
    return ranges


def compare(prior,old,parts,meshes,base_hash,target_hash,aperture=None):
    """Compare only frontmost surfaces in each common camera, never an internal projection."""
    import numpy as np
    keys=sorted(set(prior)|set(parts))
    bounds=np.concatenate([v for v,_ in old.values()]+[v for v,_ in meshes.values()])
    low,high=bounds.min(axis=0),bounds.max(axis=0)
    views={}
    for view,(axes,sign,label) in VIEWS.items():
        center=((low+high)/2)[list(axes)]*sign
        scale=(EDGE-60)/max((high-low)[list(axes[:2])])
        if not np.isfinite(scale) or scale<=0:
            raise ValueError("投影尺度无效")
        a,za=_layers(old,keys,axes,sign,center,scale)
        b,zb=(a,za) if base_hash==target_hash else _layers(meshes,keys,axes,sign,center,scale)
        # A pixel is a change if its owner changed or its front face receded/advanced.
        depth_limit=max(.05,.5/scale)
        delta=a!=b
        shared=(a==b)&(a!=0)
        delta[shared]=np.abs(za[shared]-zb[shared])>depth_limit*scale
        raw_count=int(delta.sum())
        excluded=None
        if aperture and aperture["view"]==view:
            from .m5_apertures import aperture_mask
            cover=aperture["part"]
            if cover in prior and prior[cover]==parts.get(cover):
                try:
                    mask=aperture_mask(old,meshes,cover,axes,sign,center,scale,a,za,b,zb)
                except (ImportError,ValueError,ArithmeticError,RuntimeError,MemoryError,OSError):
                    # Without proof the original strict comparison still applies.
                    mask=np.zeros_like(delta)
                if mask.shape!=delta.shape or mask.dtype!=np.bool_:
                    raise ValueError("盖板通孔投影无效")
                excluded=mask & delta
                delta[excluded]=False
        stats={}
        for i,key in enumerate(keys,1):
            pixels=(a==i)|(b==i)
            count=int(pixels.sum())
            if count<_MIN_PIXELS:
                continue
            changed=int((pixels&delta).sum())
            stats[key]=dict(pixels=count,changed=changed,
                            moved=changed>max(4,count*_DIFF))
            if excluded is not None and (ignored:=int((pixels&excluded).sum())):
                stats[key].update(allowed_pixels=ignored,raw_changed=changed+ignored)
            if stats[key]["moved"]:
                stats[key].update(before_mm=_changed_surface((a==i)&delta,za,axes,sign,center,scale),
                                  after_mm=_changed_surface((b==i)&delta,zb,axes,sign,center,scale))
        views[view]=dict(label=label,mm_per_pixel=round(float(1/scale),6),
                         center_mm=[round(float(n),6) for n in center],
                         depth_limit_mm=round(float(depth_limit),6),parts=stats)
        if excluded is not None:
            # Count sight lines only once, even when their frontmost part changed.
            views[view].update(allowed_pixels=int(excluded.sum()),raw_changed=raw_count)
    return views


def _location(view,key):
    def xyz(ranges):
        if not ranges:
            return "无可见点"
        return " ".join(f"{axis}{a:g}" if a==b else f"{axis}{a:g}~{b:g}"
                        for axis,(a,b) in zip("XYZ",ranges))
    row=view["parts"][key]
    return (f"{view['label']}变化 {row['changed']} 像素，变化区可见点约为"
            f"原版 {xyz(row['before_mm'])}，本版 {xyz(row['after_mm'])}（装配坐标 mm）")


def review(policy,baseline,parts,meshes,step_hash,record):
    proof={k:policy[k] for k in ("revision","color","release","aperture") if k in policy}
    proof.update(scope=SCOPE,target_sha256=step_hash,views={})
    if not baseline:
        why=policy.get("pending","缺少相应已发布版本，保留外观尚未复核。")
    else:
        old,prior,base_hash,_=baseline
        proof["base_sha256"]=base_hash
        try:
            views=compare(prior,old,parts,meshes,base_hash,step_hash,policy.get("aperture"))
            if (isinstance(views,dict) and set(views)==set(VIEWS)
                    and all(isinstance(v,dict) and v.get("label") and isinstance(v.get("parts"),dict)
                            and v["parts"] and all(isinstance(s,dict) and type(s.get("moved")) is bool
                                                   for s in v["parts"].values())
                            for v in views.values())):
                proof["views"]=views
        except (ValueError,ArithmeticError,MemoryError,RuntimeError,ImportError,OSError):
            pass
        why="投影超出计算预算或缺少可分辨的表面，外观保留待复核。"
    criterion={k:v for k,v in proof.items() if k not in ("scope","views","target_sha256")}
    criterion.update(min_pixels=_MIN_PIXELS,max_changed_fraction=_DIFF,min_changed_pixels=4,
                     depth_mm="max(0.05 mm, half pixel)",views=list(VIEWS))
    visible=sorted({key for view in proof["views"].values() for key in view["parts"]})
    if not visible:
        record("保留可见外观",parts,"pending",None,"",why,criterion=criterion)
        proof.update(status="pending",reason=why)
        return proof
    failures=[]
    if opening:=policy.get("aperture"):
        lid=opening["part"]
        if lid not in prior or prior[lid]!=parts.get(lid):
            failures.append(lid)
            record("保留盖板及开孔 · "+lid,[lid],"fail",None,"",
                   "仅允许透过原有通孔看见的内部零件变化。请保留原盖板、位置、开孔和配色。",criterion=criterion)
        proof["allowed_pixels"]=proof["views"][opening["view"]].get("allowed_pixels",0)
    # Pixel counts can only be compared across attempts on identical grids.
    criterion.update(pixel_grid={k:[EDGE,v["center_mm"],v["mm_per_pixel"]] for k,v in proof["views"].items()})
    for key in visible:
        touched=[v for v in proof["views"].values() if v["parts"].get(key,{}).get("moved")]
        recolored=(policy["color"] and key in prior and key in parts and
                   prior[key]["color"].lower()!=parts[key]["color"].lower())
        issues=[]
        if touched:
            issues.extend(_location(v,key) for v in touched)
        if recolored:
            issues.append("设计配色从 "+prior[key]["color"]+" 改为 "+parts[key]["color"])
        if issues and key not in failures:
            failures.append(key)
        note="；".join(issues) if issues else "受检视图中未发现超过筛查阈值的外观变化"
        ignored=sum(v["parts"].get(key,{}).get("allowed_pixels",0) for v in proof["views"].values())
        if ignored:
            note+=f"。经明确允许，原盖板通孔后方的 {ignored} 个变化像素单独记录"
        if not policy["color"]:
            note+="，本次改色要求另行核对"
        changed=sum(v["parts"].get(key,{}).get("changed",0) for v in proof["views"].values())
        record("保留可见外观 · "+key,[key],"fail" if issues else "pass",None if recolored else changed,"像素",
               f"与 r{policy['revision']:03d} 比较，{note}。"+SCOPE,criterion=criterion)
    proof.update(status="fail" if failures else "pass",changed=failures)
    return proof
