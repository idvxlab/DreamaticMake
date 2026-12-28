"""Project command line, also invoked by the DSH profile."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from zhizao import project
from zhizao.capabilities import catalog


def main():
    parser = argparse.ArgumentParser(description="智造工程助手")
    parser.add_argument("--project", type=Path, default=Path(".runs/project"))
    parser.add_argument("--revision", "--re", "--r", type=int, help="写入前核对所用的交付版本")
    parser.add_argument("--request-id", help="run、offer 或 M1 写操作的幂等键")
    parser.add_argument("--max-builds", type=int, help="开发者选项，限定 m1 ask 或 resume 的构建次数，范围 1–100")
    parser.add_argument("--brief", action="store_true", help="主会话监控只返回版本、交付入口、下一步及调用统计")
    cmd = parser.add_subparsers(dest="command", required=True)
    agent = cmd.add_parser("m1", help="动态机械设计、修改、咨询和恢复")
    agent.add_argument("operation", choices=("ask","status","verify","pause","resume","purchase_resume","purchase_study",
                                             "purchase_switch","purchase_visual_online","purchase_desktop_online","purchase_pause","purchase_cancel","cancel","recheck","calibrate","fit_preview","rebuild","observe","trial_record"))
    agent.add_argument("text", nargs="?", default="", help="选型用当前清单 ID，单项选型在 ID 后附 @ 和从 0 开始的物料下标")
    resource = cmd.add_parser("resource", help="发现并独立调用工程资源，参数为 JSON 对象")
    resource.add_argument("name", nargs="?", default="discover")
    resource.add_argument("arguments", nargs="?", default="{}")
    interface = cmd.add_parser("interface", help="显式导入外部文件，设定或解除工作接口")
    interface.add_argument("mode",choices=("import","bind","measure","drawing","detach","list","shape"),
                           help="shape 用 import 导入已导出基线的外包络，或 apply 在当前版复建已核对的提案")
    interface.add_argument("arguments",nargs="?",default="{}")
    cmd.add_parser("catalog")
    cmd.add_parser("status")
    cmd.add_parser("verify")
    cmd.add_parser("pack", help="校验当前版并导出可离线打开的 ZIP")
    cmd.add_parser("next")
    manual = cmd.add_parser("manual", help="保存或查看官方装配手册的物理页码")
    manual.add_argument("mode", nargs="?", choices=("show", "reading", "done"), default="show")
    manual.add_argument("page", nargs="?", type=int)
    cmd.add_parser("shopping")
    research = cmd.add_parser("research", help="按料号查厂家资料，可附到当前交付")
    research.add_argument("question")
    research.add_argument("--live", action="store_true")
    research.add_argument("--attach", action="store_true", help="保留资料快照并重发交付")
    cmd.add_parser("checks", help="查看待实测项目以及本版已有的现场记录")
    slicing = cmd.add_parser("slice", help="对一个已交付 STL 做离线切片预检")
    slicing.add_argument("part", nargs="?", default="auto")
    slicing.add_argument("--material", choices=("PETG", "PLA", "ABS"), default="PETG")
    estimating = cmd.add_parser("estimate", help="从匹配当前 STL 的已存切片报告核算余料与单件耗时")
    estimating.add_argument("part", nargs="?")
    estimating.add_argument("--material")
    estimating.add_argument("--copies", type=int, default=1)
    estimating.add_argument("--available-g", type=float)
    observe = cmd.add_parser("observe", help="把实物试装结果记录到当前版本")
    observe.add_argument("check", help="checks 中的 ID 或完整名称")
    observe.add_argument("outcome", choices=("observed", "pass", "fail"))
    observe.add_argument("note")
    offer = cmd.add_parser("offer", help="给当前采购项附商品链接并核对选择的规格")
    offer.add_argument("--request-id",default=argparse.SUPPRESS)
    offer.add_argument("item", help="物料 ID")
    offer.add_argument("url")
    offer.add_argument("--variant", default="")
    offer.add_argument("--live", action="store_true", help="打开官方商品页核对")
    offer.add_argument("--refresh", action="store_true", help="重新访问商品页更新观察时间")
    make = cmd.add_parser("run")
    make.add_argument("--request-id",default=argparse.SUPPRESS)
    group = make.add_mutually_exclusive_group(required=True)
    group.add_argument("message", nargs="?")
    group.add_argument("--spec", help="结构化 JSON，或 @规格文件")
    make.add_argument("--live", action="store_true", help="检索实时采购资料")
    mark = cmd.add_parser("done")
    mark.add_argument("ids", nargs="+")
    mark.add_argument("--note", default="")
    args = parser.parse_args()
    if args.request_id is not None and args.command not in ("run","offer","m1"):
        parser.error("--request-id 仅适用于 run、offer 和 m1")
    if args.max_builds is not None and (args.command != "m1" or args.operation not in ("ask", "resume")):
        parser.error("--max-builds 仅适用于 m1 ask 和 m1 resume")
    result = execute(args)
    if not args.brief or "entry" not in result:
        return result
    brief = {k: result[k] for k in ("status", "revision", "kind", "entry", "pending", "offer_checks", "metrics") if k in result}
    steps = result.get("steps", [])
    brief["next_step"] = next((s for s in steps if s["id"] not in result.get("completed", {})), None)
    brief["step_count"] = len(steps)
    return brief


def execute(args):
    base = args.project.resolve()
    if args.command == "m1":
        from zhizao.m1 import execute as run_m1
        return run_m1(base,args.operation,args.text,expected=args.revision,request_id=args.request_id,
                      max_builds=args.max_builds)
    if args.command in ("resource","interface"):
        from zhizao.m1_store import Store
        from zhizao import m2_interfaces, m2_resources
        store = Store(base)
        data = json.loads(args.arguments)
        if not isinstance(data,dict):
            raise ValueError("入参须为 JSON 对象")
        if args.command=="resource":
            return m2_resources.standalone(store,args.name,data,args.revision)
        if args.mode=="shape":
            from zhizao import m5_project
            return m5_project.operator(store,args.revision,data)
        if args.mode=="list":
            return {"status":"ok","pins":m2_interfaces.pins(store),
                    "assets":m2_resources.standalone(store,"assets",{},args.revision)["result"]["assets"]}
        if args.mode=="import":
            return m2_interfaces.import_file(store,**data)
        if args.mode=="measure":
            return m2_interfaces.measure(store,data,args.revision)
        if args.mode=="drawing":
            if set(data)!={"part","drawing","previous"} or not data["drawing"]:
                raise ValueError("须指定零件、图纸和上一绑定版本。")
            return m2_interfaces.bind(store,expected=args.revision,**data)
        if "drawing" in data:
            raise ValueError("使用 interface drawing 录入图纸。")
        if (args.mode=="bind") != bool(data.get("asset_id") or data.get("description")):
            raise ValueError("绑定需要 asset_id 或 description，解除时仅提供 part")
        return m2_interfaces.bind(store,expected=args.revision,**data)
    if args.command == "catalog":
        return catalog()
    if args.command == "verify":
        return project.verify(base)
    if args.command == "pack":
        from zhizao.delivery_zip import pack
        return pack(base, args.revision)
    if args.command == "status":
        return {"status": "project_status", **project.summary(base)}
    if args.command == "research":
        from zhizao.research import collect
        record = project.state(base)
        proof = collect(args.question, live=args.live)
        if not args.attach or not record["revision"]:
            return {"status": "research", "revision": record["revision"], **proof}
        snapshot = {k: v for k, v in proof.items() if k != "metrics"}
        result = project.run(base, spec={"note": args.question, "planning_sources": snapshot},
                             expected_revision=record["revision"] if args.revision is None else args.revision)
        result["research_metrics"] = proof["metrics"]
        return result
    if args.command == "checks":
        record = project.state(base)
        return {"status": "workshop_checks", "revision": record["revision"], "checks": project.checklist(project.current(base, record), record)}
    if args.command == "estimate":
        from zhizao.inspections import estimate_print
        record = project.state(base)
        project.expect_revision(record,args.revision)
        return estimate_print(base,record,project.current(base,record),args.part,args.material,args.copies,args.available_g)
    if args.command == "slice":
        from zhizao.inspections import inspect_print
        with project.locked(base):
            record = project.state(base)
            project.expect_revision(record, args.revision)
            result = inspect_print(base, record, project.current(base, record), args.part, args.material)
            project.append_event(base, {"status": result["status"], "revision": record["revision"],
                                 "metrics": {"calls": 0, "slice_reused": result["reused"]}, "elapsed_s": result["elapsed_s"]})
            return result
    if args.command == "observe":
        with project.locked(base):
            record = project.state(base)
            project.expect_revision(record, args.revision)
            return project.observe(base, record, {"name": args.check, "outcome": args.outcome, "note": args.note})
    if args.command == "manual" and args.mode != "show":
        with project.locked(base):
            record = project.state(base)
            project.expect_revision(record, args.revision)
            return project.manual_page(base, record, args.mode, args.page)
    if args.command in ("next", "shopping", "manual"):
        record = project.state(base)
        project.expect_revision(record, args.revision)
        if args.command == "manual":
            return project.manual_page(base, record, args.mode, args.page)
        return project.assistance(base, record, args.command)
    if args.command == "done":
        with project.locked(base):
            record = project.state(base)
            project.expect_revision(record, args.revision)
            return project.progress(base, record, args.ids, args.note)
    if args.command == "offer":
        from zhizao.sourcing import canonical_offer
        target = canonical_offer({"url": args.url, "variant": args.variant})
        if not target.get("url"):
            raise ValueError("需要商品详情链接，请复制浏览器地址栏中的完整地址。")
        return project.run(base, spec={"offer": {"item": args.item, "url": target["url"], "variant": target["variant"]},
                                      "refresh": args.refresh},
                           live=args.live or args.refresh, expected_revision=args.revision, request_id=args.request_id,
                           request_payload={"operation":"offer","item":args.item,"url":args.url,"variant":args.variant,
                                            "live":args.live,"refresh":args.refresh})
    spec = None
    if args.spec is not None:
        raw = Path(args.spec[1:]).read_text(encoding="utf-8-sig") if args.spec.startswith("@") else args.spec
        spec = json.loads(raw)
        fields = ("kind", "params", "owned", "note", "recipe", "material_requirements", "material_options")
        if not isinstance(spec, dict) or set(spec).difference(fields):
            raise ValueError("规格接受 " + "、".join(fields) + "。")
        if "recipe" in spec and (spec.get("kind") != "recipe" or spec.get("params")):
            raise ValueError("传入 recipe 时设置 kind=recipe，尺寸直接写在 recipe 内。")
    return project.run(base, args.message, spec, args.live, expected_revision=args.revision, request_id=args.request_id)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        result = main()
        print(json.dumps(result, ensure_ascii=False, indent=2))
        sys.exit(1 if result.get("status") == "changed" else 0)
    except (project.receipts.RequestConflict, project.receipts.RequestInterrupted) as error:
        print(json.dumps({"status":error.status,"message":str(error)},ensure_ascii=False))
        sys.exit(2)
    except (ValueError, OSError, RuntimeError, KeyError, TypeError, TimeoutError) as error:
        print(json.dumps({"status": "error", "message": str(error)}, ensure_ascii=False))
        sys.exit(2)
