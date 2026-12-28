"""One bounded Codex planning turn; deterministic stages require no inference."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from time import monotonic

ROOT = Path(__file__).resolve().parents[1]


def obj(fields):
    return {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}


def array(items):
    return {"type": "array", "items": items}


TEXT = {"type": "string"}
SCHEMA = obj({
    "action": {"type": "string", "enum": ["design", "progress", "status", "next", "shopping", "slice", "answer", "clarify", "unsupported"]},
    "kind": TEXT,
    "recipe_json": TEXT,
    "changes": array(obj({"name": TEXT, "value": {"type": "number"}})),
    "owned": array(obj({"item": TEXT, "qty": {"type": "integer"}})),
    "step_ids": array(TEXT),
    "note": TEXT,
})


def quota():
    node = shutil.which("node")
    if not node:
        raise RuntimeError("缺少 Node，无法读取 Codex 用量。")
    check = subprocess.run([node, str(ROOT / "tools/usage.cjs")], capture_output=True,
                           encoding="utf-8", timeout=23)
    if check.returncode == 30:
        from .codex_backend import QuotaUnavailable, quota_floor
        raise QuotaUnavailable(f"Codex 用量剩余已达 {quota_floor()}% 停止线，已停止新模型调用。")
    if check.returncode:
        raise RuntimeError("当前无法读取 Codex 用量；工程规格 JSON 仍可本地执行。")
    return json.loads(check.stdout)


def instruction_files(request, context):
    common = ("prompts/system.md", "AGENTS.md")
    if "rejected_recipe" not in context and "geometry_error" not in context:
        # Require both a ban on producing files now and a request for information.
        remainder, deferred = re.subn(
            r"(?:^|(?<=[\s，,。！？；;：:])|本轮|这次|现在|目前|今天|请|暂时|暂且|先)"
            r"(?:别|不要|不用|不需要|无需|暂不|先不)"
            r"(?:建模|出图|出文件|生成(?:模型|图纸|文件|CAD|STEP|STL))", "", request, flags=re.I)
        asking = re.search(r"(?:怎么|如何|怎样|该|要|从哪)[^。；，,]{0,7}(?:量|测)|量什么|测什么|"
                           r"(?:只|仅)(?:想|需要|要)?(?:了解|知道|解释|告诉我|讨论)", remainder)
        work = re.search(r"建模|出图|出文件|生成|导出|画图|给我.{0,6}(?:模型|文件|STL|STEP)|"
                         r"改成|改为|修改|调整|改一下|把.{1,10}改|平移|移到|向[左右上下前后]移|"
                         r"换成|换为|新增|重新设计|登记|记入|更新|切片|"
                         r"顺便|同时帮|然后帮", remainder, re.I)
        if deferred and asking and not work:
            return common
    return (*common, "prompts/recipe.md")


def plan(request, context, catalog):
    executable = shutil.which("codex.exe" if os.name == "nt" else "codex")
    if not executable:
        raise RuntimeError("未找到本机 Codex CLI。")
    instructions = "\n\n".join((ROOT / f).read_text(encoding="utf-8") for f in instruction_files(request, context))
    payload = {"catalog": catalog, "project": context, "user_message": request}
    user = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    prompt = instructions + "\n\n" + user
    start = monotonic()
    from .codex_backend import plan_json, Unavailable, configured_model, REASONING_EFFORT
    mode = os.environ.get("ZHIZAO_PLANNER_BACKEND", "auto")
    if mode not in ("auto", "app-server", "compact-cli", "legacy-cli"):
        raise ValueError("ZHIZAO_PLANNER_BACKEND 可用 auto / app-server / compact-cli / legacy-cli。")
    fallback = None
    if mode in ("auto","app-server"):
        try:
            decision, metrics = plan_json(executable,instructions,user,SCHEMA)
            return decision, {**metrics,"calls":1,"seconds":round(monotonic()-start,3),"prompt_chars":len(prompt)}
        except Unavailable as exc:
            if mode == "app-server":
                raise
            fallback = str(exc)
    limits = quota()
    with tempfile.TemporaryDirectory(prefix="zhizao-plan-") as tmp:
        folder = Path(tmp)
        schema = folder / "schema.json"
        output = folder / "plan.json"
        schema.write_text(json.dumps(SCHEMA), encoding="utf-8")
        command = [executable, "exec", "--ephemeral", "--skip-git-repo-check", "-s", "read-only",
                   "--ignore-user-config", "--disable", "plugins", "--disable", "apps",
                   "--enable", "skip_host_skill_discovery", "-c", f'model_reasoning_effort="{REASONING_EFFORT}"', "--json",
                   "--output-schema", str(schema), "-o", str(output), "-"]
        command[2:2] = ["-m", configured_model()]
        legacy_command = list(command)
        send = prompt
        backend = "legacy-cli"
        if mode != "legacy-cli":
            rules = folder / "domain.md"
            rules.write_text(instructions,encoding="utf-8")
            command[2:2] = ["-c","model_instructions_file="+json.dumps(str(rules)),
                            "-c",'web_search="disabled"']
            for feature in ("shell_tool","view_image","image_generation","hooks","goals","multi_agent_v2"):
                command[2:2] = ["--disable",feature]
            send = user
            backend = "compact-cli"
        result = subprocess.run(command, cwd=folder, input=send, capture_output=True,
                                encoding="utf-8", errors="replace", timeout=120)
        # Older releases may reject a new switch before issuing a model turn.
        # Retain the original working entry point only for configuration errors.
        if (mode == "auto" and result.returncode and not result.stdout.strip()
                and any(marker in result.stderr.lower() for marker in
                        ("unknown feature","unrecognized feature","unexpected argument","unknown field"))):
            fallback = "当前 CLI 不支持精简规划配置"
            backend = "legacy-cli"
            result = subprocess.run(legacy_command,cwd=folder,input=prompt,capture_output=True,
                                    encoding="utf-8",errors="replace",timeout=120)
        events = []
        for line in result.stdout.splitlines():
            try:
                events.append(json.loads(line))
            except ValueError:
                continue
        began = False
        for event in events:
            if event.get("type") == "turn.started":
                began = True
            if began and event.get("type") in ("item.started","item.completed"):
                item = event.get("item", {}).get("type")
                if item not in ("agent_message","reasoning","error"):
                    raise RuntimeError("规划需要纯文本响应；CLI 返回了额外操作：" + str(item))
        if result.returncode or not output.is_file():
            error = next((e.get("message") or e.get("error", {}).get("message") for e in reversed(events)
                          if e.get("type") in ("error", "turn.failed")), None)
            raise RuntimeError("本机 Codex 规划失败：" + (str(error)[:480] if error else f"exit {result.returncode}"))
        data = json.loads(output.read_text(encoding="utf-8-sig"))
    usage = next((e.get("usage") for e in reversed(events) if e.get("usage")), {})
    return data, {"calls": 1, "seconds": round(monotonic() - start, 3), "usage": usage,
                  "quota_before": limits["remaining"], "prompt_chars": len(prompt),
                  "backend":backend, "fallback":fallback,"effort":REASONING_EFFORT,"model":configured_model()}
