"""Separate electrical nets from declared wiring routes and detachable branches."""
from .m6_isolation import terminal_name
from .m6_types import check


LOGICAL="以下连接只表示接头全部插合时的电气关系。实际接线须另核分线和断开位置，不能按逻辑行数裁线或在负载端直接并线。"
CAP_CHECK="断开全部电源与 USB，按器件说明安全放电并测残压。核对电容两极接在哪一侧，分别确认拔开前后的导通和隔离。拔开负载接头不代表电容已放电。"


def branches(circuit):
    """No connection side can be inferred from a closed-circuit net or free text."""
    required=set(circuit.get("isolation",{}).get("required",[]))
    for pid,p in circuit.get("components",{}).items():
        if p.get("role")!="polarized_capacitor":
            continue
        target=p["parallel_to"]
        if not any(f"{target}.{pin}" in required for pin in ("pos","neg")):
            if "tap_side" in p:
                raise ValueError(f"{pid} 指定分支侧前须声明对应负载的断开位置")
            continue
        yield {"part":pid,"target":target,"side":p.get("tap_side","unknown")}


def branch_links(circuit):
    """Map the logical capacitor-to-load edges, in either drawing direction."""
    out={}
    for b in branches(circuit):
        for port in ("pos","neg"):
            a,z=f"{b['part']}.{port}",f"{b['target']}.{port}"
            out[a,z]=out[z,a]=b
    return out


def _points(circuit):
    iso=circuit.get("isolation",{})
    result={endpoint:None for endpoint in iso.get("required",[])}
    for n,p in enumerate(iso.get("points",[]),1):
        for pin in p["pins"]:
            key=f"{p['part']}.{pin}"
            if key in result:
                result[key]={"point":n,"line":p["line"] if p.get("bound") else None}
    return result


def _ref(row):
    return {key:row[key] for key in ("kind","index","segment")}


def _return_checks(circuit,points):
    """Flag a possible shared board lead, never infer a splice or a pin alias.

    Dry contacts are generated as COM -> controller.GND. Match their last
    relay to the adjacent controller.neg leg in either power drawing direction.
    A shared upstream node, a printed pin name or equal lengths are not enough.
    """
    lengths=circuit["wire_lengths"]
    contacts={r["index"] for r in lengths if r["kind"]=="signal"
              and r["segment"]==0 and r["from"].endswith(".COM")}
    if not contacts:
        return []
    parts=circuit.get("components",{})
    sites={}
    for r in lengths:
        a,b=r["from"],r["to"]
        if r.get("branch") or r["segments"]<2 or ("." in a)==("." in b):
            continue
        endpoint,relay=(a,b) if "." in a else (b,a)
        board,pin=endpoint.split(".")
        if parts.get(board,{}).get("role")!="controller":
            continue
        kind=r["kind"]
        if kind=="signal":
            if pin!="GND" or endpoint!=b or r["index"] not in contacts:
                continue
        elif kind=="power" and pin=="neg":
            wire=circuit["wires"][r["index"]]
            if any(parts.get(wire[k].split(".")[0],{}).get("role")=="polarized_capacitor"
                   for k in ("from","to")):
                continue
        else:
            continue
        site=sites.setdefault((board,relay),dict(board=board,relay=relay,power=[],signal=[],
                              disconnect=points.get(board+".neg"),status="pending"))
        site[kind].append(_ref(r))
    return [s for s in sites.values() if s["power"] and s["signal"]]


def _labels(refs):
    return "、".join(("电源" if x["kind"]=="power" else "信号")+str(x["index"]+1) for x in refs)


def _return_pair(site):
    return _labels(site["power"]+site["signal"])


def return_note(site):
    line=(site["disconnect"] or {}).get("line")
    point=(f"拔开清单第 {line} 行的板端负线" if line else "先确定板端负线的可拔位置与物料，再拔开")
    return (f"{_return_pair(site)} 都经过 {site['relay']} 接到 {site['board']}，可能共用回线。不要据此多接一根线。"
            f"断开全部电源和 USB，确认无残压。对照引脚图核对端子孔位，{point}，测板地与外电负端是否仍导通。"
            "若仍导通，查清绕过断开点的路径并隔离。确认隔离前勿接电脑或通电。")


def plan(circuit,checks=None):
    """Group common runs only when a terminal and an explicit relay match.

    A shared path is never counted as one or several actual pieces of wire.
    Parallel conductors, independent contacts and common bars require confirmation.
    """
    points=_points(circuit)
    taps=list(branches(circuit))
    groups={}
    for i,r in enumerate(circuit["wire_lengths"]):
        a,b=r["from"],r["to"]
        # Two relays may carry several unrelated circuits. Never equate
        # their bare part IDs to an electrical port or join different nets.
        shared=not r.get("branch") and r["segments"]>1 and (("." in a)!=("." in b))
        key=(r["kind"],a,b) if shared else i
        group=groups.setdefault(key,{"from":a,"to":b,"refs":[],
            "route":"via" if r["segments"]>1 else "logical",
            "disconnects":{k:points[k] for k in (a,b) if k in points}})
        if r.get("branch"):
            group["branch"]=r["branch"]
        group["refs"].append(_ref(r))
    rows=list(groups.values())
    common=[r for r in rows if len(r["refs"])>1]
    returns=_return_checks(circuit,points)
    if checks is not None:
        for site in returns:
            board,relay=site["board"],site["relay"]
            check(checks,f"wire/return/{board}/{relay}","板端回线与断开点",None,
                  f"{_return_pair(site)} 经同一中继 {relay} 接到 {board}.neg 和 {board}.GND。"
                  "两处是否共线、拔开后能否隔离仍须实测。",[board,relay])
        if common:
            relays=list(dict.fromkeys(p for r in common for p in (r["from"],r["to"]) if "." not in p))
            check(checks,"wire/common","共用路径与分线端子",None,
                  "逐孔核对端子是否内部共通、载流能力及每孔允许线数。重复路径不代表要多接一根线。",relays)
        for b in taps:
            check(checks,"wire/tap/"+b["part"],b["part"]+" 电容分支与断开侧",None,
                  _side(b)+" "+CAP_CHECK,[b["part"],b["target"]])
    return dict(status="pending",segments=rows,capacitor_branches=taps,
                **({"return_checks":returns} if returns else {}))


def _side(b):
    return {"unknown":"接线表未标明分支侧。按对应接头图和设计说明核对，两极接点未确定前停止接线。",
            "supply":"设计为接头的电源侧，拔开接头后电容仍接外电支路。",
            "device":"设计为接头的负载侧，拔开接头后电容仍接负载。"}[b["side"]]


def blocker(circuit):
    data=circuit.get("wire_plan",{})
    warnings=[]
    if any(b["side"]=="unknown" for b in data.get("capacitor_branches",[])):
        warnings.append("电容分支接在可拔接头的哪一侧仍须核对。确认两极接点和断开后的回路前，请勿接线或通电。")
    warnings.extend(_return_pair(s)+" 可能共用板端回线。按分段接线表核对断开点，确认隔离前勿接电脑或通电。"
                    for s in data.get("return_checks",[]))
    return " ".join(warnings) or None


def guide(circuit,md):
    data=circuit.get("wire_plan")
    if not data:
        return []
    runs=data["segments"]
    rows=[r for r in runs if r["route"]=="via" or r["disconnects"] or r.get("branch")]
    if not rows and not data["capacitor_branches"]:
        return []
    out=["","### 分段接线与断开点","",
         "先断开全部电源和 USB。中继只表示经过的零件，实际孔号、内部是否共通和线数须对图并断电测通。"
         "相同路径合并展示，接线前确认共用一根线还是分别走线。核对每孔允许线数、线径和总电流。", ""]
    for b in data["capacitor_branches"]:
        out.append(f"- {b['part']} 与 {b['target']} 同极并联。"+_side(b)+" 不可把到负载的距离用作分支引线长度。")
    if data["capacitor_branches"]:
        out.extend(["",CAP_CHECK,""])
    for site in data.get("return_checks",[]):
        out.extend(["- "+md(return_note(site)),""])
    if rows:
        out.extend(["|对应逻辑行|路径或分支|现场核对|","|---|---|---|"])
    for r in rows:
        refs=_labels(r["refs"])
        notes=[]
        path=[]
        for endpoint in (r["from"],r["to"]):
            name=md(terminal_name(circuit,endpoint,r.get("branch")))
            if endpoint in r["disconnects"]:
                point=r["disconnects"][endpoint]
                line=point.get("line") if point else None
                notes.append("断开处 "+name+("（清单第 "+str(line)+" 行）" if line else "（清单待核）"))
            path.append(name)
        for site in data.get("return_checks",[]):
            for here,other in (("power","signal"),("signal","power")):
                if any(ref in site[here] for ref in r["refs"]):
                    notes.append("与"+_labels(site[other])+"核对是否共用回线及断开点")
        if r.get("branch"):
            notes.append({"unknown":"分支侧待定，先停止接线",
                          "supply":"断开负载后仍接外电支路，须核对残压",
                          "device":"断开供电后仍接负载，须核对残压"}[r["branch"]["side"]])
        elif len(r["refs"])>1:
            notes.append("共用路径，先核对分线方式")
        elif r["route"]=="via":
            notes.append("核对中继端子")
        out.append("|"+refs+"|"+" → ".join(path)+"|"+"。".join(notes)+"|")
    return out
