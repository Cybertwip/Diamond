#!/usr/bin/env python3
"""Package the Arduino library or check it with the native and AVR toolchains."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED

HERE = Path(__file__).resolve().parent
LIB = HERE / "RAM64"
BUILD = HERE.parents[1] / "build"
OUT = BUILD / "package/ram64/arduino"
STAGE = BUILD / "stage/ram64-arduino"


def files():
    for item in sorted(LIB.rglob("*")):
        if item.is_file() and not any(p.startswith(".") for p in item.relative_to(LIB).parts):
            yield item


def package():
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / "RAM64.zip"
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
        for src in files():
            archive.write(src, src.relative_to(HERE))
    with ZipFile(path) as archive:
        assert archive.testzip() is None
        for src in files():
            assert archive.read(src.relative_to(HERE).as_posix()) == src.read_bytes()
    print(path)


def run(*args):
    subprocess.run(args, check=True)


def test():
    STAGE.mkdir(parents=True, exist_ok=True)
    cli = os.getenv("ARDUINO_CLI") or shutil.which("arduino-cli") or (
        "/Applications/Arduino IDE.app/Contents/Resources/app/lib/backend/resources/arduino-cli")
    if not shutil.which(cli):
        raise SystemExit("Install Arduino CLI with the arduino:avr core or set ARDUINO_CLI")
    with tempfile.TemporaryDirectory(dir=STAGE) as d:
        tmp = Path(d)
        with ZipFile(OUT/"RAM64.zip") as archive:
            archive.extractall(tmp)
        lib = tmp/"RAM64"
        flags = ["-O2", "-Wall", "-Wextra", "-Werror"]
        if os.getenv("SANITIZE") == "1":
            flags.append("-fsanitize=address,undefined")
        run(os.getenv("CC","cc"), "-std=c11", *flags, "-c", lib/"src/RAM64.c", "-o", tmp/"pool.o")
        run(os.getenv("CXX","c++"), "-std=c++11", *flags, "-I", lib/"src",
            HERE/"tests/host.cpp", tmp/"pool.o", "-o", tmp/"host")
        run(tmp/"host")
        for board in ("uno", "mega"):
            for name in ("SharedHeap", "Exhaustion"):
                path = STAGE / (board + "-" + name)
                run(cli, "compile", "--fqbn", "arduino:avr:"+board, "--library", lib,
                    "--build-path", path, lib/"examples"/name)
                print(path/(name+".ino.hex"))


def sync(engine, check):
    base = engine.expanduser().resolve()/"External/arduino"
    if not (base/"assets.go").is_file() or not (base/"web_build.py").is_file():
        raise SystemExit("Expected a PowerEngine checkout containing External/arduino")
    target = base/"libraries/RAM64"
    changed = []
    for src in files():
        dst = target/src.relative_to(LIB)
        if not dst.is_file() or dst.read_bytes()!=src.read_bytes():
            changed.append((src,dst))
    if check:
        if changed:
            raise SystemExit("Out of sync\n" + "\n".join(str(d) for _,d in changed))
        print("PowerEngine library matches Diamond")
        return
    for src,dst in changed:
        dst.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(src,dst)
    # Build in isolation. Publish only this library and the compiler index.
    with tempfile.TemporaryDirectory() as d:
        web = Path(d)/"web"
        shutil.copytree(base/"web", web)
        run(os.sys.executable, "-B", base/"web_build.py", "--out", web)
        for name in ("RAM64.uno.bin.gz","RAM64.mega.bin.gz","libs.json"):
            shutil.copyfile(web/"libs"/name,base/"web/libs"/name)
    print(f"Refreshed {target} and both web bundles")


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--test",action="store_true")
    parser.add_argument("--powerengine",type=Path)
    parser.add_argument("--check",action="store_true")
    args=parser.parse_args()
    if args.powerengine:
        sync(args.powerengine,args.check)
    elif args.check:
        parser.error("--check needs --powerengine")
    else:
        package()
        if args.test:
            test()
