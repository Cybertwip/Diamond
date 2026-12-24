#!/usr/bin/env python3
"""Package the HyperRAM launcher without rebuilding board or LAN worker apps."""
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
JAVA = HERE / "portable"
MAIN = "org.diamond.hyperram.HyperRAM"
SDK = Path(os.getenv("ANDROID_SDK_ROOT") or os.getenv("ANDROID_HOME") or
           Path.home()/("Library/Android/sdk" if sys.platform == "darwin" else "Android/Sdk"))
TOOLS = SDK / "build-tools" / os.getenv("ANDROID_BUILD_TOOLS","36.1.0")
ANDROID = SDK / "platforms/android-36/android.jar"


def run(*cmd):
    subprocess.run(cmd,check=True,cwd=ROOT)


def desktop(tmp, target):
    windows = target == "windows"
    name = "HyperRAM-" + ("Windows" if windows else "Linux")
    package = OUT/name
    package.mkdir(exist_ok=True)
    classes = tmp/"classes"
    classes.mkdir()
    run("javac","--release","11","-encoding","UTF-8","-d",classes,*JAVA.glob("*.java"))
    shutil.copy2(HERE/"HyperRAM.png",classes)
    run("jar","--create","--file",package/"HyperRAM.jar","--main-class",MAIN,"-C",classes,".")
    extra=[]
    if windows:
        prefix="" if sys.platform=="win32" else "x86_64-w64-mingw32-"
        if shutil.which(prefix+"gcc") and shutil.which(prefix+"windres"):
            png=(HERE/"HyperRAM.png").read_bytes()
            ico=tmp/"HyperRAM.ico"
            ico.write_bytes(struct.pack("<HHHBBBBHHII",0,1,1,0,0,0,0,1,32,len(png),22)+png)
            rc=tmp/"resource.rc"
            rc.write_text(f'1 ICON "{ico.as_posix()}"\n')
            run(prefix+"windres",rc,"-O","coff","-o",tmp/"resource.o")
            run(prefix+"gcc","-O2","-Wall","-Werror","-mwindows","-municode","-s",JAVA/"Windows.c",
                tmp/"resource.o","-o",package/"HyperRAM.exe")
            extra.append("HyperRAM.exe")
        (package/"HyperRAM.cmd").write_text('@echo off\r\njava -jar "%~dp0HyperRAM.jar" %*\r\n')
    else:
        script=package/"HyperRAM"
        script.write_text('#!/bin/sh\nexec java -jar "$(dirname "$0")/HyperRAM.jar" "$@"\n')
        script.chmod(0o755)
    for source in [HERE/"HyperRAM.png",JAVA/"hyperram.h",HERE/"tests/Client.c",HERE/"README.md"]:
        shutil.copy2(source,package)
    with ZipFile(OUT/(name+".zip"),"w",compression=ZIP_DEFLATED) as archive:
        for filename in ("HyperRAM.cmd" if windows else "HyperRAM","HyperRAM.jar","HyperRAM.png","hyperram.h","Client.c","README.md",*extra):
            archive.write(package/filename,name+"/"+filename)
    print(package)


def android(tmp):
    classes=tmp/"classes"
    classes.mkdir()
    resources=tmp/"res/drawable-nodpi"
    resources.mkdir(parents=True)
    shutil.copy2(HERE/"HyperRAM.png",resources/"hyperram.png")
    run(TOOLS/"aapt2","compile","--dir",tmp/"res","-o",tmp/"res.zip")
    run(TOOLS/"aapt2","link","-I",ANDROID,"--manifest",HERE/"android/AndroidManifest.xml",
        "-o",tmp/"base.apk",tmp/"res.zip")
    run("javac","--release","8","-encoding","UTF-8","-Xlint:-options","-classpath",ANDROID,
        "-d",classes,JAVA/"HyperPool.java",HERE/"android/MainActivity.java")
    run(TOOLS/"d8","--min-api","26","--lib",ANDROID,"--output",tmp,*classes.rglob("*.class"))
    with ZipFile(tmp/"base.apk","a") as apk:
        apk.write(tmp/"classes.dex","classes.dex")
    run(TOOLS/"zipalign","-f","4",tmp/"base.apk",tmp/"aligned.apk")
    store=STAGE/"debug.p12"
    if not store.exists():
        run("keytool","-genkeypair","-keyalg","RSA","-keysize","2048","-alias","debug",
            "-keystore",store,"-storepass","android","-keypass","android","-validity","3650",
            "-dname","CN=HyperRAM Local Debug")
    run(TOOLS/"apksigner","sign","--ks",store,"--ks-pass","pass:android",
        "--out",tmp/"HyperRAM-debug.apk",tmp/"aligned.apk")
    run(TOOLS/"apksigner","verify",tmp/"HyperRAM-debug.apk")
    shutil.copy2(tmp/"HyperRAM-debug.apk",OUT)
    print(OUT/"HyperRAM-debug.apk")


def check(tmp,target):
    if target=="macos":
        run(sys.executable,"-B",HERE/"macos/tests/check.py")
    elif target=="android":
        run(TOOLS/"apksigner","verify",OUT/"HyperRAM-debug.apk")
        run(TOOLS/"zipalign","-c","4",OUT/"HyperRAM-debug.apk")
    else:
        package=OUT/("HyperRAM-Windows" if target=="windows" else "HyperRAM-Linux")
        with ZipFile(package.with_suffix(".zip")) as archive:
            if archive.testzip(): raise ValueError("Damaged desktop ZIP")
        jar=package/"HyperRAM.jar"
        run("java","-jar",jar,"--test","16")
        run("javac","--release","11","-cp",jar,"-d",tmp,HERE/"tests/PoolTest.java")
        run("java","-cp",os.pathsep.join((str(tmp),str(jar))),"org.diamond.hyperram.PoolTest")
        client=tmp/("client.exe" if os.name=="nt" else "client")
        run(os.getenv("CC","cc"),"-O2","-Wall","-Werror",package/"Client.c","-o",client,
            *(["-lws2_32"] if os.name=="nt" else []))
        run("java","-jar",jar,"--run","16",client,"two words")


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
