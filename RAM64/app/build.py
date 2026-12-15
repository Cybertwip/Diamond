#!/usr/bin/env python3
"""Build the app separately from the ARM boot images, using local SDKs."""
import argparse
import base64
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile

import icons

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
import layout

OUT = layout.STAGE / "apps"
HOME = Path.home()


def run(*args, **opts):
    subprocess.run([str(a) for a in args], check=True, **opts)


def page():
    compiler = os.getenv("WASM_CC") or next((p for p in
        [HOME/"emsdk/upstream/bin/clang", Path("/usr/local/opt/llvm/bin/clang"),
         Path("/opt/homebrew/opt/llvm/bin/clang")] if p.is_file()), "clang")
    wasm = OUT/"kernel.wasm"
    run(compiler, "--target=wasm32", "-mbulk-memory", "-std=c11", "-nostdlib", "-O3",
        "-fno-math-errno", "-ffp-contract=off", "-DBOARD=4", "-DPOOL_MIB=3",
        "-I", ROOT/"firmware", "-Wl,--no-entry,--strip-all,--import-memory,--export-memory",
        "-Wl,--export=init,--export=calculate,--export=pool",
        ROOT/"firmware/worker.c", HERE/"kernel.c", "-o", wasm)
    def read(path):
        return path.read_text(encoding="utf8")
    js = read(HERE/"worker.js").replace("__KERNEL__",base64.b64encode(wasm.read_bytes()).decode())
    mark = base64.b64encode(icons.SVG.read_bytes()).decode("ascii")
    html = (read(HERE/"index.html")
            .replace("__ICON__", mark)
            .replace("__STYLE__", read(HERE/"app.css"))
            .replace("__WORKER__", js)
            .replace("__SESSION__", read(HERE/"session.js"))
            .replace("__CLIENT__", read(HERE/"client.js")))
    (OUT/"RAM64.html").write_text(html,encoding="utf8")
    return html


def desktop(target, html, tmp, output):
    launcher = tmp/"desktop.go"
    shutil.copyfile(HERE/"desktop.go",launcher)
    # Build a package so Go includes the architecture-specific icon resources.
    for name in ("go.mod", "go.sum"):
        shutil.copyfile(HERE/name,tmp/name)
    shutil.copytree(HERE/"lan",tmp/"lan")
    shutil.copyfile(HERE/("tray_"+target+".go"),tmp/("tray_"+target+".go"))
    windows = target=="windows"
    if windows:
        icons.windows(tmp)
    else:
        mark = icons.render(tmp,[512])[512]
    (tmp/"index.html").write_text(html,encoding="utf8")
    (tmp/"embed.go").write_text('package main\nimport _ "embed"\n//go:embed index.html\nvar page []byte\n')
    for arch in ("amd64","arm64"):
        directory = output/arch
        directory.mkdir(exist_ok=True)
        run("go", "build","-buildvcs=false","-trimpath",
            "-ldflags=-s -w"+(" -H=windowsgui" if windows else ""),
            "-o",directory/("RAM64.exe" if windows else "RAM64"),".",
            cwd=tmp,env=dict(os.environ,GOOS=target,GOARCH=arch,CGO_ENABLED="0",GOWORK="off",
                             GOCACHE=str(OUT/"go-cache"),GOTOOLCHAIN="local"))
        if not windows:
            shutil.copyfile(mark,directory/"RAM64.png")
            shutil.copyfile(HERE/"install-linux.sh",directory/"install-linux.sh")
            (directory/"install-linux.sh").chmod(0o755)


def native(platform, arch, cc, dest):
    mode = "c-shared" if platform == "android" else "c-archive"
    env = dict(os.environ, GOOS=platform, GOARCH=arch, CC=cc, CGO_ENABLED="1",
               GOCACHE=str(OUT/"go-cache"), GOTOOLCHAIN="local", GOWORK="off")
    if arch == "arm":
        env["GOARM"] = "7"
    run("go", "build", "-buildvcs=false", "-trimpath", "-buildmode="+mode,
        "-ldflags=-s -w", "-o", dest, "./mobile", cwd=HERE, env=env)


def apple(target, tmp, output):
    mac = target=="macos"
    ios = target=="ios"
    sdk = {"macos":"macosx","ios":"iphoneos","simulator":"iphonesimulator"}[target]
    root = output/"RAM64.app"
    bundle = root/"Contents" if mac else root
    resources = bundle/"Resources" if mac else bundle
    binary = bundle/"MacOS"/"RAM64" if mac else bundle/"RAM64"
    resources.mkdir(parents=True,exist_ok=True)
    binary.parent.mkdir(exist_ok=True)
    info = dict(CFBundleIdentifier="org.diamond.ram64",CFBundleName="RAM64",
                CFBundleExecutable="RAM64",CFBundlePackageType="APPL",
                CFBundleShortVersionString="1.2",CFBundleVersion="3",
                NSBonjourServices=["_power-ram64._tcp"],
                NSAppTransportSecurity={"NSAllowsLocalNetworking": True},
                NSLocalNetworkUsageDescription="Find Power Intelligence and contribute math on your trusted LAN.")
    if mac:
        info.update(LSMinimumSystemVersion="13.0", NSHighResolutionCapable=True)
        info.update(icons.mac(tmp,resources))
    else:
        info.update(icons.ios(tmp,resources,sdk))
        info.update(MinimumOSVersion="16.0",UIDeviceFamily=[1,2],UILaunchScreen={},
                    UIBackgroundModes=["processing"],
                    BGTaskSchedulerPermittedIdentifiers=["org.diamond.ram64.compute.*"],
                    CFBundleSupportedPlatforms=["iPhoneOS" if ios else "iPhoneSimulator"])
    (bundle/"Info.plist").write_bytes(plistlib.dumps(info))
    shutil.copyfile(OUT/"RAM64.html",resources/"index.html")
    objects=[]
    for arch in (["arm64","x86_64"] if mac else ["arm64"] if ios else [os.uname().machine]):
        triple=arch+"-apple-"+("macos13.0" if mac else "ios16.0" if ios else "ios16.0-simulator")
        obj=tmp/("center-"+arch)
        archive=tmp/("native-"+arch+".a")
        sdkpath=subprocess.check_output(["xcrun","--sdk",sdk,"--show-sdk-path"],text=True).strip()
        cc=f'xcrun --sdk {sdk} clang -target {triple} -isysroot "{sdkpath}"'
        native("darwin" if mac else "ios", "amd64" if arch=="x86_64" else arch, cc, archive)
        run("xcrun","--sdk",sdk,"swiftc","-parse-as-library","-O","-target",triple,
            "-module-cache-path",OUT/"swift-cache","-import-objc-header",archive.with_suffix(".h"),
            HERE/"Apple.swift",archive,"-framework","Security","-framework","SystemConfiguration",
            "-lresolv","-o",obj)
        objects.append(obj)
    if mac:
        run("xcrun","lipo","-create",*objects,"-output",binary)
    else:
        shutil.copy2(objects[0],binary)
    if not ios:
        run("codesign","--force","--sign","-",root)
        run("codesign","--verify","--strict",root)


def android(tmp, output):
    sdk=Path(os.environ.get("ANDROID_SDK_ROOT") or os.environ.get("ANDROID_HOME") or HOME/"Library/Android/sdk")
    tools=sdk/"build-tools"/os.getenv("ANDROID_BUILD_TOOLS","36.1.0")
    jar=sdk/"platforms/android-36/android.jar"
    assets=tmp/"assets"
    classes=tmp/"classes"
    assets.mkdir()
    classes.mkdir()
    shutil.copyfile(OUT/"RAM64.html",assets/"index.html")
    run(tools/"aapt2","compile","--dir",icons.android(tmp),"-o",tmp/"res.zip")
    run(tools/"aapt2","link","-I",jar,"-A",assets,"--manifest",HERE/"AndroidManifest.xml",
        "-o",tmp/"base.apk",tmp/"res.zip")
    run("javac","--release","8","-Xlint:-options","-classpath",jar,"-d",classes,*HERE.glob("*.java"))
    run(tools/"d8","--min-api","26","--lib",jar,"--output",tmp,*classes.rglob("*.class"))
    ndk = os.getenv("ANDROID_NDK_HOME") or os.getenv("ANDROID_NDK_ROOT")
    roots = [Path(ndk)] if ndk else [HOME/"Android/ndk", *sorted((sdk/"ndk").glob("*"),reverse=True)]
    host = "darwin" if sys.platform=="darwin" else "linux"
    compilers = next((p for root in roots for p in (root/"toolchains/llvm/prebuilt").glob(host+"-*/bin")),None)
    if not compilers:
        raise SystemExit("Set ANDROID_NDK_HOME to an Android NDK r28 or newer.")
    with ZipFile(tmp/"base.apk","a") as apk:
        apk.write(tmp/"classes.dex","classes.dex")
        for abi,arch,prefix in (("arm64-v8a","arm64","aarch64"),("armeabi-v7a","arm","armv7a"),
                                ("x86_64","amd64","x86_64"),("x86","386","i686")):
            compiler=prefix+"-linux-android"+("eabi" if arch=="arm" else "")+"26-clang"
            library=tmp/(abi+".so")
            native("android",arch,'"'+str(compilers/compiler)+'"',library)
            apk.write(library,"lib/"+abi+"/libram64.so")
    run(tools/"zipalign","-P","16","-f","4",tmp/"base.apk",tmp/"aligned.apk")
    store=os.getenv("RAM64_ANDROID_KEYSTORE")
    if store:
        alias=os.getenv("RAM64_ANDROID_KEY_ALIAS")
        if not alias or not os.getenv("RAM64_ANDROID_STORE_PASS"):
            raise SystemExit("Set RAM64_ANDROID_KEY_ALIAS and RAM64_ANDROID_STORE_PASS for release signing.")
        signing=["--ks",store,"--ks-key-alias",alias,"--ks-pass","env:RAM64_ANDROID_STORE_PASS"]
        if os.getenv("RAM64_ANDROID_KEY_PASS"):
            signing.extend(["--key-pass","env:RAM64_ANDROID_KEY_PASS"])
        apk=tmp/"RAM64.apk"
    else:
        store=OUT/"debug.p12"
        if not store.exists():
            run("keytool","-genkeypair","-keyalg","RSA","-keysize","2048","-alias","debug",
                "-keystore",store,"-storepass","android","-keypass","android","-validity","3650",
                "-dname","CN=RAM64 Local Debug")
        signing=["--ks",store,"--ks-pass","pass:android"]
        apk=tmp/"RAM64-debug.apk"
    run(tools/"apksigner","sign",*signing,"--out",apk,tmp/"aligned.apk")
    run(tools/"apksigner","verify",apk)
    shutil.copyfile(apk,output/apk.name)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reuse-page", action="store_true",
                        help="Use the tested RAM64.html in staging")
    parser.add_argument("targets",nargs="*",default=["web"],
                        help="web (default), windows, linux, macos, ios, simulator or android")
    args=parser.parse_args()
    OUT.mkdir(exist_ok=True,parents=True)
    os.environ["TMPDIR"] = str(OUT)
    if args.reuse_page:
        html=(OUT/"RAM64.html").read_text(encoding="utf8")
        if 'id="kernel"' not in html or "__KERNEL__" in html:
            parser.error("Missing the compiled web worker")
    else:
        html=page()
    for platform in args.targets:
        print("Building",platform,flush=True)
        name = "ios-simulator" if platform == "simulator" else platform
        with tempfile.TemporaryDirectory(dir=OUT) as scratch, layout.publish(layout.APPS/name) as output:
            tmp=Path(scratch)
            if platform in ("linux","windows"):
                desktop(platform,html,tmp,output)
            elif platform in ("macos","ios","simulator"):
                apple(platform,tmp,output)
            elif platform=="android":
                android(tmp,output)
            elif platform=="web":
                shutil.copyfile(OUT/"RAM64.html",output/"RAM64.html")
            else:
                parser.error("Choose windows, linux, macos, ios, simulator, android or web")
        print(layout.APPS/name)
