"""Embed the actual triangulated CAD parts in a dependency-free offline viewer."""
import json
from pathlib import Path


def write_viewer(path, kind, parts, steps, travel, joint=None, linkage=None,kinematics=None):
    meshes=[]
    for p in parts:
        verts,tris=p.shape.tessellate(*((0.08,0.2) if kind=="m1" else (0.3,0.35)))
        meshes.append(dict(id=p.id,name=p.name,color=p.color,stage=p.stage,moving=p.moving,approach=p.approach,
                           vertices=[[round(x,3) for x in v.toTuple()] for v in verts],
                           faces=tris))
    _render(path,dict(kind=kind,parts=meshes,steps=steps,travel=travel,joint=joint,linkage=linkage,
                      kinematics=kinematics))


def _render(path,payload):
    template=Path(__file__).with_name("cad-viewer.html").read_text(encoding="utf-8")
    if payload["kind"]=="m1":
        script=Path(__file__).with_name("cad-assembly.js").read_text(encoding="utf-8")
        template=template.replace("/*M1_ASSEMBLY*/",script).replace("装配与行程","总装预览")
    data=json.dumps(payload,ensure_ascii=False,separators=(",",":"),allow_nan=False)
    path.write_text(template.replace("/*CAD_DATA*/", data.replace("<","\\u003c")),encoding="utf-8",newline="\n")


def extract(html,design):
    # Only read the JSON line from a generated preview. A reused release can
    # contain an older renderer, which must not carry over into a new guide.
    line=html.partition("\nconst data=")[2].partition(";\n")[0]
    data=json.loads(line)
    if (data.get("kind")!="m1" or data.get("kinematics")!=design.get("motion")
            or [(p["id"],p["name"],p["color"]) for p in data["parts"]]!=
               [(p["id"],p["name"],p["color"]) for p in design["parts"]]):
        raise ValueError("预览零件或运动与装配版本不一致")
    return data


def trigger_timing(report,assembly_sha256):
    """Project only a complete, independently simulated one-shot trajectory."""
    from .m1_rules import digest
    from .m6_drive_load import _joint
    fw=(report.get("systems") or {}).get("firmware") or {}
    evidence=fw.get("virtual_io") or {}
    motion=report["design"].get("motion") or {}
    receipt=report.get("motion") or {}
    if (not motion.get("joints") or (fw.get("enable") or {}).get("mode")!="once_low"
            or evidence.get("status")!="pass"):
        return
    try:
        outputs=fw["outputs"]
        if (not assembly_sha256 or receipt["source_sha256"]!=assembly_sha256 or receipt["spec"]!=motion
                or fw["motion_spec_sha256"]!=digest(motion) or fw["motion_assembly_sha256"]!=assembly_sha256
                or not fw["source_sha256"] or fw["source_sha256"]!=evidence["source_sha256"]
                or evidence.get("input_kind")!=fw.get("input_kind")
                or evidence["button_pin"]!=fw["enable"]["pin"] or evidence["cycles"]!=fw["enable"]["cycles"]
                or abs(motion["period_s"]*1000-evidence["motion_ms"])>1e-6
                or len(outputs)!=len(evidence["channels"]) or len(outputs)!=len(motion["joints"])
                or {o["joint"] for o in outputs}!=set(range(len(motion["joints"])))):
            return
        for output,trace in zip(outputs,evidence["channels"]):
            joint=_joint(output,motion)[0]
            sources=(joint,output,output["joint_evidence"],trace)
            if any("time_law" in source for source in sources) and not all(
                    source.get("time_law")=="rest_ends" for source in sources):
                return
            if (trace["pin"]!=output["pin"] or trace["start_us"]!=trace["home_us"]
                    or trace["stopped"] is not True or joint["cycles"]!=evidence["cycles"]
                    or output["kind"]!="servo" or output["drive"][1]!=evidence["period_ms"]):
                return
        laws={j.get("time_law") for j in motion["joints"]}
        if len(laws)!=1:
            return
        return dict(motion_ms=evidence["motion_ms"],home_ms=evidence["home_ms"],
                    cycles=evidence["cycles"],button_pin=evidence["button_pin"],
                    **({"input_kind":fw["input_kind"]} if fw.get("input_kind") else {}),
                    **({"time_law":"rest_ends"} if "rest_ends" in laws else {}),
                    source_sha256=fw["source_sha256"],assembly_sha256=assembly_sha256)
    except (KeyError,IndexError,TypeError,ValueError,ArithmeticError,AttributeError):
        return


def refresh(path,walkthrough,design,*,trigger=None):
    data=extract(path.read_text(encoding="utf-8"),design)
    data["walkthrough"]=walkthrough
    data.pop("trigger",None)
    if trigger:
        data["trigger"]=trigger
    _render(path,data)
