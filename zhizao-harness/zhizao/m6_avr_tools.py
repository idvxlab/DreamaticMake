"""Pinned local AVR compiler and processor simulator. No network, user code or upload."""
from __future__ import annotations

import argparse
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from .m1_store import _check

# Arduino package and library indexes, plus the upstream AVR8js npm package.
# Never execute binaries from a proposed design, project or extracted user folder.
PACKS = {
    "avr-gcc-7.3.0-atmel3.6.1-arduino7-i686-w64-mingw32.zip":
        "a54f64755fff4cb792a1495e5defdd789902a2a3503982e81b898299cf39800e",
    "avr-1.8.8.tar.bz2":"a234c2a43dcd01ce54be665806f183b8e6ec4e966d2e3e0c3358b63023d6390c",
    "Servo-1.3.0.zip":"d25b0d77f10a810d24876c570410f32cc3129f9cc3d0370c861a278b969b4b38",
    "avr8js.tgz":"febfe96e73a840cdb6cc6e583433af2badb8c85421f38545cf5d802802ed35e8",
}
FQBN = "arduino:avr:nano:cpu=atmega328"
DEFAULT = Path(__file__).resolve().parents[1]/".runs"/"toolchains"/"arduino-avr"


def _archive(folder, name):
    path = folder/name
    _check(path)
    if path.stat().st_size > 60*1024*1024:
        raise ValueError("AVR 工具包超过上限")
    data = path.read_bytes()
    if sha256(data).hexdigest() != PACKS[name]:
        raise ValueError("AVR 工具包版本或摘要与锁定来源不符，未执行编译")
    return data


def _unpack(folder, tmp):
    # Extract the actual verified byte stream into an empty private directory.
    # An overwritten binary, build recipe or JS file in the cache cannot be run.
    for name in PACKS:
        buf = BytesIO(_archive(folder, name))
        if name.endswith(".zip"):
            with ZipFile(buf) as z:
                z.extractall(tmp)
        else:
            with tarfile.open(fileobj=buf) as z:
                z.extractall(tmp, filter="data")


def run(source, plan):
    """Only called with the freshly reconstructed host template and bounded numbers."""
    from .nano_avr import sketch
    if source != sketch(plan).encode("ascii"):
        raise ValueError("AVR 程序与控制计划不同")
    if os.name != "nt":
        raise FileNotFoundError("当前仅提供 Windows 版编译工具")
    node = shutil.which("node")
    if not node:
        raise FileNotFoundError("需要本机 Node.js")
    folder = Path(os.environ.get("ZHIZAO_AVR_TOOLS") or DEFAULT)
    with TemporaryDirectory(prefix="zh-avr-") as scratch:
        tmp = Path(scratch)
        _unpack(folder, tmp)
        (tmp/"sketch.cpp").write_bytes(source)
        (tmp/"plan.json").write_text(json.dumps(plan, allow_nan=False), encoding="utf8")
        core = Path("ArduinoCore-avr-1.8.8/cores/arduino")
        variant = Path("ArduinoCore-avr-1.8.8/variants/eightanaloginputs")
        servo = Path("Servo-1.3.0/src")
        env = {k:v for k,v in os.environ.items() if k.upper() in ("WINDIR","SYSTEMROOT","SYSTEMDRIVE")}
        env.update(TEMP=scratch,TMP=scratch,HOME=scratch,USERPROFILE=scratch,
                   PATH=str(tmp/"avr/bin")+os.pathsep+str(Path(os.environ["SystemRoot"])/"System32"))
        def invoke(tool, *args, timeout=30):
            executable = node if tool=="node" else str(tmp/"avr/bin"/("avr-"+tool+".exe"))
            return subprocess.run([executable,*map(str,args)], cwd=tmp, env=env, timeout=timeout,
                                  creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0),
                                  capture_output=True, check=True).stdout.decode("utf8","replace")
        opts = ["-mmcu=atmega328p","-Os","-flto"]
        defs = ["-DF_CPU=16000000L","-DARDUINO=10819","-DARDUINO_AVR_NANO","-DARDUINO_ARCH_AVR"]
        include = ["-I"+str(p) for p in (core,variant,servo)]
        langs = {".c":["-std=gnu11","-fno-fat-lto-objects"],
                 ".cpp":["-std=gnu++11","-fno-exceptions","-fno-threadsafe-statics"],
                 ".S":["-x","assembler-with-cpp"]}
        objects = []
        for f in [Path("sketch.cpp"),servo/"avr/Servo.cpp",*sorted(p.relative_to(tmp) for p in (tmp/core).iterdir())]:
            if f.suffix not in langs:
                continue
            obj = f.name+".o"
            invoke("g++" if f.suffix==".cpp" else "gcc","-c",*opts,*langs[f.suffix],
                   "-ffunction-sections","-fdata-sections",*defs,*include,f,"-o",obj)
            objects.append(obj)
        invoke("gcc-ar","rcs","core.a",*objects[2:])
        invoke("gcc",*opts,"-fuse-linker-plugin","-Wl,--gc-sections",*objects[:2],"core.a","-lm","-o","nano.elf")
        invoke("objcopy","-O","ihex","-R",".eeprom","nano.elf","nano.hex")
        invoke("objcopy","-O","binary","-R",".eeprom","nano.elf","nano.bin")
        # Prove the packaged HEX and the bytes simulated represent the same image.
        invoke("objcopy","-I","ihex","-O","binary","nano.hex","readback.bin")
        raw, hex_data = (tmp/"nano.bin").read_bytes(), (tmp/"nano.hex").read_bytes()
        text,data,bss = map(int,invoke("size","nano.elf").splitlines()[-1].split()[:3])
        if (raw != (tmp/"readback.bin").read_bytes() or len(raw)!=text+data
                or not 0<len(raw)<=30720 or not 0<data+bss<=2048):
            raise ValueError("AVR HEX 回读不一致或资源超出目标板")
        meta = dict(status="pass", fqbn=FQBN, compiler=invoke("g++","--version").splitlines()[0],
                    core="Arduino AVR Boards 1.8.8", library="Servo 1.3.0", compiler_packages=PACKS,
                    flash_bytes=text+data, flash_limit=30720, static_ram_bytes=data+bss, ram_limit=2048,
                    source_sha256=sha256(source).hexdigest(), image_sha256=sha256(raw).hexdigest(),
                    size=len(hex_data), sha256=sha256(hex_data).hexdigest())
        observation = json.loads(invoke("node", Path(__file__).with_name("m6_avr_sim.cjs"), timeout=75))
        if observation["image_sha256"] != meta["image_sha256"]:
            raise ValueError("仿真镜像与本次编译结果不一致")
        return meta, hex_data, observation


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="仅从本地复制锁定版本的 AVR 工具压缩包，不解包运行")
    parser.add_argument("source",type=Path)
    parser.add_argument("--dest",type=Path,default=DEFAULT)
    opt = parser.parse_args()
    opt.dest.mkdir(parents=True,exist_ok=True)
    for name in PACKS:
        verified = _archive(opt.source, name)
        target = opt.dest/name
        if target.exists():
            _archive(opt.dest,name)
        else:
            with target.open("xb") as out:
                out.write(verified)
    print("已校验四个离线工具包")
