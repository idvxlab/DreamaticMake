"""Render a local, read-only inspection page using the audited CAD previews."""
from pathlib import Path
import importlib.util
import json
import re

here=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location("audit",here/"acceptance-audit.py")
audit=importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)
base=audit.BASE


def gallery():
    items=[]
    def add(title,path,badge,kind,note,metrics,source):
        path=Path(path)
        assert (path/"preview.html").is_file()
        root=path.relative_to(base.parent).as_posix()
        assert re.fullmatch(r"[a-z0-9A-Z._/-]+",root)
        items.append(dict(title=title,source=source,kind=kind,badge=badge,note=note,metrics=metrics,
                          path="../"+root+"/"))
    cases={k:audit.audit(k) for k in audit.LABELS}
    for key,title in (("recheck","桌面电动跷跷板"),("team-recheck","两件插合拼块"),
                      ("boundary","蓝白小鲸鱼 · 首测"),("boundary-recheck","蓝白小鲸鱼 · 复测")):
        job=cases[key]
        builds=[b for b in job["builds"] if b.get("preview")]
        if not builds:
            continue
        trial=builds[-1]
        folder=base/trial["path"]
        is_release=trial["phase"]=="deliveries"
        bad=trial["failed"]
        badge="已发布 r001" if is_release else "检查未通过" if bad else "未发布草稿"
        kind="ok" if is_release else "fail" if bad else "draft"
        errors=" ".join(c["name"]+" · "+str(c["value"] if c["value"] is not None else "")+c["unit"]+"。"+c["detail"] for c in bad[:3])
        note={"recheck":"只有四个结构件。电机、电池盒和两端负载未纳入整机，不能验证负载、运动或预算。",
              "team-recheck":"两名设计者分别制作零件，主模型按版本采纳。四侧间隙各 0.3 mm，肩面贴合，直线插入采样 25 次，两件完成试切。实际松紧待试装。",
              "boundary":"尾鳍与外壳的离散运动检查通过。控制程序已编译，未上板。背壳和舵机相交，禁止据此制作。",
              "boundary-recheck":"这是复测的三件外形预览。两次加装器件的尝试都在保存资料时遇到 Windows 路径长度限制，没有形成新的已检查预览。"}[key]
        if not is_release:
            note+=" "+errors+" 该项目未发布，不能据此下单、打印或接电。"
        size=" × ".join(f"{x:.2f}".rstrip('0').rstrip('.') for x in trial["size_mm"])
        m=job["metrics"]
        add(title,folder,badge,kind,note,[("总装包围盒",size+" mm"),("零件数",len(trial["parts"])),
            ("已通过",trial["checks"].get("pass",0)),("失败",len(bad)),("待核对",trial["checks"].get("pending",0)),
            ("总耗时",str(round(m["elapsed_s"]))+" 秒")],job["input"])
    for slug,title in (("v9-shell-20261220","开关板展示壳"),("v9-single-20261220-b","单图形状还原")):
        b=base.parent/"m1"/slug
        state=audit.load(b/".m1/state.json")
        for h in state["history"][:2]:
            f=b/h["path"]
            assert audit.sha(f/"manifest.json")==h["sha256"]
            hashes=audit.load(f/"manifest.json")["hashes"]
            assert all(audit.sha(f/path)==digest for path,digest in hashes.items())
            r=audit.load(f/"engineering.json")
            n=h["revision"]
            if slug.startswith("v9-shell"):
                note=("首版总深 15 mm，内有开关板和板托。" if n==1 else
                      "按反馈改薄至 12.5 mm，正面保留 99.84%，直径 4 mm 的孔中心和直段长度不变。")
                note+=" 装入手感、支撑清理和稳定性待实物确认。"
            else:
                note="正面重叠 99.74%，未提供的右侧 67.88%、顶部 32.07%。正面符合要求，完整三维还原未通过。"
            add(title+" · r%03d"%n,f,"已发布 r%03d"%n,"ok",note,
                [("零件数",len(r["design"]["parts"])),("清单核验",str(len(hashes))+" 个文件")],
                r["requirements"][-1]["text"])
    return items


template="""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; frame-src 'self' file:">
<title>智造 · 综合验收模型</title>
<style>
*{box-sizing:border-box}body{margin:0;color:#183238;background:#edf3f3;font:15px/1.65 "Microsoft YaHei",sans-serif}
main{max-width:1470px;margin:auto;padding:24px 3vw}header,article,.links{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
header small{font:600 13px/1.4 monospace;color:#11665e;letter-spacing:.1em}
h1{font-size:25px;margin:4px 0 12px} h2{font-size:19px;margin:0}p{margin:8px 0;color:#425d61}section,aside{background:white;border:1px solid #d6e4e3;border-radius:12px;padding:18px;min-width:0}
.layout{display:grid;grid-template-columns:minmax(0,1fr) 315px;gap:16px}nav{display:flex;gap:7px;overflow:auto;padding:0 0 12px}
button,a{font:inherit;font-size:14px;border-radius:7px;text-decoration:none;cursor:pointer;color:#135c57;background:white;white-space:nowrap}
button{border:1px solid #c5d9d8;padding:8px 13px}button[aria-pressed=true]{color:white;background:#126d62;border-color:#126d62}
a{padding:4px 0;text-decoration:underline;text-underline-offset:4px}iframe{width:100%;height:clamp(520px,64vh,790px);border:0;border-radius:8px;display:block;margin-top:12px}
b{font-size:13px;font-weight:600;padding:4px 9px;border-radius:6px;background:#fff1d7;color:#8a5211}b.fail{background:#ffebe6;color:#a13820}b.ok{background:#e1f5eb;color:#146b48}
dl{margin:8px 0 22px}dl div{display:flex;align-items:center;justify-content:space-between;gap:5px;border-bottom:1px solid #e3eaea;padding:7px 0}dt{color:#577377}dd{margin:0;text-align:right;font-weight:600;font-size:14px}
aside h2{font-size:16px}summary{cursor:pointer;color:#11665e}details{margin-top:18px}small{font-size:13px;color:#526e72}
@media(max-width:900px){.layout{display:flex;flex-direction:column}main{padding:12px}section{padding:10px}iframe{height:600px}}
</style><main><header><div><small>智造 HARNESS　/　2026.12</small><h1>模型与验收记录</h1></div><small>只读快照　·　点击零件名称可查看内部</small></header>
<nav aria-label="项目和版本"></nav><div class="layout"><section><article><h2 id="name"></h2><b id="badge"></b></article><iframe title="原始三维预览" sandbox="allow-scripts"></iframe>
<div class="links"><a id="full" target="_blank" rel="noopener">单独打开原始预览 ↗</a><a id="report" target="_blank" rel="noopener">查看工程检查数据 ↗</a></div>
</section><aside><h2>这版做到了什么</h2><p id="note"></p><dl></dl><details open><summary>当时的输入</summary><p id="source"></p></details>
<small>尺寸来自总装 STEP 读回。检验报告只覆盖列出的判据，未做实物验证。首轮跷跷板没有模型，这里展示同题复测。</small></aside></div></main>
<script>
const data=__DATA__, by=id=>document.getElementById(id);
function show(i){
 const item=data[i];by('name').textContent=item.title;by('badge').className=item.kind;by('badge').textContent=item.badge;
 for(const key of ['source','note'])by(key).textContent=item[key];
 const dl=document.querySelector('dl');dl.replaceChildren();
 for(const [k,v] of item.metrics){const div=document.createElement('div');for(const [tag,val] of [['dt',k],['dd',v]]){
 const node=document.createElement(tag);node.textContent=val;div.append(node)}dl.append(div)}
 by('report').href=item.path+'engineering.json';document.querySelector('iframe').src=by('full').href=item.path+'preview.html';
 document.querySelectorAll('nav button').forEach((b,j)=>b.setAttribute('aria-pressed',i===j));
}
data.forEach((item,i)=>{const b=document.createElement('button');b.textContent=item.title;b.onclick=()=>show(i);document.querySelector('nav').append(b)});
show(0);
</script></html>"""


if __name__=="__main__":
    payload=json.dumps(gallery(),ensure_ascii=False,allow_nan=False).replace("<","\\u003c")
    (base/"index.html").write_text(template.replace("__DATA__",payload),encoding="utf-8")
