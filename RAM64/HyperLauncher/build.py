#!/usr/bin/env python3
"""Package the native Hyper64 launchers independently of Diamond firmware."""
import argparse
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
OUT = ROOT / "build/package/hyperram"
STAGE = ROOT / "build/stage/hyperram"
NATIVE = HERE/"native"
APP = HERE.parent/"app"
SDK = Path(os.getenv("ANDROID_SDK_ROOT") or os.getenv("ANDROID_HOME") or
           Path.home()/("Library/Android/sdk" if sys.platform == "darwin" else "Android/Sdk"))
TOOLS = SDK / "build-tools" / os.getenv("ANDROID_BUILD_TOOLS","36.1.0")
ANDROID = SDK / "platforms/android-36/android.jar"


def run(*cmd):
    subprocess.run(cmd,check=True,cwd=ROOT)


def compile_desktop(tmp, target, dest):
    source = tmp/"source"
    shutil.copytree(NATIVE, source)
    env = dict(os.environ, CGO_ENABLED="0", GOWORK="off", GOTOOLCHAIN="local")
    if target:
        env.update(GOOS=target, GOARCH="amd64")
    if target == "windows":
        prefix="" if sys.platform=="win32" else "x86_64-w64-mingw32-"
        png=(HERE/"HyperRAM.png").read_bytes()
        (source/"Hyper64.ico").write_bytes(struct.pack("<HHHBBBBHHII",0,1,1,0,0,0,0,1,32,len(png),22)+png)
        subprocess.run([prefix+"windres","desktop.rc","-O","coff","-o","resource_windows_amd64.syso"],
                       cwd=source,check=True)
    subprocess.run(["go","build","-trimpath","-buildvcs=false","-ldflags=-s -w","-o",dest,"."],
                   cwd=source,env=env,check=True)


def desktop(tmp, target):
    windows = target == "windows"
    name = "Hyper64-" + ("Windows" if windows else "Linux")
    package = OUT/name
    package.mkdir(exist_ok=True)
    binary = "Hyper64.exe" if windows else "Hyper64"
    compile_desktop(tmp, target, package/binary)
    for source in [HERE/"HyperRAM.png",HERE/"portable/hyperram.h",HERE/"tests/Client.c",HERE/"README.md"]:
        shutil.copy2(source,package)
    with ZipFile(OUT/(name+".zip"),"w",compression=ZIP_DEFLATED) as archive:
        for filename in (binary,"HyperRAM.png","hyperram.h","Client.c","README.md"):
            archive.write(package/filename,name+"/"+filename)
    print(package)


def android(tmp):
    # One Android package, signing identity and native launcher for both entry points.
    run(sys.executable,"-B",APP/"build.py","android")
    package=ROOT/"build/package/ram64/apps/android"
    apk=next(package.glob("Hyper64*.apk"))
    shutil.copy2(apk,OUT/apk.name)
    print(OUT/apk.name)


def check(tmp,target):
    if target=="macos":
        run(sys.executable,"-B",HERE/"macos/tests/check.py")
    elif target=="android":
        apk=OUT/("Hyper64.apk" if os.getenv("RAM64_ANDROID_KEYSTORE") else "Hyper64-debug.apk")
        run(TOOLS/"apksigner","verify",apk)
        run(TOOLS/"zipalign","-c","-P","16","4",apk)
        run(sys.executable,"-B",APP/"check_packages.py","android")
    else:
        windows=target=="windows"
        package=OUT/("Hyper64-Windows" if windows else "Hyper64-Linux")
        launcher=package/("Hyper64.exe" if windows else "Hyper64")
        with ZipFile(package.with_suffix(".zip")) as archive:
            if archive.testzip(): raise ValueError("Damaged desktop ZIP")
            assert archive.read(package.name+"/"+launcher.name).startswith(b"MZ" if windows else b"\x7fELF")
            assert not any(p.endswith((".jar",".class")) for p in archive.namelist())
        subprocess.run(["go","test","./..."],cwd=NATIVE,check=True)
        if (windows and os.name!="nt") or (not windows and sys.platform!="linux"):
            launcher=tmp/("host.exe" if os.name=="nt" else "host")
            compile_desktop(tmp,None,launcher)
        run(launcher,"--test","16")
        client=tmp/("client.exe" if os.name=="nt" else "client")
        run(os.getenv("CC","cc"),"-O2","-Wall","-Werror","-DHYPER64_TCP",package/"Client.c","-o",client,
            *(["-lws2_32"] if os.name=="nt" else []))
        run(launcher,"--run","16",client,"two words")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check",action="store_true")
    parser.add_argument("targets",nargs="*")
    opt=parser.parse_args()
    defaults=["windows","linux"]
    if sys.platform=="darwin": defaults.insert(0,"macos")
    if ANDROID.is_file() and TOOLS.is_dir(): defaults.append("android")
    OUT.mkdir(parents=True,exist_ok=True)
    STAGE.mkdir(parents=True,exist_ok=True)
    for target in opt.targets or defaults:
        if target not in ("windows","linux","macos","android"):
            parser.error("Choose macos, linux, windows or android")
        with tempfile.TemporaryDirectory(dir=STAGE) as temp:
            tmp=Path(temp)
            if opt.check: check(tmp,target)
            elif target=="macos": run("sh",HERE/"macos/package.sh")
            elif target=="android": android(tmp)
            else: desktop(tmp,target)


if __name__=="__main__":
    main()
