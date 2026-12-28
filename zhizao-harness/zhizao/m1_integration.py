"""Versioned mechanical/electrical layout decisions and coverage of the requested product.

Planning dimensions are revisable. Only a current readback or an attributed
interface measurement is allowed to supply the numerical review.
"""
from __future__ import annotations

from copy import deepcopy
from collections import Counter
import json
from math import hypot
import re

from . import m1_motion_intent

from . import m1_history, m1_mounting, m1_reserve, m1_support, m1_user_envelope
from .m1_rules import digest
from .m6_types import file_hash, ident, label, num, obj, seq


GUIDE = """
整机设计采用 coordination 反馈。required=true 时由你统筹外观和结构，不按固定顺序。根据锁定造型、力传递、器件接口、空间、装入路径选择 form_first、hardware_first 或 parallel，说明关键取舍和可调整项。可先 build 试外形，也可先声明器件布局再 source。选购内部件前必须先有初步空间分配，不能等待用户量一个尚未设计的外壳。
在 source 或 build 的 layout 填 JSON 字符串，后续空串沿用，修改时整份重发。格式 {"strategy":"parallel","reason":"选择顺序的工程依据","adjustable":"可改变的朝向、布局或轮廓","slots":[{"part":"稳定ID","role":"controller","size":[长,宽,高],"mount":"固定件ID","access":"装入、插接余量及安装方式"}]}。slot 是每个机内采购件在装配世界 XYZ 上预计允许的外包尺寸 mm，含伸出部，不含另述的走线空间。role 可为 controller、actuator、input、driver、sensor、supply 或 other。控制器、执行器、触发开关须分别预留。mount 给实在的固定或配合对象 ID。先做有尺寸的简化占位，写明尺寸为假设，不可用整机尺寸代替。采购、程序、装配均沿用 ID。严禁把型号、临时包络或假设冒充用户硬要求。
build 时把机内件占位或真实模型和支撑一起建出来。按最新的选款与有来源的接口调整尺寸、位置、固定结构、线口和外形，超出预留要重排并更新 layout，重新读回再核查。工艺和外观冲突时按 constraints、实测和历史结果自行迭代，保留刚性约束。参考 decisions 里已发生的问题，不重复无效尝试。
初稿中 role=other 的暂定辅料若从未建模或绑定、已改为随线或套件供应，可在新 layout 的 slots 中移出，并在同级 supplies 数组逐一写 {"part":"原占位ID","line":清单行号从1开始,"name":"该行原名","access":"实际安装位置、预留及试装要求"}。多个线端可对应同一套。不可直接删 ID、漏掉用量或取消接线与工具检查。后续保留 supplies，重新建模才可转回 slots。
整机最终稿应同时有外部形态、机构、控制器和执行器、驱动与运动件的连接、装入路径、实用清单、供电、控制和制作检查。非外购自制件逐一填 prints。动画和控制输出绑定同一关节，写清传动、安装基准、包络、接插件和紧固方式。未知电流或尺寸可明确标假设供数字试算，禁止当作已选定规格。先推进能独立完成的工程部分，采购中断仍可做带假设的整机试装稿；不以缺少商家信息为由跳过内部件、接线和程序。查看 coordination.gaps，补齐或修正，只有外部待验项保留为 pending。无此整机需求时 layout 可为空。
按 coordination.sizing 中对应版本、款式的可信外形值更新局部模型。器件自身尺寸按长宽高对应局部 XYZ，改变装入方向用 rotation；安装预留按旋转后的世界 XYZ。不要按商品标题推测尺寸，也不要缩小实物来消除冲突。按外形变化重新调整配合零件和装入方向。
以 coordination.constraints 为先，layout.adjustable 和旧经验不能解除用户的锁定。遇到 layout_conflicts 先重排机内朝向、位置、支撑、走线和装入路径，更新预留后构建复查。预留筛查不等于实物无解，不能据此停工或放宽锁定。实际复查后仍需用户取舍时，说明冲突的数值、已试方案和可选项。
随主件提供的机内附件仍单独建模并分配 ID，在该附件 slot 加 included_with 指向主件的采购 ID，主件清单中写明需随附的内容，不重复计购。包装内容未核实前标记为待核对。
已有 source 清单时，最终答复 purchases 留空，系统沿用已检查的清单和选型。变更数量、物料、规格或配套方式应显式提交 source 并再次复核。
用户本轮明确点名零件 ID 改为打印时，独立且未绑定接口的非机电 other 采购件可转为打印件。用 source 的 purchase_mode=replace 提交移除该采购行的整单，同时从 layout.slots 删除该占位。不要改成 supplies。保留同一零件 ID 的装配实体、承托和原有 mates，加入 systems.prints 重新试切。原图纸、实测接口和配套件不能这样解除。
按 coordination.recheck 核对选型变化影响的零件及检查。仅当具备确切的尺寸证据且原局部尺寸有偏差时才能修正外购占位的几何，保留其他尺寸以及原有配合检查。外部资产保持原样。只从 decisions 中借鉴同项目、同接口的数字复查结果，不当成实物经验。
"""


GUIDE+="""
只在明确要求保留整块长方体空间时给相应 slot 加 require_box:true。一般器件的 size 是预计包络，凸轴与舵盘等配合处允许各自的长方体交叠。禁止为了通过复查撤掉或缩小已承诺的完整空间。
看 coordination.reserve_checks。固定零件不动，试把各轴余量分到两边。center_blockers 是居中时占位的零件，extra_min_mm 和 extra_max_mm 是可行试排向世界 XYZ 负向和正向分配的余量。shared_with 表示重复使用，不能同时承诺。obstructed 只说明试过的分配受阻，unknown 表示没有结论。对照真实凸起、紧固和插接需求再判断。先保留已锁外观与已核实器件，比较余量方向、姿态、支架及相邻件的连带影响。必要时修改设计重新构建。试排没有证明位于壳内、装入可行或能运动。decisions 中的旧试排仅作历史参考。
"""+m1_mounting.GUIDE+m1_support.GUIDE


def _brief(work):
    return "\n".join(work.get("requests",[]))


def needed(work):
    if work.get("readonly") or (work.get("manual") is not None and not work.get("rebuild_origin")):
        return False
    if work.get("layout"):
        return True
    text=_brief(work)
    if re.search(r"(?:仅|只)(?:做|要|画|设计|建模)(?:外观|外形|结构|机械|模型|外壳)|不用(?:电路|控制)|不含电器|纯机械",text):
        return False
    powered=re.search(r"舵机|伺服|马达|电机|通电|控制板|驱动板|电动|USB.{0,4}供电|按(?:一|下|动|键)|按钮|servo|motor|pushbutton",text,re.I)
    action=re.search(r"摆动|上下摆|左右摆|摆.{1,3}[下次]|挥|拍动|扇动|来回|转动|旋转|摇|往返|升降|移动|点头|开合|回位|伸缩|运动|复位|回到|回原|抬起|动作|wag|wave|flap|swing|rotate",text,re.I)
    return bool(powered and action and re.search(r"做|制作|设计|生成|装配|搭建|打印|建模|开发|build|make|design",text,re.I))


def expected_cycles(work):
    words={"一":1,"二":2,"两":2,"三":3,"四":4,"五":5,"六":6,"七":7,"八":8,"九":9,"十":10,"十一":11,"十二":12}
    text=_brief(work)
    prior=work.get("prior_cycles")
    if not prior and not re.search(r"按|按钮|触发|轻触",text):
        return None
    matches=re.findall(r"(?:挥|扇|拍|转|摇|点头|摆|来回|往返|运动|重复|动作|开合|升降)[^\d一二两三四五六七八九十，。；\n]{0,9}(\d{1,3}|十[一二]|[一二两三四五六七八九十])\s*(?:下|次|个周期)",text)
    if prior and not matches:
        matches=re.findall(r"(?:每次|每按一次|挥动次数|往返次数|摆动次数)(?:改成|改为|调整为|设为)?\s*(\d{1,3}|十[一二]|[一二两三四五六七八九十])\s*(?:下|次|个周期)",text)
    return (words.get(matches[-1]) or int(matches[-1])) if matches else prior


def inherit(work,active,order,*,workshop=None):
    """Keep the checked baseline across a revision, without copying SKU verdicts."""
    if active.get("project") and work.get("project") and active["project"]!=work["project"]:
        return
    if active.get("project"):
        work["project"]=active["project"]
    prior=active["integration"]
    if prior.get("project") and prior["project"]!=work.get("project"):
        return
    work["layout"]=deepcopy(prior["layout"])
    work["lessons"]=m1_history.inherit(work,active,_references(prior))
    work["layout_history"]=deepcopy(prior.get("decisions",[])[-8:])
    # A checked placement is a baseline for comparison, never proof that
    # the same SKU, interface or physical fit is current in the next revision.
    work["integration"]={"slots":deepcopy(prior.get("slots",[]))}
    if (active.get("project") and type(active.get("revision")) is int and
            active["revision"]==prior.get("revision")==work.get("revision")):
        work["integration"].update(revision=active["revision"],project=active["project"])
    work["prior_mates"]=deepcopy(active.get("design",{}).get("mates",[]))
    work["prior_motion"]=deepcopy(active.get("design",{}).get("motion") or {})
    work["prior_control"]=deepcopy((active.get("design",{}).get("systems") or {}).get("control") or {})
    work["prior_cycles"]=prior.get("expected_cycles")
    work["checked_shapes"]=_shape_keys(active.get("design",{}))
    protected=set(active.get("interfaces",{}))
    for record in active.get("facts",[]):
        if isinstance(record,dict):
            protected.update(record.get("parts",[]))
            if record.get("part"):
                protected.add(record["part"])
    if protected:
        work["protected_interfaces"]=sorted(protected)
    from .m2_purchase import scope
    previous_requests=[r["text"] for r in active.get("requirements",[]) if r.get("text")]
    work["prior_two_sided_return"]=prior.get("two_sided_return",m1_motion_intent.requested({"requests":previous_requests}))
    work["prior_platforms"]=scope(previous_requests)
    from . import m2_order
    if m2_order.from_offline(order,active):
        work["prior_platforms"]=list(order["platforms"])
        # Existing evidence is reusable without another website visit.
        # Mentioning the selected product is not a request to browse again.
        if not re.search(r"联网|上网|在线检索|查价|(?:搜索|检索|重查|再查|刷新|查找|重新选型)|"
                         r"(?:去|在|用|到)(?:淘宝|天猫|京东)(?:搜|查|找|比选|选购)",_brief(work)):
            work["offline"]=True
    if (prior.get("offline") or (order and order.get("offline") and order.get("revision")==work["revision"])) and not re.search(
            r"联网|网购|淘宝|京东|查价|上网|在线检索",_brief(work)):
        work["offline"]=True
    if not order or order.get("revision")!=work["revision"] or not order.get("items"):
        return
    # Only the bill checked with this design can seed another engineering
    # revision. A later consultation can have its own, unrelated bill.
    items=order["items"]
    if "bill_hash" in prior:
        if prior["bill_hash"]!=_bill_hash(items):
            return
    else:
        # Only accept the manifest-verified workshop of this release. It did
        # not record query text or pinned models, so do not inherit those.
        if (not workshop or not active.get("project") or workshop.get("project")!=active["project"]
                or workshop.get("revision")!=work["revision"] or active.get("revision")!=work["revision"]
                or order.get("source_revision")!=active.get("base")):
            return
        from .m6_workshop import _buy
        fields=("line","name","part","needed","selection_note","requirements")
        def rows(data):
            return [[r.get(f) for f in fields] for r in data]
        if rows(_buy(dict(source_items=items),active["base"]))!=rows(workshop.get("buy",[])):
            return
        items=[dict(part=r["part"],name=r["name"],quantity=r["needed"],query=r["name"],
                    detail=r["selection_note"],specs=r["requirements"],specified="") for r in workshop["buy"]]
    work["source_items"]=[{**deepcopy(r),"urls":[]} for r in items]


def _bill_hash(items):
    return digest([[row.get(k) or "" for k in ("part","name","quantity","detail","query","specs","specified")] for row in items])


def material_inputs(items):
    """Keep design inputs only. No offers, channel grants, stock or proof of purchase."""
    keys=("part","name","quantity","detail","query","specs","specified")
    return [{**{k:deepcopy(row[k]) for k in keys if k in row},"line":i,"urls":[]}
            for i,row in enumerate(items,1)]


def local_materials(active,workshop=None):
    """Read a manifest-verified release with shopping disabled. Require the full ordered digest."""
    from .m2_purchase import scope
    prior=active.get("integration") or {}
    if (not prior.get("bill_hash") or not active.get("trial",{}).get("available")
            or not active.get("project") or prior.get("project")!=active["project"]
            or prior.get("revision")!=active.get("revision")
            or scope([r["text"] for r in active.get("requirements",[]) if r.get("text")])):
        return []
    items=prior.get("local_materials")
    if items is None:
        # Older releases have the design notes in the workshop and technical
        # queries in the sourcing ledger. Never guess a missing or ambiguous row.
        if (not workshop or workshop.get("project")!=active["project"]
                or workshop.get("revision")!=active.get("revision")):
            return []
        items=[]
        sources=active.get("resources",{}).get("sourcing",{})
        for i,row in enumerate(workshop.get("buy",[]),1):
            if row.get("line")!=i:
                return []
            candidates=[s for s in sources.values() if s.get("name")==row.get("name")
                        and s.get("part","")==row.get("part","") and s.get("line") in (0,i)]
            candidates=[s for s in candidates if s["line"]==i] or candidates
            if len(candidates)!=1:
                return []
            source=candidates[0]
            items.append(dict(part=row.get("part",""),name=row.get("name"),quantity=row.get("needed"),
                              detail=row.get("selection_note"),query=source.get("query"),
                              specs=source.get("specs"),specified=source.get("specified","")))
    if not items or _bill_hash(items)!=prior["bill_hash"]:
        return []
    return material_inputs(items)


def _shape_keys(design):
    return {p["id"]:digest([p.get(k) for k in ("code","offset","rotation")]) for p in design.get("parts",[])}


def normalize(raw):
    if isinstance(raw,str):
        if len(raw)>12000:
            raise ValueError("layout 过长")
        raw=json.loads(raw)
    obj(raw,"strategy reason adjustable slots supplies","布局")
    if raw.get("strategy") not in ("form_first","hardware_first","parallel"):
        raise ValueError("layout.strategy 需要 form_first、hardware_first 或 parallel")
    slots=[]
    for value in seq(raw.get("slots"),16,"预留空间",1):
        obj(value,"part role size mount access included_with feature_links require_box base_support","器件预留")
        part=ident(value.get("part"))
        mount=ident(value.get("mount"))
        if part==mount or any(x["part"]==part for x in slots):
            raise ValueError("器件 ID 不可重复或固定到自身")
        role=value.get("role")
        if role not in ("controller","actuator","input","sensor","driver","supply","other","polarized_capacitor"):
            raise ValueError("预留空间需要明确器件功能")
        size=[num(v,"预留尺寸 mm",.01,10000) for v in seq(value.get("size"),3,"XYZ 预留尺寸",3)]
        slots.append(dict(part=part,role=role,size=size,mount=mount,access=label(value.get("access"),400)))
        if type(value.get("require_box",False)) is not bool:
            raise ValueError("require_box 必须为布尔值")
        if value.get("require_box"):
            slots[-1]["require_box"]=True
        if "base_support" in value:
            slots[-1]["base_support"]=m1_support.normalize(value["base_support"],part,mount)
        if "feature_links" in value:
            slots[-1]["feature_links"]=m1_mounting.links(value["feature_links"],part)
        if value.get("included_with"):
            kit=ident(value["included_with"])
            if kit==part:
                raise ValueError("配套件不能指向自身")
            slots[-1]["included_with"]=kit
    bundled={s["part"] for s in slots if "included_with" in s}
    if any(s.get("included_with") in bundled for s in slots):
        raise ValueError("配套件应指向独立采购的主件")
    layout=dict(strategy=raw["strategy"],reason=label(raw.get("reason"),500),
                adjustable=label(raw.get("adjustable"),400),slots=slots)
    ids={row["part"] for row in slots}
    for row in seq(raw.get("supplies",[]),32,"未建模辅料"):
        obj(row,"part line name access","辅料清单对应")
        pid=ident(row.get("part"))
        if pid in ids or any(pid in (s["mount"],s.get("included_with")) for s in slots):
            raise ValueError(f"{pid} 仍有实体、安装或配套关系，不能同时转为未建模辅料")
        ids.add(pid)
        layout.setdefault("supplies",[]).append(dict(part=pid,line=num(row.get("line"),"清单行号",1,512,integer=True),
                name=label(row.get("name")),access=label(row.get("access"),400)))
    return layout


def _fixed_slots(work,layout):
    """A temporary accessory sketch has less authority than an actual assembly or interface."""
    locked=set(work.get("fixed_slots",[])) | set(work.get("decision_pins",{})) | set(work.get("checked_shapes",{}))
    locked.update(i["part"] for i in layout.get("slots",[]) if i["role"]!="other" or i.get("feature_links"))
    locked.update(i["part"] for i in work.get("integration",{}).get("slots",[]) if i.get("reference") or i.get("step_mm"))
    for design in (work.get("draft") or {},work.get("repair_scope") or {}):
        locked.update(p["id"] for p in design.get("parts",[]))
        locked.update(p["part"] for p in (design.get("systems") or {}).get("components",[]))
    return locked


def _check_supplies(layout,items,locked,gaps,risks):
    for row in layout.get("supplies",[]):
        pid,line,name=row["part"],row["line"],row["name"]
        item=items[line-1] if 0<line<=len(items) else {}
        if pid in locked:
            gaps.append(f"{pid} 已有实体、接口或电路约束，请恢复其机内占位。")
        elif item.get("name")!=name or not str(item.get("quantity") or "").strip() or re.match(
                r"^\s*(?:[-−]|0+(?:\.0+)?(?=$|[^\d.]))",str(item["quantity"])):
            gaps.append(f"{pid} 的辅料对应失效，请核对第 {line} 行 {name} 的名称及正数量。")
        else:
            risks.append(f"{pid} 随第 {line} 行 {name} 备料，未单独建模。须核对包装和实物试装。"+row["access"])


def update(work,raw):
    if not raw or work.get("readonly") or work.get("manual") is not None:
        return
    layout=normalize(raw)
    prior=work.get("layout")
    scope=digest(work.get("requests",[]))
    if prior and work.get("reserve_scope")==scope:
        promised={s["part"]:s["size"] for s in layout["slots"] if s.get("require_box")}
        for slot in prior["slots"]:
            if slot.get("require_box") and (slot["part"] not in promised or
                    any(a<b for a,b in zip(promised[slot["part"]],slot["size"]))):
                raise ValueError(f"{slot['part']} 本轮已要求预留完整长方体，不能取消或缩小。请调整器件布局或支撑并复查。")
    if prior==layout:
        if any(s.get("require_box") for s in layout["slots"]):
            work["reserve_scope"]=scope
        return
    old={s["part"] for k in ("slots","supplies") for s in (prior or {}).get(k,[])}
    supplies={s["part"] for s in layout.get("supplies",[])}
    locked=_fixed_slots(work,prior or {})
    removed=(old-{s["part"] for s in layout["slots"]}-supplies) | (supplies & locked)
    from . import m6_make_buy
    conversions={}
    for slot in (prior or {}).get("slots",[]):
        pid=slot["part"]
        if pid in removed-supplies and (replacement:=m6_make_buy.requested(work,slot)):
            conversions[pid]=replacement
    removed-=conversions.keys()
    if removed:
        raise ValueError("本轮修改布局需保留器件 ID："+", ".join(sorted(removed))+
                         "。仅从未建模或绑定的暂定 other 辅料可转入 layout.supplies，逐项给出 part、line、name、access。")
    if supplies-old:
        raise ValueError("supplies 仅用于把原有暂定辅料对应到清单，不能增设无来源 ID")
    if conversions:
        work.setdefault("make_instead",{}).update(conversions)
    if any(s.get("require_box") for s in layout["slots"]):
        work["reserve_scope"]=scope
    else:
        work.pop("reserve_scope",None)
    work["fixed_slots"]=sorted(locked | _fixed_slots(work,layout))
    work["layout"]=layout
    _record(work,{"strategy":layout["strategy"],"reason":layout["reason"],
                  "slots":{s["part"]:s["size"] for s in layout["slots"]}})


def _record(work,event):
    log=work.setdefault("layout_history",[])
    log.append(dict(attempt=work.get("attempt",0),revision=work["revision"],**event))
    del log[:-24]


def snapshot(work):
    """No prices, page text or model preferences can stand in for a build receipt."""
    from . import m2_sourcing, m2_study
    studies={}
    for item in work.get("source_items",[]):
        if not (item.get("part") or item.get("line") or item.get("query")):
            continue
        key=m2_sourcing.key(item)
        row=work.get("sourcing",{}).get(key,{})
        study=row.get("study") or {}
        if (not study or not work.get("order_id") or study.get("order")!=work["order_id"]
                or study.get("revision")!=work["revision"] or study.get("binding")!=m2_study.binding(item)):
            continue
        # Even supplies without a mounting envelope can lose engineering
        # evidence while a draft waits. Do not bind the fluctuating price.
        studies[key]=[study.get("binding"),study.get("screen"),study.get("version"),
                      study.get("stage"),bool(study.get("verified")),m2_study.screen_expired(study),
                      [(c.get("url"),(c.get("detail") or {}).get("version"),(c.get("detail") or {}).get("selected"),
                        m2_study.reference_current(study,c.get("detail")))
                       for c in study.get("choices",[])]]
    sources=[work.get("layout"),[[item.get(k) for k in ("part","name","quantity","detail","specs","specified")]
                   for item in work.get("source_items",[])],studies]
    if sizes:=sizing(work):
        sources.append(sizes)
    if work.get("make_instead"):
        sources.append(work["make_instead"])
    if work.get("desktop_sources"):
        sources.append(work["desktop_sources"])
    if work.get("desktop_options"):
        sources.append({"option_references":work["desktop_options"]})
    if m1_motion_intent.requested(work):
        sources.append("two_sided_return")
    return digest(sources)


def _measured_parts(work):
    """Local part measurements apply only to the active pin, never to a merchant variant."""
    from . import m2_fit
    result={}
    allowed={s["part"] for s in (work.get("layout") or {}).get("slots",[])}
    for part,link in work.get("decision_pins",{}).items():
        if (part not in allowed or not link.get("binding") or not link.get("scope")
                or not m2_fit.measured_interface(link)):
            continue
        facts=link["facts"]
        if set(facts).intersection(("product_url","variant","model","sku","sku_id")):
            continue
        reported=[]
        for axis,key in zip("xyz",("length","width","height")):
            for field in (key,"size_"+axis):
                for unit in ("mm","cm"):
                    value=facts.get(field+"_"+unit)
                    if type(value) in (float,int):
                        reported.append(dict(key=key,value=value,unit=unit,source="操作者实测 · "+link["version"][:10],
                                             binding=link["binding"],version=link["version"],authoritative=True))
        dimensions=m2_fit._sizes(reported)
        from .m2_requirements import normalize_name
        for name,value in facts.items():
            field,_,unit=name.rpartition("_")
            key=normalize_name(field)
            if key in m1_mounting.NAMES and unit in ("mm","cm") and type(value) in (float,int):
                reported.append(dict(key=key,value=value,unit=unit,source="操作者实测 · "+link["version"][:10],
                                     binding=link["binding"],version=link["version"],authoritative=True))
        features=m2_fit._sizes(reported,m1_mounting.NAMES)
        from . import m1_located
        locations=m1_located.evidence(part,link)
        if {r["key"] for r in locations}.intersection(features):
            raise ValueError("同一零件的分处测量和未定位的同类读数不能混用。")
        if dimensions or features or locations:
            result[part]=dict(version=link["version"],binding=link["binding"],selected="本项目实测件",
                              dimensions=dimensions,status="measured")
            if features:
                result[part]["features"]=features
            if locations:
                result[part]["locations"]=locations
    return result


def sizing(work):
    """One confirmed candidate can constrain a reference model. Keep alternatives separate."""
    from .m2_study import binding, offer_expired, reference_current
    from . import m2_fit
    data={}
    seen=set()
    for item in work.get("source_items",[]):
        pid=item.get("part")
        if not pid:
            continue
        if pid in seen:
            data.pop(pid,None)
            continue
        seen.add(pid)
        key=("line:"+str(item["line"])) if item.get("line") else "part:"+pid
        study=work.get("sourcing",{}).get(key,{}).get("study") or {}
        interface=work.get("decision_pins",{}).get(pid)
        review=study.get("review") or {}
        if review.get("choice_basis") and not m2_fit.current_choice(study):
            continue
        if ("decision_pins" in work and (interface or review.get("interface_basis"))
                and not m2_fit.current_review(study,interface)):
            continue
        if (study.get("revision")!=work["revision"] or not work.get("order_id") or
                study.get("order")!=work["order_id"] or study.get("binding")!=binding(item)
                or study.get("stage")!="read"):
            continue
        choices=[]
        verified=any(c.get("review",{}).get("status")=="verified" for c in study.get("choices",[]))
        for c in study.get("choices",[]):
            result=c.get("review",{})
            detail=c.get("detail") or {}
            if verified and result.get("status")!="verified":
                continue
            if (result.get("status") not in ("verified","blocked") or not (result.get("dimensions") or result.get("features") or result.get("locations"))
                    or not detail.get("selected") or detail.get("stale") or detail.get("search_expired") or not detail.get("version")):
                continue
            if (not reference_current(study,detail)
                    or offer_expired(study,detail) and not m2_fit.current_review(study,interface)):
                continue
            choices.append(dict(version=detail["version"],selected=detail["selected"],
                                dimensions=result.get("dimensions",{}),status=result["status"]))
            if result.get("features"):
                choices[-1]["features"]=result["features"]
            if result.get("locations"):
                choices[-1]["locations"]=result["locations"]
        if len(choices)==1:
            data[pid]=choices[0]
    # A local pinned part is the physical design basis. This does not
    # verify the model, dimensions or availability of any store listing.
    from . import m2_drawing
    data.update(m2_drawing.sizing(work))
    data.update(_measured_parts(work))
    return data


def _dependencies(work,key):
    """Propagate through the driven group and kit, stopping at shared supports."""
    design=work.get("draft") or {}
    slots=(work.get("layout") or {}).get("slots",[])
    mates=[*work.get("prior_mates",[]),*design.get("mates",[])]
    coupled=[{s["part"],s["included_with"]} for s in slots if s.get("included_with")]
    moving=set()
    for motion,control in ((work.get("prior_motion") or {}, work.get("prior_control") or {}),
                           (design.get("motion") or {}, (design.get("systems") or {}).get("control") or {})):
        joints=motion.get("joints",[])
        outputs=control.get("outputs",[])
        # Match the single unambiguous servo assignment in m6_control._link_motion.
        unique=(len(joints)==1 and sum(o.get("kind")=="servo" for o in outputs)==1
                and joints[0].get("kind")=="rotate" and joints[0].get("law")=="sine"
                and not any("joint" in o for o in outputs))
        for i,joint in enumerate(joints):
            group=set(joint["parts"])
            moving.update(group)
            group.update(o["part"] for o in outputs if o.get("joint")==i or
                         (unique and o.get("kind")=="servo"))
            coupled.append(group)
    chain={key}
    impacted=set()
    visited=set()
    while chain-visited:
        active=chain-visited
        visited.update(active)
        impacted.update(active)
        for group in coupled:
            if active & group:
                chain.update(group)
        for row in slots:
            if row["part"] in active:
                impacted.add(row["mount"])
            if row["mount"] in active:
                chain.add(row["part"])
        for m in mates:
            pair={m["a"],m["b"]}
            if active & pair:
                impacted.update(pair-moving)
                chain.update(pair & moving)
    return sorted(impacted)


def _references(integration):
    return {s["part"]:s["reference"] for s in integration.get("slots",[]) if s.get("reference")}


def _changes(work,previous,current,interfaces=()):
    affected={}
    for key in sorted(set(previous)|set(current)|set(interfaces)):
        if previous.get(key)==current.get(key) and key not in interfaces:
            continue
        affected[key]=dict(parts=_dependencies(work,key),before=previous.get(key),after=current.get(key),
                           review=["安装空间","固定及轴孔","装入和运动","走线","打印件与清单"])
    return affected


def recheck(work):
    """Live planner feedback is relative to the most recently checked draft."""
    return _changes(work,_references(work.get("integration",{})),sizing(work))


def _drive_requirements(report):
    """Use the bound servo output, never the mere presence of a moving part."""
    motion=(report.get("design") or {}).get("motion") or {}
    systems=report.get("systems") or {}
    joints=motion.get("joints",[])
    outputs=(systems.get("firmware") or {}).get("outputs",[])
    loads=(systems.get("drive_load") or {}).get("channels",[])
    result={}
    for output in outputs:
        pid=output.get("part")
        index=output.get("joint")
        if (output.get("kind")!="servo" or not pid or type(index) is not int
                or not 0<=index<len(joints) or sum(c.get("part")==pid for c in outputs)!=1):
            continue
        joint=joints[index]
        if joint.get("kind")!="rotate" or joint.get("law")!="sine":
            continue
        target={k:joint.get(k) for k in ("range","phase","cycles")}
        target.update(period_s=motion.get("period_s"),time_law=joint.get("time_law","uniform"))
        bound=[c for c in loads if c.get("part")==pid and c.get("pin")==output.get("pin")
               and c.get("joint")==index]
        if len(bound)==1:
            for key in ("peak_speed_deg_s","seconds_per_60deg","peak_accel_rad_s2"):
                target[key]=bound[0].get(key)
        result[pid]=target
    return result


def release_recheck(work,active,report,changed_interfaces):
    """A draft, even one checked twice, never replaces the published baseline."""
    if not active.get("revision"):
        return {}
    if (active["revision"]!=report["base"] or
            (active.get("project") and active["project"]!=report["project"])):
        raise ValueError("选型复核必须对照同一工程的上一交付版。")
    prior=active.get("integration") or {}
    checked=report.get("integration") or {}
    for source,scope in ((active,prior),(report,checked)):
        if (scope.get("revision",source["revision"])!=source["revision"]
                or scope.get("project",report["project"])!=report["project"]):
            raise ValueError("待比较的器件依据与本次工程或版本不符。")
    design=active.get("design") or {}
    # Preserve both old and new links, including a removed kit or switched mount.
    layout={"slots":[*(prior.get("layout") or {}).get("slots",[]),
                     *(checked.get("layout") or {}).get("slots",[])]}
    scope=dict(work,draft=report["design"],layout=layout,prior_mates=design.get("mates",[]),
               prior_motion=design.get("motion"),prior_control=(design.get("systems") or {}).get("control"))
    old_refs,new_refs=_references(prior),_references(checked)
    changes=_changes(scope,old_refs,new_refs,changed_interfaces)
    if design.get("motion")!=report["design"].get("motion"):
        old_drives,new_drives=_drive_requirements(active),_drive_requirements(report)
        for pid in sorted(old_drives.keys()|new_drives.keys()):
            old,new=old_drives.get(pid),new_drives.get(pid)
            if old==new:
                continue
            if pid not in changes:
                changes[pid]=dict(parts=_dependencies(scope,pid),before=old_refs.get(pid),
                                  after=new_refs.get(pid),review=[])
            item=changes[pid]
            item.update(drive_before=old,drive_after=new)
            item["review"].extend(["实际供电下的带载速度和扭矩","启动与停止时的支承","空载方向和行程"])
    for key,item in changes.items():
        item["base"]=active["revision"]
        item["reasons"]=[]
        if item["before"]!=item["after"]:
            item["reasons"].append("选型依据已撤回" if not item["after"] else
                                   "新增选型依据" if not item["before"] else "选型依据已变化")
        if key in changed_interfaces:
            item["reasons"].append("接口依据已变化")
            item["interface_before"]=active.get("interfaces",{}).get(key,{}).get("version")
            item["interface_after"]=report.get("interfaces",{}).get(key,{}).get("version")
        if "drive_after" in item:
            speeds=[(item[k] or {}).get("seconds_per_60deg") for k in ("drive_before","drive_after")]
            reason="驱动动作要求已变化"
            if all(isinstance(s,(float,int)) and s>0 for s in speeds) and speeds[0]!=speeds[1]:
                reason+=f"，每 60° 的带载速度筛选条件由 {speeds[0]:.4g} 秒改为 {speeds[1]:.4g} 秒或更快"
            item["reasons"].append(reason)
    return changes


def resize_targets(work):
    """Permit only a documented correction, never freeing other envelope axes."""
    targets={}
    by_id={r["part"]:r for r in work.get("integration",{}).get("slots",[])}
    confirmed=sizing(work)
    for pid,ref in confirmed.items():
        local=by_id.get(pid,{}).get("local_mm")
        if not local:
            continue
        target=[ref["dimensions"].get(k,{}).get("mm",local[i]) for i,k in enumerate(("length","width","height"))]
        pin=by_id.get(pid,{})
        revise_features=(any(r["status"]=="fail" for r in pin.get("mounting",[])) or
                         any(pin.get("reference",{}).get("features",{}).get(k)!=v
                             for k,v in ref.get("features",{}).items()) or
                         bool(ref.get("locations") and ref["locations"]!=pin.get("reference",{}).get("locations")))
        if revise_features or any(abs(a-b)>.001 for a,b in zip(local,target)):
            targets[pid]=target
    for pid,pin in m1_user_envelope.resize_pins(work,by_id):
        dims=pin["local_mm"]
        known=confirmed.get(pid,{}).get("dimensions",{})
        if any(k in known and abs(known[k]["mm"]-dims[i])>.001
               for i,k in enumerate(("length","width","height"))):
            # An incompatible measured part or SKU cannot be reshaped to fit.
            targets.pop(pid,None)
        elif pin["status"]=="mismatch" or pid in targets:
            targets[pid]=dims.copy()
    return targets


def validate_resize(work,design,measured):
    old={p["id"]:p["code"] for p in work["repair_scope"]["parts"]}
    fresh={p["id"]:p["code"] for p in design["parts"]}
    for pid,target in resize_targets(work).items():
        if old.get(pid)==fresh.get(pid):
            continue
        actual=measured["parts"].get(pid,{}).get("local_size",[])
        if len(actual)!=3 or any(abs(a-b)>.001 for a,b in zip(actual,target)):
            raise ValueError(f"{pid} 尺寸修正与对应款式或原有未改轴不符，局部 XYZ 应为 {target} mm。")


def _layout_guidance(work,report,current,sizes):
    """Screen only the allocation. This is never an acceptance or publication gate."""
    version=report.get("revision")
    bound=bool(work.get("project") and report.get("project")==work["project"] and type(version) is int)
    same=bound and current and version==work["revision"]+1
    if same:
        basis="current_draft"
    elif bound and version==work["revision"]:
        basis="published_baseline"
    elif report.get("slots"):
        basis="previous_check"
    else:
        basis="none"
    limits={}
    if policy:=work.get("appearance_preservation"):
        limits["appearance_preservation"]=deepcopy(policy)
    if locks:=(work.get("visual") or {}).get("locks"):
        limits["view_locks"]=deepcopy(locks)
    if measured:=sorted(pid for pid,v in sizes.items() if v.get("status")=="measured"):
        limits["measured_parts"]=measured
    if limits:
        limits["priority"]="保留已锁定的外观范围和已绑定实测值。旧布局可调整项及历史建议与这些约束冲突时作废。"

    records={r["part"]:r for r in report.get("slots",[])}
    conflicts=[]
    for slot in (work.get("layout") or {}).get("slots",[]):
        pid=slot["part"]
        reserved=slot.get("size")
        if not reserved:
            continue
        row=records.get(pid,{})
        ref=sizes.get(pid,{})
        dimensions=ref.get("dimensions",{})
        local=[dimensions.get(k,{}).get("mm") for k in ("length","width","height")]
        # Only the checked pose can tell us the actual world envelope. Even a
        # current STEP might still model the old component rather than the pin.
        step=row.get("step_mm") if same and row.get("size")==reserved else None
        evidence=dict(part=pid,mount=slot.get("mount"),reserved_mm=reserved)
        if dimensions:
            evidence.update(local_mm=local,source=ref["status"],version=ref["version"])
        if step and any(a>b+.001 for a,b in zip(step,reserved)):
            conflicts.append(dict(**evidence,kind="step_overrun",step_mm=step,
                                  reason="本轮 STEP 在当前装入姿态超过预留。先核实模型与器件尺寸一致，再重排。"))
            continue
        known=sorted((v for v in local if v is not None),reverse=True)
        if not known:
            continue
        actual=row.get("local_mm")
        if step:
            if not actual or len(actual)!=3 or row.get("reference")!=ref:
                conflicts.append(dict(**evidence,kind="pending_readback",
                                      reason="同版 STEP 尚缺与当前接口对应的局部尺寸读回，请复核后再判断占位。"))
            elif any(v is not None and abs(a-v)>.001 for a,v in zip(actual,local)):
                conflicts.append(dict(**evidence,kind="model_mismatch",readback_local_mm=actual,
                                      reason="本轮零件局部尺寸与当前依据不符。先校正简模，再按实际姿态复查预留。"))
            continue
        # Match known local dimensions to the largest world axes. Unknown
        # dimensions do not count against fit. Never infer arbitrary-angle
        # or whole-enclosure feasibility from these axis-aligned boxes.
        def exceeds(box):
            return box and any(a>b+.001 for a,b in zip(known,sorted(box,reverse=True)))
        if exceeds(reserved):
            span=hypot(*reserved)
            message=(f"器件已知单轴 {known[0]:g} mm 超出预留对角线 {span:.3f} mm。"
                     if known[0]>span+.001 else "器件已知尺寸与预留沿坐标轴换向后仍不匹配。")
            conflicts.append(dict(**evidence,kind="reservation",reason=message+
                                  "仅筛查设计占位，需重排并读回，不能断定整机装不下。"))
        elif exceeds(row.get("size")):
            conflicts.append(dict(**evidence,kind="pending_readback",previous_mm=row["size"],
                                  reason="已调整旧占位，尚缺与当前器件和预留一致的 STEP 读回。"))
    return dict(constraints=limits,layout_conflicts=conflicts,
                readback_basis=dict(origin=basis,revision=version if bound else None))


def mounting_baseline(work,active):
    if (active and active.get("project") and active.get("project")==work.get("project")
            and type(active.get("revision")) is int and active["revision"]==work.get("revision")):
        return active


def design_tasks(report):
    """Decisions missing from a checked assembly, distinct from physical evidence.

    Read only the structured checker results. A pending check can remain pending
    after a complete design decision, e.g. an unconfirmed pin label or tap.
    """
    from .m6_isolation import known_location
    built=report.get("systems") or {}
    labels={p["id"]:p.get("name") or p["id"] for p in (report.get("design") or {}).get("parts",[])}
    tasks=[]
    for check in (report.get("motion") or {}).get("checks",[]):
        if check["id"].startswith("motion/entry/") and check["status"]=="pending":
            tasks.append(dict(id=check["id"],parts=check["parts"],name=check["name"],
                summary=check["detail"],action="复核先装哪些零件。调整装入起点、装配顺序或外壳开口，从外部重查至装配位。"
                "不可只保留已通过的内部末段，不能把包络重叠当作已证实的实体碰撞。"))
    groups=built.get("fasteners",{}).get("groups",[])
    for row in groups:
        kind=row.get("kind")
        if kind=="other" or row.get("status")=="fail":
            continue
        seats=[]
        for i,hole in enumerate(row.get("holes",[]),1):
            seat=hole.get("head_seat",{})
            if seat.get("method")=="bore_profile" and seat.get("reason")=="undersize":
                seats.append(f"孔 {i} 的头径不能覆盖通孔")
            if seat.get("method")!="step_plane_ring":
                continue
            if seat.get("reason")=="overhang":
                seats.append(f"孔 {i} 悬出 {-seat['edge_margin_mm']:g} mm")
            elif seat.get("reason")=="neighbor":
                seats.append(f"孔 {i} 跨入相邻开口 {-seat['neighbor_margin_mm']:g} mm")
        if seats:
            peers=[r for r in groups if r is row or row.get("line") and r.get("line")==row["line"]]
            linked="、".join(f"{g['a']} 与 {g['b']} 的 {g['count']} 孔" for g in peers)
            bill=f"清单第 {row['line']} 项涉及{linked}。" if row.get("line") else ""
            tasks.append(dict(id="head_seat/"+str(row["mate"]),
                parts=sorted({g[k] for g in peers for k in ("a","b")}),name=f"{row['head']} 的螺钉头承面不足",
                summary=f"{row['head']} 按声明头径 {row['head_diameter_mm']:g} mm 检查，"+"、".join(seats)+"。",
                action=bill+"对照实物依据调整支承或另选有依据的头型。共用规格时复核全部孔，规格不同则拆分清单并核对数量。"
                    "不允许只缩小模型头径、放大外购件或加未核实的垫片。同步检查孔口、承面、螺纹余量和工具。"
                    "先比较可替换的标准件与可制作的局部支承。若依赖外协加工，说明取舍，分别列出毛坯和成品要求。"))
        if conflicts:=row.get("bom",{}).get("head_conflicts"):
            tasks.append(dict(id="head_bill/"+str(row["mate"]),parts=[row["a"],row["b"]],
                name=f"第 {row['line']} 项紧固件规格不一致",summary="。".join(conflicts)+"。",
                action=f"复核清单第 {row['line']} 项及共用它的全部孔。按本版依据统一试选说明、采购条件和设计尺寸，再查承面。"))
        fields=[]
        if not kind:
            fields.append("说明孔组用途。用于紧固时给出头侧、紧固方式、规格、用量、工具和装配顺序")
        else:
            if not row.get("head_tool"):
                fields.append("头侧工具")
            if kind=="bolt_nut" and not row.get("nut_tool"):
                fields.append("反扭工具")
            if not row.get("note"):
                fields.append("装拆顺序")
        if fields:
            a,b=row["a"],row["b"]
            tasks.append(dict(id="fastening/"+str(row["mate"]),parts=[a,b],
                name=f"{a} 与 {b} 的 {row['count']} 孔连接待定",
                summary=f"设计还需确定{labels.get(a,a)}和{labels.get(b,b)}之间 {row['count']} 个孔的用途、装拆方式和所需工具。",
                action=f"在 systems.fasteners 对应 mate={row['mate']} 补充"+"、".join(fields)+
                       "。核对清单与逐孔工具路径。机外预装或侧夹要说明操作条件，保留试装要求。"))
    circuit=built.get("circuit") or {}
    isolation=circuit.get("isolation") or {}
    missing=list(isolation.get("missing",[]))
    for point in isolation.get("points",[]):
        if not known_location(point.get("location")):
            missing.extend(point["part"]+"."+key for key in point["pins"])
    if missing:
        ids=list(dict.fromkeys(p.split(".",1)[0] for p in missing))
        tasks.append(dict(id="disconnect",parts=ids,terminals=missing,name="调试时的断开位置待定（"+"、".join(missing)+"）",
            summary="设计还需确定"+"、".join(labels.get(pid,pid) for pid in ids)+"在调试时从哪里拔开，以及怎样接回。",
            action="在 systems.isolation 规划这些端子的可拔接头和开盖后操作位置，核对本版物料行和用量。"
                   "仅设计连接方式，未知的实物端子标记填待核。"))
    for tap in circuit.get("wire_plan",{}).get("capacitor_branches",[]):
        if tap.get("side") not in ("device","supply"):
            a,b=tap["part"],tap["target"]
            tasks.append(dict(id="tap/"+a,parts=[a,b],name=f"{a} 相对 {b} 接头的分支侧待定",
                summary=f"设计还需确定{labels.get(a,a)}接在{labels.get(b,b)}插头的哪一侧，明确拔开后哪条支路仍连接电容。",
                action=f"核对接线说明和隔离方案，在 {a} 组件填 tap_side（supply 或 device），"
                       "写明两极接点及拔开后仍连接的回路。实物极性、残压待验。"))
    return tasks


def reserve_current(work,report):
    if not report.get("reserve_checks"):
        return True
    return (report.get("project")==work.get("project") and report.get("revision")==work["revision"]+1 and
            report.get("reserve_key")==m1_reserve.key(work.get("draft"),work))


def context(work,active=None):
    from . import m1_head_options, m1_fabrication, m1_located, m2_desktop_plan
    hardware=m1_head_options.context(work,active)
    hardware.update(m2_desktop_plan.context(work))
    if m1_motion_intent.requested(work):
        hardware["two_sided_return"]="起点两侧均须有行程，结束回中。按观察方向核对先后顺序，勿从端点起步。"
    if limits:=m1_fabrication.context(work,active):
        hardware["fabrication_limits"]=limits
    if not needed(work):
        tasks=work.get("assembly_tasks",[])
        return {"required":False,**hardware,**({"design_tasks":tasks} if tasks else {})}
    report=work.get("integration",{})
    current=report.get("input_digest")==snapshot(work) and reserve_current(work,report)
    gaps=list(report.get("gaps",[])) if current else []
    if not work.get("layout"):
        gaps.append("由设计方给出器件占位和装入方案，确定外观与结构的取舍。")
    elif not current:
        gaps.append("布局或采购依据尚未反映到已检查装配，请构建当前版本。" if reserve_current(work,report) else
                    "设计、姿态、接口或外观约束已变化，须重新构建并复核预留空间。")
    sizes=sizing(work)
    impact=recheck(work)
    tasks=report.get("design_tasks",[])
    if not current:
        tasks=[t for t in tasks if not t.get("id","").startswith(("reserve_box/","support/","user_envelope/"))]
    if not current and "design_tasks" not in report and mounting_baseline(work,active):
        tasks=design_tasks(active)
    pending={s["part"] for s in report.get("slots",[]) if
             any(c["status"]!="pass" for c in s.get("mounting",[]))}
    if not current or pending:
        adjustments=m1_located.plans(mounting_baseline(work,active),
                {k:v for k,v in sizes.items() if not current or k in pending},work.get("layout"))
        if adjustments:
            hardware["located_fits"]=adjustments
    return dict(required=True,layout=work.get("layout"),gaps=gaps,design_tasks=tasks,
                reserve_checks=m1_reserve.compact(report.get("reserve_checks",[])) if current else [],
                support_checks=report.get("support_checks",[]) if current else [],
                shared_fits=m1_mounting.shared_fits(mounting_baseline(work,active),sizes,work.get("layout")),
                previous_gaps=[] if current else list(report.get("gaps",[])),
                expected_cycles=expected_cycles(work),decisions=work.get("layout_history",[])[-6:],
                sizing=sizes,recheck=impact,lessons=m1_history.recall(work,sizes,impact),
                last_readback=report.get("slots",[]),current=current,
                **hardware,**_layout_guidance(work,report,current,sizes))


def _assembly_tasks(measured,retained):
    """Merge persistent defects with this version's measured hole/route instructions."""
    tasks={t["id"]:t for t in measured
           if t["id"].startswith(("head_seat/","head_bill/","motion/entry/"))}
    for task in retained:
        if task["id"] not in tasks:
            tasks[task["id"]]=task
        elif "metric" in task:
            tasks[task["id"]]["metric"]=task["metric"]
    return list(tasks.values())


def review(work,report,*,stage=None,active=None):
    """Check digital completeness separately from geometry failures and physical unknowns."""
    from . import m1_seat_guard, m1_fabrication
    retained=m1_seat_guard.review(work,report,active)
    measured_tasks=design_tasks(report)
    assembly=_assembly_tasks(measured_tasks,retained)
    assembly.extend(m1_fabrication.tasks(work,report))
    if not needed(work):
        if assembly:
            report["assembly_tasks"]=assembly
        return
    layout=work.get("layout") or {}
    design=report["design"]
    measured=report["measurements"]
    parts=measured["parts"]
    system=design.get("systems",{})
    control=system.get("control") or {}
    gate=control.get("enable") or {}
    motion=design.get("motion",{})
    built=report.get("systems",{})
    firmware=built.get("firmware",{})
    slots=layout.get("slots",[])
    reserved={s["part"]:s for s in slots}
    if any(s.get("require_box") for s in slots):
        # An inherited layout used without an edit also commits this run's
        # empty-box requirements for subsequent automatic repairs.
        work["reserve_scope"]=digest(work.get("requests",[]))
    internal={x["part"] for x in system.get("components",[]) if x.get("role") in ("controller","driver","actuator","polarized_capacitor")}
    internal.update(c["part"] for c in control.get("outputs",[]))
    if gate.get("part"):
        internal.add(gate["part"])
    purchased={i["part"] for i in work.get("source_items",[]) if i.get("part")}
    printed={x["part"] for x in system.get("prints",[])}
    gaps=[]
    risks=[]
    _check_supplies(layout,work.get("source_items",[]),_fixed_slots(work,layout)|set(parts)|internal,gaps,risks)
    trigger=expected_cycles(work)
    if not slots:
        gaps.append("先声明 layout 及各机内器件预留。")
    if not control or not control.get("outputs") or not built.get("circuit") or not firmware.get("generated"):
        gaps.append("补齐供电、驱动、接线和可生成的控制程序。")
    if re.search(r"按钮|按键|按一下|按下|轻触|短按",_brief(work)) and not gate:
        gaps.append("需要把要求的输入开关绑定到控制程序。")
    if trigger is not None and (gate.get("mode")!="once_low" or gate.get("cycles")!=trigger):
        gaps.append(f"单次触发应完整往返 {trigger} 次并停止，检查 control.enable 和动画。")
    if not motion.get("joints") or not report.get("motion"):
        gaps.append("缺少运动件和实际关节采样。")
    elif any(c.get("kind")=="servo" and (c.get("joint_evidence") or {}).get("timing")!="pass"
             for c in firmware.get("outputs",[])):
        gaps.append("舵机与关节需要绑定并通过周期检查。")
    if not motion.get("insertions"):
        gaps.append("至少为一个关键器件声明实际装入方向和阻挡件，检查装入路径。")
    if internal-set(reserved):
        gaps.append("补充器件预留和安装方案："+", ".join(sorted(internal-set(reserved))))
    if not work.get("source_items") and not work.get("offline") and not re.search("自备|已有全部|不(?:需|用|要)(?:采购|查价|购买|检索)",_brief(work)):
        gaps.append("提交外购物料清单与平台检索，保留未核实项。")
    bundled=set()
    bill=[r for r in work.get("source_items",[]) if r.get("part")]
    from .m6_systems import capacitor_candidate
    roles={x["part"]:x.get("role") for x in system.get("components",[])}
    for pid,slot in reserved.items():
        if slot["role"]=="polarized_capacitor" and roles.get(pid)!="polarized_capacitor":
            gaps.append(f"{pid} 按有极性并联电容占位，须用同一 ID 声明耐压、并联对象及正负端接线。")
    for row in bill:
        pid=row["part"]
        if capacitor_candidate(row.get("name","")) and pid not in roles:
            if re.search(r"电解电容|有极性电容|钽电容|electrolytic capacitor",row["name"],re.I):
                gaps.append(f"{pid} 为独立电容，尚未纳入电路。复核类型，按设计声明并联关系、极性和耐压假设，核实前勿通电。")
            else:
                risks.append(f"确认 {pid} 的电容类型、连接位置和耐压，不能从名称确定极性。")
    counts=Counter(r["part"] for r in bill)
    invalid={r["part"] for r in bill if re.match(r"^\s*(?:[-−]|0+(?:\.0+)?(?=$|[^\d.]))",str(r.get("quantity","")))}
    for part in sorted(purchased):
        if counts[part]>1 or part in invalid:
            gaps.append(f"{part} 的清单行重复或数量无效，合并为一行并写清需要的正数量。")
    for pid,slot in reserved.items():
        if parent:=slot.get("included_with"):
            if counts[parent]!=1 or parent in invalid or pid in purchased:
                gaps.append(f"{pid} 需要唯一的主件采购行 {parent}，随附件勿重复采购。")
            else:
                bundled.add(pid)
                risks.append(f"核对 {parent} 的所选套餐是否实际包含 {pid} 及所需数量。")
    if (unlisted:=set(reserved)-purchased-bundled) and work.get("source_items"):
        gaps.append("清单需按器件 ID 对应占位，随附件用 included_with，已有物料注明自备："+", ".join(sorted(unlisted)))
    if printed & (internal|purchased|set(reserved)):
        gaps.append("外购件不能列入打印件："+", ".join(sorted(printed & (internal|purchased|set(reserved)))))
    if work.get("make_instead"):
        from . import m6_make_buy
        m6_make_buy.review_conversion(work,active,report,gaps,risks)
    missing=set(parts)-printed-purchased-internal-set(reserved)
    if missing and re.search(r"打印|3D|FDM|print",_brief(work),re.I):
        gaps.append("自制件需声明打印方向及材料，其他件应在清单中："+", ".join(sorted(missing)))
    if not design.get("appearance") and re.search("外观|造型|圆润|圆滚|风格|可爱|造型|仿生|黑白|配色",_brief(work)):
        gaps.append("提供形态意图并核对实际外观视图。")
    slot_report=[]
    confirmed=sizing(work)
    rows=m1_reserve.inspect(stage,report,slots) if slots and (
        stage is not None or any(s.get("require_box") for s in slots)) else []
    if rows:
        risks.append("预留试排仅比较固定姿态的长方体与已建模实体。遮挡不等于实际干涉。须另核壳内范围、装入、运动、插头、线束和公差。")
    elif any(slot.get("access") for slot in slots):
        risks.append("预留尺寸只核对了同版零件外包络。装入方法和插接空间是设计要求，须另核腔体、插头及线束弯折空间。")
    for slot in slots:
        pid,mount=slot["part"],slot["mount"]
        record={**slot,"basis":"设计预留，非实测"}
        slot_report.append(record)
        if pid not in parts or mount not in parts:
            gaps.append(f"{pid} 尚未建模或缺少安装件 {mount}。")
            continue
        actual=parts[pid]["size"]
        local=parts[pid].get("local_size")
        if local:
            record["local_mm"]=[round(v,5) for v in local]
        m1_user_envelope.check(work,report,active,slot,record,gaps)
        # Show the same checked surfaces to the operator as to the reviewer.
        # Do not prefill measurements from the design or treat them as pins.
        from . import m1_located
        if targets:=m1_located.references(pid,report):
            record["fit_references"]=targets
        if pid in confirmed:
            record["reference"]=confirmed[pid]
            if confirmed[pid]["status"]=="drawing":
                record["basis"]="图纸名义尺寸 · "+confirmed[pid]["selected"]+"，未经实测"
            if features:=confirmed[pid].get("features"):
                record["mounting"]=m1_mounting.compare(slot,features,report,gaps)
                risks.extend(m1_mounting.coverage_gaps(slot,features,report))
            if locations:=confirmed[pid].get("locations"):
                record.setdefault("mounting",[]).extend(m1_located.compare(pid,locations,report,gaps,risks))
                drift=[]
                m1_located.preserve(mounting_baseline(work,active),report,pid,confirmed[pid],drift)
                assembly.extend(m1_located.repair_tasks(record,drift))
            for axis,key in enumerate(("length","width","height")):
                value=confirmed[pid]["dimensions"].get(key)
                if not value:
                    continue
                if not local:
                    gaps.append(f"{pid} 缺少局部尺寸读回。")
                elif abs(local[axis]-value["mm"])>.001:
                    gaps.append(f"{pid} 局部{'XYZ'[axis]} 读回 {local[axis]:g} mm，{value['source']} 为 {value['mm']:g} mm。按证据更新器件和配合件后复查。")
        record.update(step_mm=[round(v,4) for v in actual],mount_distance_mm=next(
            (round(x["clearance"],4) for x in measured["pairs"] if {x["a"],x["b"]}=={pid,mount}),None))
        if any(a>b+.001 for a,b in zip(actual,slot["size"])):
            gaps.append(f"{pid} 外形超过原占位，保留实物尺寸，重排并更新预留。")
        if record["mount_distance_mm"] is not None and record["mount_distance_mm"]>2:
            risks.append(f"{pid} 距 {mount} 为 {record['mount_distance_mm']} mm，需核对支撑或紧固件。")
        if not any(i["part"]==pid for i in motion.get("insertions",[])):
            risks.append(pid+" 未单独检查装入路径。")
        if pid not in report.get("interfaces",{}):
            risks.append(pid+" 安装界面与外形需核对具体款式或实测。")
    if firmware and firmware.get("compile",{}).get("status")!="pass":
        risks.append("控制器编译尚未通过。")
    tasks=assembly+[t for t in measured_tasks
                    if not t["id"].startswith(("head_seat/","head_bill/","motion/entry/"))]
    tasks.extend(m1_reserve.tasks(rows))
    tasks.extend(m1_user_envelope.tasks(slot_report))
    two_sided=m1_motion_intent.requested(work)
    if two_sided and (task:=m1_motion_intent.check(report)):
        tasks.append(task)
    supports,support_tasks=m1_support.review(work,report,slot_report,stage,mounting_baseline(work,active))
    tasks.extend(support_tasks)
    gaps.extend(t["summary"] for t in tasks if t["summary"] not in gaps)
    summary=dict(revision=report["revision"],project=report["project"],input_digest=snapshot(work),design_tasks=tasks,
                 layout=layout,slots=slot_report,risks=risks,gaps=gaps,expected_cycles=trigger,
                 two_sided_return=two_sided,
                 decisions=deepcopy(work.get("layout_history",[])),recheck=recheck(work),
                 bill_hash=_bill_hash(work.get("source_items",[])),offline=bool(work.get("offline")),physical="pending")
    if work.get("source_items"):
        from .m2_purchase import scope
        if not scope(work.get("requests",[]),work.get("prior_platforms")):
            summary["local_materials"]=material_inputs(work["source_items"])
    if work.get("make_instead"):
        summary["make_instead"]=deepcopy(work["make_instead"])
    if rows:
        summary.update(reserve_checks=rows,reserve_key=m1_reserve.key(design,work),
                       reserve_assembly_sha256=file_hash(stage/"assembly.step") if stage and (stage/"assembly.step").is_file() else None)
    if supports:
        summary.update(support_checks=supports,support_assembly_sha256=summary.get("reserve_assembly_sha256"))
    summary["lessons"]=m1_history.retained(work.get("lessons",[]),report["project"])
    if report.get("checks"):
        preview={**work,"layout_history":summary["decisions"],"draft":design,"lessons":summary["lessons"]}
        observe(preview,{"checks":report["checks"],"integration":{"gaps":gaps,"project":report["project"],"reserve_checks":rows,
                                                               "revision":report["revision"]}})
        summary["lessons"]=preview["lessons"]
    report["integration"]=summary
    return summary


def observe(work,observation):
    if not needed(work):
        if observation.get("checks") and not observation.get("error"):
            work["assembly_tasks"]=deepcopy(observation.get("assembly_tasks",[]))
        return
    from .m1_completion import comparison_key
    faults=[c["id"] for c in observation.get("checks",[]) if c["status"]=="fail"]
    feedback=observation.get("integration",{})
    if feedback.get("project"):
        if work.get("project") and work["project"]!=feedback["project"]:
            return
        work["project"]=feedback["project"]
    if observation.get("error"):
        faults.append(str(observation["error"])[:190])
        if work.get("integration",{}).get("reserve_checks"):
            work["integration"].pop("input_digest",None)
    last=work.get("layout_history",[])
    previous=next((r for r in reversed(last) if r.get("checked")), {})
    current=faults+feedback.get("gaps",[])
    # A new inspection at the same position in the list is not a repair.
    # Stable legacy IDs still match, but an unqualified old ordinal cannot.
    sizes=sizing(work)
    evidence={c["id"]:m1_history.identity(c,comparison_key(c,work.get("draft")),work,sizes)
              for c in observation.get("checks",[])}
    passed={evidence[c["id"]]:c["id"] for c in observation.get("checks",[])
            if c["status"]=="pass" and evidence[c["id"]]}
    prior_keys=previous.get("failure_keys",{})
    proven=[k for k in previous.get("failures",[]) if prior_keys.get(k,k) in passed]
    recorded=bool(feedback and observation.get("checks") and not observation.get("error"))
    event={"issues":current[:12],"checked":recorded,"failures":faults[:12],
           "resolved":proven if recorded else [],"strategy":(work.get("layout") or {}).get("strategy")}
    if recorded:
        if feedback.get("reserve_checks") and feedback.get("revision")==work["revision"]+1:
            history=[row for row in m1_reserve.compact(feedback["reserve_checks"])
                     if row["status"]!="clear" or row.get("center_blockers") or row.get("shared_with")
                     or row.get("rebalanced_with") or row.get("required")]
            if history:
                event.update(reserve_revision=feedback["revision"],reserve=history[:8])
        changed={k:evidence[k] for k in faults[:12] if k in evidence and evidence[k]!=k}
        if changed:
            event["failure_keys"]=changed
        remapped={k:passed[prior_keys[k]] for k in proven if k in prior_keys and passed[prior_keys[k]]!=k}
        if remapped:
            event["resolved_as"]=remapped
        parts=_shape_keys(work.get("draft") or {})
        prior=work.get("checked_shapes",{})
        event["changed_parts"]=sorted(k for k in parts if k in prior and parts[k]!=prior[k])
        work["checked_shapes"]=parts
        m1_history.record(work,observation["checks"],evidence,sizes,feedback.get("revision",work["revision"]+1))
    _record(work,event)
    if feedback and not observation.get("error"):
        work["integration"]=deepcopy({k:v for k,v in feedback.items() if k not in ("decisions","lessons")})


def outstanding(work):
    if not needed(work):
        return [t["summary"] for t in work.get("assembly_tasks",[])]
    data=context(work)
    return data["gaps"]
