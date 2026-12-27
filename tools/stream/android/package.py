#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Build the Java-only Diamond Stream Android viewer using the installed Android SDK."""
import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
STAGE = ROOT / "build/stage/stream/android"
OUTPUT = ROOT / "build/package/stream/android"
SOURCES = HERE / "src/com/cybertwip/diamond/stream"


def run(*command, cwd=STAGE):
    subprocess.run([str(part) for part in command], cwd=cwd, check=True)


def sdk_path():
    home = Path.home()
    paths = [os.getenv("ANDROID_HOME"), os.getenv("ANDROID_SDK_ROOT"), home / "Library/Android/sdk",
             home / "Android/Sdk", home / "AppData/Local/Android/Sdk"]
    for path in filter(None, paths):
        if (Path(path) / "platforms/android-36/android.jar").is_file():
            return Path(path).resolve()
    raise SystemExit("Install Android SDK Platform 36 and set ANDROID_HOME.")


def jdk_tool(name):
    if home := os.getenv("JAVA_HOME"):
        return Path(home) / "bin" / (name + (".exe" if os.name == "nt" else ""))
    return name


def test(folder):
    classes = folder / "checks"
    classes.mkdir()
    java = ["Discovery", "Frames", "Identity", "MixDebug", "StreamLink", "Pad", "InputSender", "AndroidInput", "Gip"]
    api = sdk_path() / "platforms/android-36/android.jar"
    run(jdk_tool("javac"), "--release", "17", "-classpath", api, "-d", classes, *(SOURCES / (name + ".java") for name in java),
        HERE / "tests/StreamTest.java", HERE / "tests/GipTest.java")
    args = []
    if os.name == "posix":
        fixture = folder / "encoder"
        run(os.getenv("CC", "cc"), "-O2", "-Idevice/common/usb-video",
            "device/gsv1201s/test_stream.c", "device/common/usb-video/receive.c", "-o", fixture, cwd=ROOT)
        panel = folder / "panel.dvf"
        with panel.open("wb") as f:
            subprocess.run([fixture], stdout=f, cwd=folder, check=True)
        args.append(panel)
    run(jdk_tool("java"), "-ea", "-cp", os.pathsep.join(map(str, [classes, api])), "com.cybertwip.diamond.stream.StreamTest", *args)


def package(folder):
    sdk = sdk_path()
    versions = [p for p in (sdk / "build-tools").glob("*") if re.fullmatch(r"\d+\.\d+\.\d+", p.name)]
    if not versions:
        raise SystemExit("Install Android SDK Build-Tools 36.x.")
    tools = max(versions, key=lambda p: tuple(map(int, p.name.split("."))))
    lib = sdk / "platforms/android-36/android.jar"
    java = jdk_tool("java")
    aapt = tools / ("aapt2.exe" if os.name == "nt" else "aapt2")
    align = tools / ("zipalign.exe" if os.name == "nt" else "zipalign")
    signer = tools / "lib/apksigner.jar"
    res = folder / "res"
    shutil.copytree(HERE / "res", res)
    (res / "drawable-nodpi").mkdir()
    shutil.copyfile(HERE.parent / "assets/diamond-256.png", res / "drawable-nodpi/diamond.png")
    run(aapt, "compile", "--dir", res, "-o", folder / "resources.zip")
    apk = folder / "unsigned.apk"
    run(aapt, "link", "-o", apk, "--manifest", HERE / "AndroidManifest.xml", "-I", lib,
        "--java", folder, folder / "resources.zip")
    classes = folder / "classes"
    classes.mkdir()
    run(jdk_tool("javac"), "-source", "8", "-target", "8", "-Xlint:-options", "-encoding", "UTF-8",
        "-bootclasspath", os.pathsep.join(map(str, [lib, tools / "core-lambda-stubs.jar"])), "-d", classes,
        *sorted(SOURCES.glob("*.java")), folder / "com/cybertwip/diamond/stream/R.java")
    with ZipFile(folder / "classes.jar", "w") as jar:
        for path in sorted(classes.rglob("*.class")):
            jar.write(path, path.relative_to(classes))
    run(java, "-cp", tools / "lib/d8.jar", "com.android.tools.r8.D8", "--release", "--min-api", "33",
        "--lib", lib, "--output", folder, folder / "classes.jar")
    with ZipFile(apk, "a") as archive:
        archive.write(folder / "classes.dex", "classes.dex")
    aligned = folder / "aligned.apk"
    run(align, "-f", "4", apk, aligned)
    key = os.getenv("DIAMOND_STREAM_KEYSTORE")
    if key:
        signing = ["--ks", Path(key).resolve(), "--ks-key-alias", os.environ["DIAMOND_STREAM_KEY_ALIAS"],
                   "--ks-pass", "env:DIAMOND_STREAM_KS_PASS"]
        if os.getenv("DIAMOND_STREAM_KEY_PASS"):
            signing += ["--key-pass", "env:DIAMOND_STREAM_KEY_PASS"]
    else:
        debug = STAGE / "debug.keystore"
        if not debug.exists():
            run(jdk_tool("keytool"), "-genkeypair", "-keystore", debug, "-storepass", "android",
                "-alias", "androiddebugkey", "-keypass", "android", "-keyalg", "RSA", "-keysize", "2048",
                "-validity", "10000", "-dname", "CN=Android Debug,O=Android,C=US")
            debug.chmod(0o600)
        signing = ["--ks", debug, "--ks-pass", "pass:android"]
    signed = folder / "diamond-stream.apk"
    run(java, "-jar", signer, "sign", *signing, "--out", signed, aligned)
    run(java, "-jar", signer, "verify", "--verbose", signed)
    return signed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--test", action="store_true")
    args = parser.parse_args()
    STAGE.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=STAGE, prefix="build-") as tmp:
        folder = Path(tmp)
        if args.test:
            test(folder)
        signed = package(folder)
        if not args.test:
            OUTPUT.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(HERE / "README.md", folder / "README.md")
            os.replace(folder / "README.md", OUTPUT / "README.md")
            os.replace(signed, OUTPUT / signed.name)
            print("Diamond Stream Android", (OUTPUT / signed.name).relative_to(ROOT))


if __name__ == "__main__":
    main()
