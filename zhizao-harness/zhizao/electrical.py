"""Declared DC power paths between identifiable terminals of prebuilt modules."""
from copy import deepcopy
from html import escape
import json
import math
from pathlib import Path
from urllib.parse import urlsplit

PORTS = {"supply":("pos","neg"), "load":("pos","neg"), "input":("pos","neg"),
         "switch":("a","b"), "inline_switch":("in_pos","out_pos","in_neg","out_neg")}
ROLES = {"supply":"直流电源", "load":"用电模块", "input":"无源受电输入",
         "switch":"单刀单掷干接点", "inline_switch":"正极开关、负极直通的线载模块"}
TEXT = {"type":"string", "minLength":1, "maxLength":240}
NUMBER = {"type":"number", "minimum":0, "maximum":1e9}
ID = {"type":"string", "pattern":"^[a-z][a-z0-9_]{0,39}$"}
PIN = {"type":"string", "pattern":"^[a-z][a-z0-9_]{0,39}[.][a-z_]{1,12}$"}


def _object(required, fields):
    return {"type":"object", "required":required, "additionalProperties":False, "properties":fields}


_fields = {"part_id":ID, "role":{"type":"string","enum":list(PORTS)},
           "terminals":_object([], {pin:TEXT for pins in PORTS.values() for pin in pins}),
           "voltage_v":NUMBER, "min_v":NUMBER, "max_v":NUMBER, "current_a":NUMBER,
           "count":{"type":"integer","minimum":1,"maximum":999},
           "source":{"type":"string","minLength":1,"maxLength":600}, "basis":TEXT}
CIRCUIT_SCHEMA = _object(["components","wires"], {
    "components":{"type":"array","minItems":1,"maxItems":32,"items":_object(["part_id","role","terminals"],_fields)},
    "wires":{"type":"array","minItems":0,"maxItems":96,"items":{"type":"array","minItems":2,"maxItems":2,"items":PIN}},
    "reserve_pct":NUMBER,
})


def normalize_circuit(raw, known_part_ids):
    """Validate references and meaning of ratings. Unknown ratings are represented by absence."""
    from .recipe import _validate
    _validate(raw, CIRCUIT_SCHEMA, "circuit")
    circuit = deepcopy(raw)
    circuit.setdefault("reserve_pct", 0)
    known = {item["id"] if isinstance(item,dict) else item: item.get("qty") if isinstance(item,dict) else None
             for item in known_part_ids}
    parts, pins = set(), set()
    for part in circuit["components"]:
        key, role = part["part_id"], part["role"]
        if key in parts or key not in known:
            raise ValueError(f"电气模块 {key} 重复或缺少对应 BOM 零件")
        parts.add(key)
        quantity=known[key]
        if "count" in part and role not in ("load","input"):
            raise ValueError(f"{key} 的独立开关或供电路径请使用独立 BOM 编号")
        if role in ("load","input"):
            if quantity is not None and ("count" in part and part["count"]>quantity or quantity<1):
                raise ValueError(f"{key} 同时接入的数量超过 BOM")
            if quantity is not None and quantity>1 and "count" not in part:
                if int(quantity)!=quantity:
                    raise ValueError(f"{key} 须明确并联模块的整数数量")
                part["count"]=int(quantity)
        if set(part["terminals"]) != set(PORTS[role]):
            raise ValueError(f"{key} 需标出 {', '.join(PORTS[role])} 的实际端子")
        labels = [s.strip().casefold() for s in part["terminals"].values()]
        if len(set(labels)) != len(labels):
            raise ValueError(f"{key} 端子名称需要区分")
        pins.update(key+"."+p for p in PORTS[role])
        if role in ("supply","switch","inline_switch") and ("min_v" in part or "max_v" in part):
            raise ValueError(f"{key} 使用 voltage_v 表示电源标称输出或开关允许的直流电压")
        if "voltage_v" in part and ("min_v" in part or "max_v" in part):
            raise ValueError(f"{key} 请选择标称电压或明确的输入范围")
        if ("min_v" in part) != ("max_v" in part) or part.get("min_v",0) > part.get("max_v",0):
            raise ValueError(f"{key} 输入电压需要完整且有序的 min_v/max_v")
        if part.get("voltage_v") == 0 or part.get("max_v") == 0 or part.get("current_a") == 0 and role != "input":
            raise ValueError(f"{key} 额定值必须为正，未知额定请省略")
        if "source" in part:
            u = urlsplit(part["source"])
            if (u.scheme != "https" or not u.hostname or u.username or u.password or u.port not in (None,443)
                    or any(c.isspace() for c in part["source"])):
                raise ValueError(f"{key} 资料需要有效的 HTTPS 链接")
    seen = set()
    for a,b in circuit["wires"]:
        pair = frozenset((a,b))
        if a not in pins or b not in pins or len(pair)!=2 or pair in seen:
            raise ValueError(f"连接 {a} / {b} 的端子未知、自连或重复")
        seen.add(pair)
    return circuit


def _nets(circuit, open_switch=None):
    adj = {c["part_id"]+"."+pin:set() for c in circuit["components"] for pin in c["terminals"]}
    edges = list(circuit["wires"])
    for c in circuit["components"]:
        key, role = c["part_id"], c["role"]
        if role == "inline_switch":
            edges.append((key+".in_neg", key+".out_neg"))
        if role in ("switch","inline_switch") and key != open_switch:
            a,b = ("a","b") if role == "switch" else ("in_pos","out_pos")
            edges.append((key+"."+a,key+"."+b))
    for a,b in edges:
        adj[a].add(b)
        adj[b].add(a)
    nets = {}
    for pin in adj:
        if pin in nets:
            continue
        stack = [pin]
        while stack:
            current = stack.pop()
            if current not in nets:
                nets[current] = pin
                stack.extend(adj[current])
    return nets


def _check(checks, key, title, status, basis, value=None, unit=""):
    checks.append({"id":key, "name":title, "status":status, "value":value, "unit":unit, "basis":basis})


def _capacity(checks, key, title, parts, budget, reserve):
    declared = math.fsum(p["current_a"] * p.get("count",1) for p in parts if "current_a" in p)
    missing = [p["part_id"] for p in parts if "current_a" not in p]
    demand = declared * (1+reserve/100)
    detail = f"已列工作电流合计 {declared:g} A，设计余量 {reserve:g}%，需要容量 {demand:g} A"
    if missing:
        detail += "，另有未列电流的 " + "、".join(missing)
    detail += "。容量未给出。" if budget is None else f"。声明容量 {budget:g} A。"
    if budget is not None and demand-budget > 1e-9*max(1,demand,budget):
        state = "fail"
    else:
        state = "pending" if budget is None or missing else "pass"
    _check(checks,key,title,state,detail,None if missing else demand,"A")


def _voltage(checks, c, supply_v):
    key, role = c["part_id"], c["role"]
    if role in ("switch","inline_switch"):
        lo,hi = 0,c.get("voltage_v")
        rating = f"开关声明适用的直流电压上限为 {hi:g} V" if hi is not None else ""
    else:
        lo,hi = c.get("min_v",c.get("voltage_v")),c.get("max_v",c.get("voltage_v"))
        if "voltage_v" in c:
            rating = f'模块标称 {c["voltage_v"]:g} V；电压容差需查对应版本资料'
        else:
            rating = f"模块声明的输入范围为 {lo:g}–{hi:g} V" if lo is not None else ""
    if supply_v is None or lo is None or hi is None:
        _check(checks,"voltage."+key,key+" 电压","pending","补充电源标称输出及该端口的直流额定。")
        return
    detail = f"电源标称 {supply_v:g} V。{rating}。"
    _check(checks,"voltage."+key,key+" 电压","pass" if lo<=supply_v<=hi else "fail",detail,supply_v,"V")


def _evaluate(circuit):
    parts = circuit["components"]
    supplies = [p for p in parts if p["role"]=="supply"]
    loads = [p for p in parts if p["role"] in ("load","input")]
    switches = [p for p in parts if p["role"] in ("switch","inline_switch")]
    checks = []
    summary = {"declared_load_a":math.fsum(p["current_a"] * p.get("count",1) for p in loads if "current_a" in p),
               "unknown_load_currents":[p["part_id"] for p in loads if "current_a" not in p],
               "reserve_pct":circuit["reserve_pct"], "switched_loads":{}}
    _check(checks,"supply","单路供电","pass" if len(supplies)==1 else "fail",
           f"声明 {len(supplies)} 个电源；此检查适用于一个固定直流电源，用电输入和干接点都不能提供电源。")
    if len(supplies) != 1:
        return checks,summary
    source = supplies[0]
    pos,neg = source["part_id"]+".pos",source["part_id"]+".neg"
    nets = _nets(circuit)
    short = nets[pos] == nets[neg]
    _check(checks,"short","闭合时的两条电源母线","fail" if short else "pass",
           "所有开关闭合时，正负端由导线或触点直接连通。" if short else "所有开关闭合时正负母线分离。")
    if short:
        return checks,summary
    if not loads:
        _check(checks,"loads","用电端","fail","没有声明负载或被动受电输入。")
    def powered(mapping, key):
        return mapping[key+".pos"] == mapping[pos] and mapping[key+".neg"] == mapping[neg]
    def energized(mapping, key):
        return {mapping[key+".pos"],mapping[key+".neg"]} == {mapping[pos],mapping[neg]}
    for load in loads:
        key=load["part_id"]
        a,b=nets[key+".pos"],nets[key+".neg"]
        if powered(nets,key):
            state,basis="pass","正端接到供电正端，回路端与电源地相通。"
        elif a==nets[neg] and b==nets[pos]:
            state,basis="fail","正负极接反。"
        elif a==b:
            state,basis="fail","输入两端在同一条网线上，没有供电压差。"
        else:
            state,basis="fail","正端或回路端未接到相应母线，检查供电路径与共地。"
        _check(checks,"polarity."+key,key+" 供电与共地",state,basis)
        _voltage(checks,load,source.get("voltage_v"))
    # Budget for all declared consumers, including inputs of unknown impedance.
    if loads:
        _capacity(checks,"supply_current","全部用电端的持续电流",loads,source.get("current_a"),0)
        if circuit["reserve_pct"]:
            _capacity(checks,"supply_reserve","电源设计余量",loads,source.get("current_a"),circuit["reserve_pct"])
        complete = not summary["unknown_load_currents"]
        budget = source.get("current_a")
        required = summary["declared_load_a"] * (1+circuit["reserve_pct"]/100)
        summary["required_capacity_a"] = required if complete else None
        summary["headroom_after_reserve_a"] = budget-required if complete and budget is not None else None
    for switch in switches:
        key=switch["part_id"]
        _voltage(checks,switch,source.get("voltage_v"))
        if switch["role"]=="inline_switch":
            oriented=all(nets[key+"."+p] == nets[pos if p.endswith("pos") else neg] for p in PORTS["inline_switch"])
            _check(checks,"polarity."+key,key+" 线载接口极性","pass" if oriented else "fail",
                   "四个接口按声明检查：两处正端接正母线，两个负端与地相通。")
        opened = _nets(circuit, open_switch=key)
        affected = [p for p in loads if energized(nets,p["part_id"]) and not energized(opened,p["part_id"])]
        summary["switched_loads"][key] = [p["part_id"] for p in affected]
        _check(checks,"series."+key,key+" 串联通断","pass" if affected else "fail",
               "单独断开时失电：" + "、".join(summary["switched_loads"][key]) if affected else
               "单独断开此开关没有切断任何完整供电回路。检查旁路和接线。")
        if affected:
            if all(powered(nets,p["part_id"]) for p in affected):
                _capacity(checks,"current."+key,key+" 触点持续电流",affected,switch.get("current_a"),0)
            else:
                _check(checks,"current."+key,key+" 触点电流","pending","此支路存在反接。需要修正接线后核对工作电流。")
            floating = [p["part_id"] for p in affected if powered(nets,p["part_id"]) and opened[p["part_id"]+".neg"] != opened[neg]]
            if floating:
                _check(checks,"return."+key,key+" 断开后的参考地","pending",
                       "此开关位于回路侧，断开时这些模块的负端脱离电源地：" + "、".join(floating) +
                       "。若另接信号或第二条地线，须确认参考电位和回流路径。")
    return checks,summary


def _details(part):
    ratings=[]
    if "voltage_v" in part:
        ratings.append(f'{part["voltage_v"]:g} V')
    elif "min_v" in part:
        ratings.append(f'{part["min_v"]:g}–{part["max_v"]:g} V')
    else:
        ratings.append("电压待查")
    ratings.append(f'{part["current_a"]:g} A' if "current_a" in part else "电流待查")
    return " · ".join(ratings)


def _render(out,circuit,checks,summary):
    esc=escape
    parts={p["part_id"]:p for p in circuit["components"]}
    labels={"pass":"通过","pending":"待确认","fail":"错误"}
    def terminal(ref):
        key,pin=ref.split(".")
        return f'<b>{esc(key)}</b><br>{esc(parts[key]["terminals"][pin])}<br><small>{esc(ref)}</small>'

    wires="".join(f'<li><span>{terminal(a)}</span><i>W{i:02d}</i><span>{terminal(b)}</span></li>'
                  for i,(a,b) in enumerate(circuit["wires"],1))
    modules=[]
    for key,p in parts.items():
        src = (f' <a href="{esc(p["source"],quote=True)}" rel="noreferrer">来源资料</a>' if p.get("source") else "")
        count=f' × {p["count"]}（并联，每件额定）' if p.get("count",1)>1 else ""
        modules.append(f'<tr><th>{esc(key)}</th><td>{ROLES[p["role"]]}{count}</td><td>{_details(p)}</td>'
                       f'<td>{esc(p.get("basis",""))}{src}</td></tr>')
    rows="".join(f'<li><b>{labels[c["status"]]} · {esc(c["name"])}</b><br>{esc(c["basis"])}</li>' for c in checks)
    headline={"fail":"存在接线或额定错误，请先修订方案","pending":"部分声明或接口待确认",
              "pass":"已声明的供电路径与标称额定通过检查"}[summary["status"]]
    page=f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>模块接线图与额定核查</title><style>
body{{font:16px/1.55 system-ui,sans-serif;color:#17332e;background:#f3f7f5;margin:auto;max-width:54rem;padding:1rem}}
section{{background:white;padding:1rem;margin:1rem 0;border:1px solid #cddcd5;border-radius:9px;overflow:auto}}h1,h2{{margin:.1rem 0 .6rem}}
ul{{padding-left:1.3rem}}li{{margin:.5rem 0}}table{{width:100%;border-collapse:collapse}}td,th{{padding:.4rem;text-align:left;border-bottom:1px solid #ddd}}a{{color:#075953}}
.w{{padding:0;list-style:none}}.w li{{display:grid;grid-template-columns:1fr minmax(4rem,20%) 1fr;align-items:center}}
.w span{{padding:.3rem .6rem;border:1px solid #a7beb5;border-radius:5px;overflow-wrap:anywhere}}
.w i{{text-align:center;font:normal 13px/1.6 system-ui;border-bottom:2px solid #477466}}small{{color:#567369}}
</style><h1>模块接线图与额定核查</h1><p><strong>{headline}</strong></p>
<section><h2>端子接线图</h2><p>断电核对。每行表示一条电气连接，成品 USB 插头中的多根导体随同一次插接连接。</p>
<ol class="w">{wires}</ol></section><section><h2>模块和额定依据</h2><table><tr><th>BOM 零件</th><th>接口类型</th>
<th>声明的直流额定</th><th>依据</th></tr>{''.join(modules)}</table></section>
<section><h2>核对记录</h2><ul>{rows}</ul></section></html>"""
    (out/"wiring.html").write_text(page,encoding="utf-8")


def build_circuit(raw, known_part_ids, out):
    """Write an offline diagram and connection report, including a diagnosis for invalid topologies."""
    circuit=normalize_circuit(raw,known_part_ids)
    checks,summary=_evaluate(circuit)
    for p in circuit["components"]:
        if not p.get("source") and not p.get("basis"):
            _check(checks,"evidence."+p["part_id"],p["part_id"]+" 额定依据","pending",
                   "补充具体版本的厂家说明、铭牌记录或实测依据。")
    statuses={c["status"] for c in checks}
    summary["status"]="fail" if "fail" in statuses else "pending" if "pending" in statuses else "pass"
    _check(checks,"physical","到料实测","pending","核对实际插头方向和丝印，断电检查导通、开关断开和母线间短接。"
           "按厂家规定用限流电源首次通电，测负载端电压、启动峰值与稳态电流。长线压降、接头和线束载流、温升另行确认。")
    grouped=[p for p in circuit["components"] if p.get("count",1)>1]
    if grouped:
        _check(checks,"branches","并联分接","pending","按图中同名端子为每件负载提供并联分支。核对实际分接件、线束通流能力及同时工作的件数：" +
               "、".join(f'{p["part_id"]} × {p["count"]}' for p in grouped)+"。")
    artifacts={"wiring":"wiring.html","wiring_list":"wiring.json"}
    sources=list(dict.fromkeys(p["source"] for p in circuit["components"] if p.get("source")))
    result={"checks":checks,"artifacts":artifacts,"sources":sources,"summary":summary}
    folder=Path(out)
    folder.mkdir(parents=True,exist_ok=True)
    (folder/artifacts["wiring_list"]).write_text(json.dumps({**result,"circuit":circuit},ensure_ascii=False,indent=2),encoding="utf-8")
    _render(folder,circuit,checks,summary)
    return result
