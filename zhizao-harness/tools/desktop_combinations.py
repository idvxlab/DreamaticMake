"""Choose one coordinated change, then independently read the whole combination."""
from desktop_native import Hold
from zhizao import m2_desktop_views as v, m2_desktop_review as review
from zhizao.m2_desktop_guard import classify


def option_groups(job,frame):
    if job.site!="Taobao" or not job.bound_card:
        return ()
    from desktop_option_groups import groups
    box,url,rows=frame
    if (v.canonical(url,job.site)!=job.product or v.recipient(box,rows,job.bound_card,url,job.site)!=job.header
            or any(v.LOADING.search(n.name) for n in rows)):
        return ()
    # A repeated attribute in the introduction may rule out the ordinary
    # text-only reader. Use the shipping separator and quantity boundary
    # for that case as well. Keep dedicated handling of native controls.
    return groups(box,rows,job.header,allow_single=not v.choices(box,rows,job.header))


def _public(job,view):
    code=classify(view[1],view[2],job.site)
    if code!="detail":
        raise Hold(code)
    return option_groups(job,view)


def _labels(layout):
    return [dict(group=v.clean(label.name),options=[v.clean(n.name) for n in options])
            for label,options,_ in layout]


def _picture(job,layout):
    return review._sheet(job.window,[area for _,_,area in layout])


def _read(job,frame,layout,picture):
    live=job.window.observe()
    updated=_public(job,live)
    if (not job.switched and job.window.loading_product==job.product
            and frame[0]==live[0] and updated==layout and not v.option_ids(frame[1])
            and v.option_ids(live[1])):
        from desktop_edge import same_taobao_item
        if same_taobao_item(frame[1],live[1],allow_default_sku=True):
            raise Hold("recheck_default")
    if live[:2]!=frame[:2] or updated!=layout or _picture(job,updated)!=picture:
        raise Hold("different_variant")
    return live


def _plan(answer,labels):
    if (not isinstance(answer,dict) or set(answer)!={"action","target","current"}
            or answer.get("action")!="inspect"):
        raise Hold("unconfirmed")
    for field in ("target","current"):
        row=answer[field]
        if (not isinstance(row,list) or len(row)!=len(labels) or
                any(type(i)!=int or not (int(field=="target")<=i<=len(group["options"]))
                    for group,i in zip(labels,row))):
            raise Hold("unconfirmed")
    target=answer["target"]
    changes=[k for k,i in enumerate(target) if i!=answer["current"][k]]
    # A changed group can change the availability of another. Never execute
    # a sequence of clicks from one observation or infer a singleton.
    if len(changes)>1:
        raise Hold("unconfirmed")
    return target,changes


def _confirmed(answer,labels,target):
    if not isinstance(answer,dict) or set(answer)!={"groups"}:
        return False
    reads=answer["groups"]
    if not isinstance(reads,list) or len(reads)!=len(labels):
        return False
    for group,index,row in zip(labels,target,reads):
        if (not isinstance(row,dict) or set(row)!={"group","index","label","count","marker"}
                or type(row["index"])!=int or row["index"]!=index
                or type(row["count"])!=int or row["count"]!=len(group["options"])
                or row["marker"] not in ("check","border","fill")
                or not isinstance(row["group"],str) or v.clean(row["group"])!=group["group"]
                or not isinstance(row["label"],str) or v.clean(row["label"])!=group["options"][index-1]):
            return False
    return True


def choose_combination(job,view):
    layout=_public(job,view)
    if not layout or job.switched or job.variant or not job.attached or not job.navigation:
        raise Hold("unconfirmed")
    labels=_labels(layout)
    job.note("choose_groups",f"识别到 {len(layout)} 组规格，正在逐组核对可选项和选中状态。")
    picture=_picture(job,layout)
    answer=job.ask("choose_groups",dict(job.goal,groups=labels,product=job.title),picture)
    live=_read(job,view,layout,picture)
    target,changes=_plan(answer,labels)
    names=[group["options"][i-1] for group,i in zip(labels,target)]
    variant=" / ".join(names)
    if not v.public(variant,115) or v.BAD_VARIANT.search(variant):
        raise Hold("unconfirmed")
    prior=v.option_ids(live[1])
    if (len(prior)>1 or not changes and len(prior)!=1 or
            any(not s.isascii() or not s.isdigit() or len(s)>20 for s in prior)):
        raise Hold("unconfirmed")
    job.window.loading_product=""
    if changes:
        k=changes[0]
        node=layout[k][1][target[k]-1]
        if not job.window.hit(node,node.center):
            raise Hold("unconfirmed")
        job.note("switch","切换一组可选规格，等待页面更新整个组合。")
        job.window.deliver(live,"click",target=node,point=node.center,
                           verify_group=lambda current:_public(job,current)==layout)
        job.switched=True
        job.window.edge.expect("variant")
        job.sleep(.8)
        previous=None
        def settled(frame):
            nonlocal previous
            new=_public(job,frame)
            ids=v.option_ids(frame[1])
            if (not new or _labels(new)!=labels or len(ids)!=1 or ids[0] in prior
                    or not ids[0].isascii() or not ids[0].isdigit() or len(ids[0])>20):
                previous=None
                return False
            key=(frame[:2],new)
            same=previous==key
            previous=key
            return same
        live=job.wait("detail",settled,link=job.product,max_ready=14,prompt="different_variant")
        layout=_public(job,live)
        picture=_picture(job,layout)
    # Neither the expected combination, original labels nor earlier answer is
    # given to this reader. Require every group, including singletons.
    job.note("choice_reread","独立复读每组完整名称和选中标记，核对是否为同一组合。")
    reading=job.ask("read_groups",{},picture)
    live=_read(job,live,layout,picture)
    if not _confirmed(reading,labels,target):
        job.note("variant_check","有规格组未能独立确认，未采用该组合。")
        raise Hold("unconfirmed")
    if job.switched:
        job.window.record_page(live)
    job.sku_key=v.sku_identity(live[1])
    job.variant=variant
    job.variants=[variant]+[name for group,i in zip(labels,target)
                            for j,name in enumerate(group["options"],1) if j!=i]
    job.note("selected",f"逐组复核了「{variant}」，正在查看对应参数。",title=job.title,
             variant=variant,url=job.product)
