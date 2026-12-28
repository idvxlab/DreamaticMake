"""Reproduce Voron's public V0.2r1 release and its fresh-build bill of materials."""
import argparse
import csv
import hashlib
import io
import importlib.util
import json
import os
import re
import shutil
import struct
import subprocess
import tempfile
import zipfile
from html import escape
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen


REPO = "https://github.com/VoronDesign/Voron-0"
COMMIT = "a0d5d1bc91d1b3bc0af6109384d8704f2bf97d10"
DOC_REPO = "https://github.com/VoronDesign/Voron-Documentation"
DOC_COMMIT = "065f360e667d981c509c36776678d82a9524d1a5"
SITE = "https://vorondesign.com/voron0.2"
MANUAL = "Manuals/VORON_V0.2r1_Assembly_Manual.pdf"
ARCHIVE = "CAD/V0.2R1_Master_Assembly_STEP.zip"
FIRMWARE = "Firmware/bigtreetech-skr-pico-v1.0.cfg"
WIRING = "build/electrical/images/Voron0.2_Wiring_Diagram_SKR_PICO_V1.0.png"
DOCS = {
    WIRING: "e5ea7e130ba9103c77f811312bfe5c7627425841",
    "build/electrical/v02_skr_pico_wiring.md": "4d088ef9d3eb743d618d9edaf4732d22b878a366",
    "build/software/skrPico_klipper.md": "5cae6144e9eb1f2519aa41c39da7e2f9168da6ad",
    "build/startup/startup.md": "30ca7d06a6ff8ec7e3afb851beb2561646749799",
}
SITE_FILES = {
    "bom_0.2.js": "93b912151c0c6791cc4f6f7e84e8c5ba76adca3bbc26aab2aa000a8739bd8fcf",
    "configurator_0.2.js": "a1ed748615c094e8ada037a72b834f25b1841ad97623149c8c43d30c9e76d692",
}
VARIANT = "Voron V0.2r1 新装，120 mm 立方成形区，Mini Stealthburner 直驱、标准 Dragon 热端座、SKR Pico V1.0、Raspberry Pi、V0 显示屏、100 mm 型材上盖。"
STAGES = (
    (4, 16, "核对物料、打印件和型材", "对照第 4、5 页设置切片、读懂数量后缀与颜色。先将型材按字母分组，核对钻孔、攻丝与预埋螺母位置。"),
    (17, 67, "组装框架和导轨", "按页组装 Y、Z 导轨和型材；紧固前检查框架对角线，保留滚珠滑块的防脱限位。"),
    (68, 90, "安装 A/B 驱动和惰轮", "分别组装镜像的左右驱动与惰轮，依剖面图核对轴承、垫片与轮槽顺序。"),
    (91, 113, "装 Z 轴和床架", "按图连接丝杆电机、螺母和床架。断电手移检查两侧导轨和丝杆全程是否卡滞。"),
    (114, 143, "装 X 轴、滑车和 CoreXY 皮带", "逐条循第 131 页起的 A/B 路径穿带，在行程端点检查磨边、交叉和夹固位置。"),
    (144, 155, "组装热床", "按图叠装 120 mm 床板、24 V 加热片和床面，检查线束随 Z 轴行走的余量。"),
    (156, 189, "组装直驱打印头", "从标准热端座中选 Dragon 版本，按 Mini Stealthburner 图解装入挤出齿轮、风扇、加热件和传感器。"),
    (190, 212, "安装电控、线束与供电", "按 SKR Pico V1.0 专图与实物丝印逐点核对。原手册第 203 页要求由具备当地资质的人员完成市电接线。"),
    (213, 247, "安装裙板、外板和上盖", "第 213 页起装裙板、显示屏与门板，第 235 页起组装型材上盖。上盖两侧取对应 100 mm 型材的 DXF。"),
    (248, 251, "首启前验收", "手册第 248 页标记机械装配完成。完成断电接线核对后，由操作者按另附的上游 startup 指南逐项检查温度读数、限位、电机方向和加热保护，记录结果。"),
)


def _git(repo, *args, timeout=45):
    cmd = ["git", "-c", "http.version=HTTP/1.1", "-c", "credential.interactive=never"]
    if os.name == "nt":
        cmd += ["-c", "http.sslBackend=openssl"]
    proc = subprocess.run(cmd + ["-C", str(repo), *args], capture_output=True, timeout=timeout,
                          env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    if proc.returncode:
        raise RuntimeError("Git 读取上游失败：" + proc.stderr.decode("utf-8", "replace")[-500:])
    return proc.stdout


def _repository(cache):
    repo = cache / "v0r1.git"
    if repo.exists():
        _git(repo, "cat-file", "-e", COMMIT + "^{commit}")
        return repo
    last = None
    for _ in range(2):
        with tempfile.TemporaryDirectory(dir=cache) as tmp:
            checkout = Path(tmp) / "checkout.git"
            checkout.mkdir()
            _git(checkout, "init", "--bare", "--quiet")
            try:
                _git(checkout, "fetch", "--depth=1", "--no-tags", REPO + ".git", COMMIT, timeout=240)
                _git(checkout, "update-ref", "refs/heads/reference", COMMIT)
                try:
                    checkout.rename(repo)
                except OSError:
                    if not repo.is_dir():
                        raise
                    _git(repo, "cat-file", "-e", COMMIT + "^{commit}")
                return repo
            except (RuntimeError, subprocess.TimeoutExpired) as exc:
                last = exc
    raise RuntimeError("两次尝试均未能取得固定版本的 Voron 仓库。") from last


def _digest(data, expected):
    if len(expected) == 40:
        return hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()
    return hashlib.sha256(data).hexdigest()


def _cached(cache, oid, urls):
    path = cache / "sources" / oid
    if path.exists():
        data = path.read_bytes()
        if _digest(data, oid) == oid:
            return data
    path.parent.mkdir(exist_ok=True)
    last = None
    for url in urls:
        try:
            with urlopen(Request(url, headers={"User-Agent": "ZhizaoHarness-reference"}), timeout=18) as resp:
                data = resp.read(8_000_001)
            if len(data) > 8_000_000 or _digest(data, oid) != oid:
                raise ValueError("上游内容与固定摘要不符")
            with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
                f.write(data)
                tmp = Path(f.name)
            try:
                os.replace(tmp, path)
            finally:
                tmp.unlink(missing_ok=True)
            return data
        except (OSError, ValueError) as exc:
            last = exc
    raise RuntimeError(f"读取固定来源失败，检查网络或上游版本：{urls[0]}") from last


def _id(group, name):
    return "ref-" + hashlib.sha256((group + "/" + name).encode()).hexdigest()[:15]


def _bom(cache, out):
    texts = {}
    for name, oid in SITE_FILES.items():
        urls = [f"https://{host}/js/{name}" for host in ("www.vorondesign.com", "vorondesign.com")]
        texts[name] = _cached(cache, oid, urls + [urls[0] + "?1levdfq"]).decode()
    if 'if(build_type == "upgrade")' not in texts["configurator_0.2.js"]:
        raise ValueError("配置器的全新构建分支无法核对")
    data = texts["bom_0.2.js"].split("var bom =", 1)[1].lstrip()
    baseline, _ = json.JSONDecoder().raw_decode(data)
    rows, pending = [], []
    with (out / "upstream-bom.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(("category", "upstream_name", "upstream_quantity", "selected_variant"))
        for group, items in baseline.items():
            for name, qty in items.items():
                name = name.strip()
                if not isinstance(qty, int):
                    disposition = "quantity_unspecified"
                    pending.append(name + " 数量待逐点核对接线图。")
                elif "(OPTIONAL)" in name or group == "Bowden":
                    disposition = "optional" if "(OPTIONAL)" in name else "alternative_toolhead"
                else:
                    disposition = "selected"
                    rows.append(dict(id=_id(group, name), name=name, qty=qty, action="buy", mode="buy",
                                     model="Dragon（标准安装座）" if name == "Hotend" else "",
                                     spec=f"上游 fresh-build · {group}", group=group, source=SITE))
                writer.writerow((group, name, qty, disposition))
    return rows, pending


def _print_choice(path):
    name = Path(path).name
    for prefix in ("STLs/Multibody_STLs/", "STLs/Toolheads/Bowden/", "STLs/Toolheads/ADXL_Mounts/"):
        if path.startswith(prefix):
            return None, "alternative"
    if path.startswith("STLs/Tools/"):
        return None, "assembly_tool"
    if path == "STLs/Electronics/RPi_or_BTT-Pico_Mount.STL":
        return 2, "manual_p193"
    if path == "STLs/Electronics/VHB_DIN_Mount.STL":
        return 2, "manual_p192_194"
    if path == "STLs/Toolheads/Hotend_Mounts/Standard/[a]_Hotend_Mount_Dragon.stl":
        return 1, "selected_hotend"
    m = re.search(r"_x(\d+)\.stl$", name, re.I)
    return (int(m[1]), "filename") if m else (None, "alternative")


def _export(cache, out):
    repo = _repository(cache)
    inventory, printed, metrics = [], [], {}
    tree = _git(repo, "ls-tree", "-rz", COMMIT).decode().split("\0")
    for entry in filter(None, tree):
        meta, path = entry.split("\t", 1)
        oid = meta.rsplit(" ", 1)[1]
        ext = Path(path).suffix.lower()
        if not (path in (MANUAL, ARCHIVE, FIRMWARE, "LICENSE", "README.md", "STLs/Readme.md", "Firmware/README.md")
                or path.startswith(("STLs/", "DXF/", "Drawings/")) and ext in (".stl", ".pdf", ".dxf")):
            continue
        data = _git(repo, "cat-file", "blob", oid)
        if _digest(data, oid) != oid:
            raise ValueError(f"Git 对象摘要不符：{path}")
        local = "upstream/" + path
        item = dict(path=local, source_path=path, git_blob=oid, bytes=len(data))
        if path == ARCHIVE:
            local = "upstream/V0.2r1.step"
            item["path"] = local
            with zipfile.ZipFile(io.BytesIO(data)) as zipped:
                info, = zipped.infolist()
                if info.filename != "V0.2R1 Master Assembly v63.step" or info.file_size != 179234641:
                    raise ValueError("整机 STEP 归档内容无法核对")
                data = zipped.read(info)
                item.update(archive_member=info.filename, unpacked_sha256=hashlib.sha256(data).hexdigest())
            if not data.startswith(b"ISO-10303-21;") or b"END-ISO-10303-21;" not in data[-100:]:
                raise ValueError("STEP 交换文件首尾不完整")
            metrics["occurrences"] = data.count(b"NEXT_ASSEMBLY_USAGE_OCCURRENCE(")
            metrics["solids"] = data.count(b"MANIFOLD_SOLID_BREP(")
            if not metrics["occurrences"] or not metrics["solids"]:
                raise ValueError("STEP 中未检出装配层级或实体记录")
        elif path == MANUAL:
            metrics["manual_pages"] = len(re.findall(rb"/Type\s*/Page\b", data))
            if metrics["manual_pages"] != 253:
                raise ValueError("固定手册与页码索引不一致")
        elif ext == ".stl":
            triangles = struct.unpack_from("<I", data, 80)[0]
            if len(data) != 84 + 50 * triangles or triangles == 0:
                raise ValueError(f"STL 三角片数/长度不匹配：{path}")
            qty, usage = _print_choice(path)
            item.update(triangles=triangles, selection=usage, quantity=qty)
            if qty is not None:
                printed.append(dict(id=_id("print", path), name=Path(path).stem, qty=qty, action="print",
                                    mode="print", model="", spec=local, group="Print", source=REPO+"/blob/"+COMMIT+"/"+quote(path)))
        elif path == FIRMWARE:
            for section in (b"[mcu]", b"[printer]", b"[stepper_x]", b"[extruder]", b"[heater_bed]"):
                if section not in data:
                    raise ValueError("Klipper 配置缺少预期区段：" + section.decode())
        dst = out / local
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(data)
        inventory.append(item)
    for path, oid in DOCS.items():
        url = f"https://raw.githubusercontent.com/VoronDesign/Voron-Documentation/{DOC_COMMIT}/{quote(path)}"
        data = _cached(cache, oid, [url, DOC_REPO + f"/raw/{DOC_COMMIT}/" + quote(path), url])
        local = "upstream/docs/" + path
        dst = out / local
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(data)
        inventory.append(dict(path=local, source_path=path, git_blob=oid, bytes=len(data), repository=DOC_REPO))
    return inventory, printed, metrics


def _steps(rows):
    # A stage can share components with earlier stages. Page drawings identify individual fasteners.
    groups = [
        {"Fasteners", "Frame", "Print"}, {"Frame", "Motion", "Fasteners"}, {"Motion", "Electronics"},
        {"Motion", "Buildplate", "Electronics"}, {"Motion"}, {"Buildplate", "Cables"},
        {"Extruder", "Electronics"}, {"Electronics", "Cables"},
        {"Panels", "Extrusion Tophat Frame", "Extrusion Tophat Panels"}, {"Electronics", "Cables", "Motion"},
    ]
    result = []
    for index, ((start, end, title, text), items) in enumerate(zip(STAGES, groups), 1):
        result.append(dict(id=f"ref-{index:02d}", title=title, instruction=f"装配手册第 {start}–{end} 页。{text}",
                           parts=[r["id"] for r in rows if r["group"] in items], manual_pages=[start,end]))
    return result


def _storyboard(out):
    """Render the actual illustrated procedure, preserving the upstream projections and ordering."""
    titles = ["A 驱动嵌件", "A 驱动倒置组装", "A 驱动垫片堆叠", "A 电机与带轮", "A 电机引线方向",
              "检查 A 驱动", "B 驱动嵌件", "B 驱动隔套", "B 驱动垫片堆叠", "B 电机与带轮",
              "B 电机引线方向", "检查 B 驱动", "把 A/B 驱动固定到框架"]
    first, last = 69, 81
    manual = out / "upstream" / MANUAL
    frames = out / "drive-pages"
    frames.mkdir(exist_ok=True)
    renderer = shutil.which("pdftoppm")
    if renderer:
        subprocess.run([renderer,"-f",str(first),"-l",str(last),"-scale-to","1320","-png",str(manual),
                        str(frames/"page")], timeout=60, check=True, capture_output=True)
    else:
        try:
            import pypdfium2 as pdfium
        except ImportError as exc:
            raise RuntimeError("输出装配图解需要 Poppler 的 pdftoppm 或 Python 包 pypdfium2。") from exc
        with pdfium.PdfDocument(str(manual)) as pdf:
            for number in range(first, last+1):
                page = pdf[number-1]
                bitmap = page.render(scale=1320/max(page.get_size()))
                bitmap.to_pil().save(frames/f"page-{number:03}.png")
                bitmap.close()
                page.close()
    slides = []
    for number, title in enumerate(titles, first):
        file = frames/f"page-{number:03}.png"
        data = file.read_bytes()
        if not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError(f"手册第 {number} 页未生成有效图像")
        slides.append(dict(page=number, title=title, path=file.relative_to(out).as_posix(),
                           sha256=hashlib.sha256(data).hexdigest()))
    markup = (Path(__file__).with_name("reference-storyboard.html")).read_text(encoding="utf-8")
    page = markup.replace("__SLIDES__",json.dumps(slides,ensure_ascii=False)).replace("__MANUAL__","upstream/"+MANUAL)
    (out/"drive-sequence.html").write_text(page,encoding="utf-8")
    return slides


def _guides(out, result):
    art = result["artifacts"]
    links = [(art["manual"], "原版装配手册"), (art["storyboard"], "播放 A/B 驱动装配图解"), (art["source_bom"], "完整 fresh-build 物料表"),
             (art["assembly"], "整机 STEP"), (art["wiring"], "SKR Pico V1.0 接线图"),
             (art["firmware"], "Klipper 配置样板"), (art["startup"], "上游首次启动检查"),
             (art["inventory"], "文件与变体索引"), ("upstream/LICENSE", "上游许可")]
    if art.get("drive_viewer"):
        links.insert(2,(art["drive_viewer"],"旋转或播放 A 驱动轴承组 3D 装配"))
    lines = ["# Voron V0.2r1 装配指南", "", VARIANT, "",
             "## 项目资料", "", *[f"- [{label}]({path})" for path, label in links], "", "## 装配阶段", ""]
    chapters = []
    for item in result["steps"]:
        first, last = item["manual_pages"]
        target = art["manual"] + f"#page={first}"
        lines.append(f"- [{item['title']}]({target})　{item['instruction']}")
        chapters.append(f'<li><a href="{target}">{escape(item["title"])} · {first}–{last}</a><p>{escape(item["instruction"])}</p></li>')
    lines += ["", "## 验证与待办", "", *["- "+c["name"]+"。"+c["basis"] for c in result["checks"]],
              "", *result["notes"], "", "## 固定来源", "", *result["sources"]]
    (out/art["guide"]).write_text("\n".join(lines)+"\n", encoding="utf-8")
    resources = "".join(f'<li><a href="{quote(path)}">{escape(label)}</a></li>' for path, label in links)
    pending = "".join(f'<li>{escape(c["basis"])}</li>' for c in result["checks"] if c["status"] == "pending")
    page = f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Voron V0.2r1 装配图册</title>
<style>body{{max-width:52rem;padding:1rem 2rem 3rem;margin:auto;color:#181d21;font:16px/1.65 system-ui,sans-serif}}
h1,h2{{line-height:1.3}}a{{color:#9b261a}}ol{{padding-left:1.6rem}}ol li{{margin-bottom:1.2rem}}p{{margin:.35rem 0}}
ul.links{{padding-left:1.2rem;columns:2}}img{{max-width:100%;height:auto}}@media(max-width:600px){{ul.links{{columns:1}}}}</style>
<h1>Voron V0.2r1 装配图册</h1><p>{VARIANT}</p><h2>本地资料</h2><ul class="links">{resources}</ul>
<h2>制作顺序</h2><ol>{''.join(chapters)}</ol><h2>接线图</h2><a href="{art["wiring"]}"><img alt="Voron 官方 SKR Pico V1.0 整机接线图" src="{art["wiring"]}"></a>
<h2>待实物核对</h2><ul>{pending}</ul><p>机械图、接线图、模型和固件样板来自 Voron Design。章节索引与选件清单由本项目整理。</p></html>'''
    (out/art["reference_guide"]).write_text(page, encoding="utf-8")


def build_reference(out: Path, cache: Path | None = None) -> dict:
    """Build a local release from pinned public data. Every returned artifact is relative to out."""
    out = Path(out)
    if cache is None:
        base = Path(os.environ["LOCALAPPDATA"]) if "LOCALAPPDATA" in os.environ else Path.home()/".cache"
        cache = base / "ZhizaoHarness" / "reference-cache"
    cache = Path(cache)
    out.mkdir(parents=True, exist_ok=True)
    cache.mkdir(parents=True, exist_ok=True)
    physical, unresolved = _bom(cache, out)
    inventory, printed, metrics = _export(cache, out)
    slides = _storyboard(out)
    drive = None
    if importlib.util.find_spec("cadquery") is not None:
        from .reference_drive import write_drive_view
        assembly_source = next(i for i in inventory if i["source_path"] == ARCHIVE)
        drive = write_drive_view(out, cache, assembly_source["unpacked_sha256"])
    stls = [item for item in inventory if item["path"].lower().endswith(".stl")]
    rows = physical + printed
    sources = [REPO+"/tree/"+COMMIT, DOC_REPO+"/tree/"+DOC_COMMIT, SITE,
               "https://www.vorondesign.com/js/bom_0.2.js", "https://www.vorondesign.com/js/configurator_0.2.js"]
    def verified(name, value, unit, basis):
        return dict(name=name, value=value, unit=unit, status="pass", basis=basis)
    def pending(name, basis):
        return dict(name=name, value=None, unit="", status="pending", basis=basis)
    checks = [
        verified("上游机械手册", metrics["manual_pages"], "页", "PDF 独立 Page 对象数与固定版本手册的章节页码匹配。"),
        verified("STEP 装配引用", metrics["occurrences"], "条", "ZIP 解包与 CRC 校验成功，核对 STEP 交换格式首尾及 NEXT_ASSEMBLY_USAGE_OCCURRENCE 记录。"),
        verified("STEP 实体记录", metrics["solids"], "条", "解析文件中的 MANIFOLD_SOLID_BREP 记录，重复实例以装配引用表示。"),
        verified("上游 STL 库", len(stls), "个文件", "各文件 Git 对象摘要、二进制面片数及长度校验通过。可选件和工装保存在源文件索引。"),
        verified("有数量的本变体采购行", len(physical), "行", "读取官网配置器 fresh-build 原始对象，另存完整 CSV，标注可选件与 Bowden 分支。"),
        verified("有数量的本变体打印行", len(printed), "行", "依据上游文件名数量约定，加上所选热端座、主控/树莓派安装座及手册第 192–194 页所示两个 DIN 固定座。"),
        verified("电控资料", 1, "套", "已核对 SKR Pico V1.0 的接线图与 Klipper 样板的 MCU、步进、热端和热床区段。"),
        verified("A/B 驱动装配图解", len(slides), "帧", "固定手册中第 69–81 页的原图依页码渲染；每帧记录文件摘要。"),
        pending("采购与打印", " ".join(unresolved) + " 根据地区选择电源线和入口保险配置；核实 Dragon 热端成套件是否含热敏、加热棒等重复物料。核对实物后再合并购物清单。"),
        pending("现场验收", "整机运动干涉、强度、热性能、布线可靠性及首件打印待实测。记录运动全程、接线复核、冷态温度、限位和首件尺寸。"),
    ]
    art = dict(manual="upstream/"+MANUAL, guide="guide.md", reference_guide="reference.html", storyboard="drive-sequence.html",
               assembly="upstream/V0.2r1.step", wiring="upstream/docs/"+WIRING, firmware="upstream/"+FIRMWARE,
               startup="upstream/docs/build/startup/startup.md", source_bom="upstream-bom.csv",
               inventory="source-inventory.json", parts={r["id"]: {"stl":r["spec"]} for r in printed})
    if drive:
        art["drive_viewer"]="drive-assembly.html"
        checks.append(verified("A 驱动轴承组 3D 分解", len(drive["parts"]), "个组件实例",
            "从 STEP 实例层级读取两片垫圈和两个 F623 轴承的原始形状和整机坐标。图解对应手册第 70–71 页；演示用轴向位移为 8 mm。"))
    else:
        checks.append(pending("A 驱动轴承组 3D 分解","当前 Python 环境缺少 CadQuery。安装项目 CAD 环境后可从 STEP 恢复轴承组。仍可播放 13 帧官方装配图。"))
    index = dict(mechanical_repository=REPO, commit=COMMIT, docs_repository=DOC_REPO, docs_commit=DOC_COMMIT,
                 website_url=SITE, web_snapshot_sha256=SITE_FILES, license="upstream/LICENSE",
                 variant=VARIANT, metrics=metrics, files=inventory, storyboard_frames=slides, drive_assembly=drive)
    (out/art["inventory"]).write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")
    result = dict(kind="reference_printer", params={}, bom=rows, steps=_steps(rows), checks=checks, sources=sources,
                  artifacts=art, notes=[VARIANT, "完整采购 CSV 保留配置器的所有分组及原始数量；整机模型保留上游总装的变体。",
                  "网页物料表按内容摘要固定；机械和文档仓库按各自独立的 Git 提交固定。Klipper 样板需要现场确认串口、传感器型号与电机方向。"])
    _guides(out, result)
    (out/"cad-result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--cache", type=Path)
    args = parser.parse_args()
    result = build_reference(args.out, args.cache)
    print(json.dumps({"kind": result["kind"], "guide": str(args.out/"reference.html"), "bom_rows": len(result["bom"])}, ensure_ascii=False))
