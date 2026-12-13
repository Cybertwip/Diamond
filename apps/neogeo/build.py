#!/usr/bin/env python3
"""Build only NeoGeo clients, keeping toolchains and intermediate objects out of the packages."""
import argparse
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import tempfile
import zipfile

import cti

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
STAGE = ROOT / "build/stage/neogeo"
OUT = ROOT / "build/package/neogeo"
VERSION = "1.0.0"


def run(*command, env=None, cwd=HERE):
    subprocess.run(command, cwd=cwd, check=True, env={**os.environ, **(env or {})})


def go(output, platform, arch, *, source=HERE, cc=None, flags="", shared=False):
    output.parent.mkdir(parents=True, exist_ok=True)
    env = dict(GOOS=platform, GOARCH=arch, GOARM="7", CGO_ENABLED="0" if platform == "linux" else "1",
               GOCACHE=str(STAGE / "go-cache"))
    if cc:
        env["CC"] = str(cc)
    run("go", "build", "-p", os.environ.get("NEOGEO_JOBS", "4"), "-buildvcs=false", "-trimpath",
        "-ldflags=-s -w " + flags, *(["-buildmode=c-shared"] if shared else []), "-o", output, ".",
        env=env, cwd=source)


def macos(target, tmp):
    bundle = target / "hub.app"
    contents = bundle / "Contents"
    (contents / "Resources").mkdir(parents=True)
    shutil.copyfile(HERE / "art/logo.icns", contents / "Resources/NeoGeo.icns")
    (contents / "Info.plist").write_bytes(plistlib.dumps(dict(
        CFBundleIdentifier="com.cybertwip.neogeo", CFBundleDisplayName="NeoGeo",
        CFBundleName="NeoGeo", CFBundleExecutable="NeoGeo", CFBundleIconFile="NeoGeo.icns",
        CFBundlePackageType="APPL", NSHighResolutionCapable=True,
        CFBundleShortVersionString=VERSION, CFBundleVersion=VERSION, LSMinimumSystemVersion="12.0")))
    arch = "arm64" if os.uname().machine == "arm64" else "amd64"
    go(contents / "MacOS/NeoGeo", "darwin", arch)
    run("codesign", "--force", "--sign", "-", bundle)
    run("codesign", "--verify", "--strict", bundle)


def windows(target, tmp):
    source = tmp / "source"
    shutil.copytree(HERE, source, ignore=shutil.ignore_patterns("preview", "__pycache__"))
    (source / "icon.rc").write_text('1 ICON "art/logo.ico"\n')
    run("x86_64-w64-mingw32-windres", "icon.rc", "-o", "icon_windows_amd64.syso", cwd=source)
    go(source / "NeoGeo.exe", "windows", "amd64", source=source, flags="-H=windowsgui -extldflags=-static",
       cc="x86_64-w64-mingw32-gcc")
    hub = target / "hub"
    hub.mkdir()
    run("wixl", "-a", "x64", "-D", "Version=" + VERSION, "-o", hub / "NeoGeo.msi",
        "NeoGeo.wxs", cwd=source)


def android(target, tmp):
    sdk = Path(os.environ.get("ANDROID_SDK_ROOT", Path.home() / "Android/sdk"))
    ndk = Path(os.environ.get("ANDROID_NDK_HOME", Path.home() / "Android/ndk"))
    java = Path(os.environ.get("NEOGEO_JAVA_HOME", "/usr/local/opt/openjdk@21/libexec/openjdk.jdk/Contents/Home"))
    env = dict(JAVA_HOME=str(java), PATH=str(java / "bin") + os.pathsep + os.environ["PATH"])
    tools = sdk / "build-tools" / os.environ.get("NEOGEO_BUILD_TOOLS", "35.0.0")
    platform = sdk / "platforms/android-36/android.jar"
    cc = next((ndk / "toolchains/llvm/prebuilt").glob("*/bin"))
    for abi, arch, triple in (("arm64-v8a", "arm64", "aarch64-linux-android"),
                              ("armeabi-v7a", "arm", "armv7a-linux-androideabi")):
        go(tmp / "lib" / abi / "libneogeo.so", "android", arch, shared=True, cc=cc / (triple + "24-clang"))
    (tmp / "res/drawable").mkdir(parents=True)
    shutil.copyfile(HERE / "art/android.png", tmp / "res/drawable/neogeo.png")
    classes = tmp / "classes"
    classes.mkdir()
    run("javac", "-source", "8", "-target", "8", "-Xlint:-options", "-bootclasspath", platform,
        "-d", classes, *sorted((HERE / "android").glob("*.java")), env=env)
    run(tools / "d8", "--min-api", "24", "--lib", platform, "--output", tmp,
        *sorted(classes.rglob("*.class")), env=env)
    apk = tmp / "unsigned.apk"
    run(tools / "aapt", "package", "-f", "-M", HERE / "android/AndroidManifest.xml",
        "-I", platform, "-S", tmp / "res", "-F", apk)
    with zipfile.ZipFile(apk, "a", compression=zipfile.ZIP_DEFLATED) as archive:
        for item in [tmp / "classes.dex", *sorted((tmp / "lib").glob("*/*.so"))]:
            archive.write(item, item.relative_to(tmp))
    run(tools / "zipalign", "-f", "4", apk, tmp / "aligned.apk")
    keystore = Path(os.environ.get("NEOGEO_KEYSTORE", STAGE / "test.keystore"))
    if "NEOGEO_KEYSTORE" not in os.environ:
        env["NEOGEO_KEYSTORE_PASSWORD"] = "android"
        if not keystore.exists():
            run("keytool", "-genkeypair", "-keyalg", "RSA", "-keysize", "2048", "-alias", "neogeo",
                "-keystore", keystore, "-storepass:env", "NEOGEO_KEYSTORE_PASSWORD",
                "-dname", "CN=NeoGeo Development", "-validity", "3650", env=env)
    run(tools / "apksigner", "sign", "--ks", keystore, "--ks-pass", "env:NEOGEO_KEYSTORE_PASSWORD",
        "--v4-signing-enabled", "false", "--out", target / "hub.apk", tmp / "aligned.apk", env=env)
    run(tools / "apksigner", "verify", "--verbose", target / "hub.apk", env=env)


def virtua(target, tmp):
    programs = {}
    for arch, abi in (("arm", "arm32"), ("arm64", "arm64")):
        programs[abi] = tmp / abi
        go(programs[abi], "linux", arch)
    cti.package(target / "hub.cti", slug="neogeo", title="NeoGeo", version=VERSION,
                cover=HERE / "art/logo.png", programs=programs, hub=True)


if __name__ == "__main__":
    builders = {"macos": macos, "windows": windows, "android": android, "virtua": virtua}
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("platform", choices=(*builders, "all"), default="all", nargs="?")
    args = parser.parse_args()
    STAGE.mkdir(parents=True, exist_ok=True)
    OUT.mkdir(parents=True, exist_ok=True)
    for name, build in builders.items():
        if args.platform not in ("all", name):
            continue
        with tempfile.TemporaryDirectory(dir=STAGE) as d:
            temp = Path(d)
            product = temp / name
            product.mkdir()
            build(product, temp)
            previous = OUT / name
            if previous.exists():
                previous.rename(temp / "previous")
            try:
                product.rename(previous)
            except BaseException:
                if (temp / "previous").exists():
                    (temp / "previous").rename(previous)
                raise
            print(f"Built {previous}", flush=True)
