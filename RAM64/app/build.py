#!/usr/bin/env python3
"""Build the app separately from the ARM boot images, using local SDKs."""
import argparse
import base64
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import tarfile
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED

import icons

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
OUT = ROOT.parent / "build/ram64/apps"
HOME = Path.home()


def run(*args, **opts):
    subprocess.run([str(a) for a in args], check=True, **opts)


def page():
    sample = ROOT / "samples"
    compiler = os.getenv("WASM_CC") or next((p for p in
        [HOME/"emsdk/upstream/bin/clang", Path("/usr/local/opt/llvm/bin/clang"),
         Path("/opt/homebrew/opt/llvm/bin/clang")] if p.is_file()), "clang")
    wasm = OUT/"kernel.wasm"
    run(compiler, "--target=wasm32", "-mbulk-memory", "-std=c11", "-nostdlib", "-O3",
        "-fno-math-errno", "-ffp-contract=off", "-DBOARD=4", "-DPOOL_MIB=64",
        "-I", ROOT/"firmware", "-Wl,--no-entry,--strip-all,--export-memory",
        "-Wl,--export=init,--export=exchange,--export=calculate,--export=mailbox,--export=pool",
        ROOT/"firmware/worker.c", HERE/"kernel.c", "-o", wasm)
    def read(path):
        return path.read_text(encoding="utf8")
    js = read(HERE/"worker.js").replace("__KERNEL__",base64.b64encode(wasm.read_bytes()).decode())
    css = read(sample/"ui.css")+"\n"+read(HERE/"app.css")
    html = read(sample/"index.html")
    mark = base64.b64encode(icons.SVG.read_bytes()).decode("ascii")
    html = html.replace("</head>",f'<link rel="icon" href="data:image/svg+xml;base64,{mark}"></head>')
    html = html.replace('<link rel="stylesheet" href="/ui.css"><script defer src="/ui.js"></script>',
                        "<style>"+css+"</style>")
    html = html.replace('<span id="mode">','<button id="pair">Join center</button><span id="mode">')
    html = html.replace('</body>', read(HERE/"panel.html")+
        '<script type="text/plain" id="kernel">'+js+'</script><script>'+
        read(HERE/"client.js")+'</script><script>'+read(sample/"ui.js")+'</script></body>')
    if '<script defer src="/ui.js">' in html or 'id="kernel"' not in html or 'id="pair"' not in html:
        raise ValueError("Could not embed the compute center")
    (OUT/"RAM64.html").write_text(html,encoding="utf8")
    return html


def desktop(target, html, tmp):
    launcher = tmp/"desktop.go"
    shutil.copyfile(HERE/"desktop.go",launcher)
    # Build a package so Go includes the architecture-specific icon resources.
    for name in ("go.mod", "go.sum"):
        shutil.copyfile(HERE/name,tmp/name)
    windows = target=="windows"
    if windows:
        icons.windows(tmp)
    else:
        mark = icons.render(tmp,[512])[512]
    (tmp/"index.html").write_text(html.replace('</body>',"""<script>
setInterval(()=>fetch('/alive').catch(()=>{}),20000);
</script></body>"""),encoding="utf8")
    (tmp/"embed.go").write_text('package main\nimport _ "embed"\n//go:embed index.html\nvar page []byte\n')
    for arch in ("amd64","arm64"):
        directory = OUT/(target+"-"+arch)
        directory.mkdir(exist_ok=True)
        run("go", "build","-buildvcs=false","-trimpath",
            "-ldflags=-s -w"+(" -H=windowsgui" if windows else ""),
            "-o",directory/("RAM64.exe" if windows else "RAM64"),".",
            cwd=tmp,env=dict(os.environ,GOOS=target,GOARCH=arch,CGO_ENABLED="0",GOWORK="off",
                             GOCACHE=str(OUT/"go-cache"),GOTOOLCHAIN="local"))
        if windows:
            with ZipFile(OUT/f"RAM64-windows-{arch}.zip","w",ZIP_DEFLATED) as archive:
                archive.write(directory/"RAM64.exe","RAM64.exe")
        else:
            shutil.copyfile(mark,directory/"RAM64.png")
            shutil.copyfile(HERE/"install-linux.sh",directory/"install-linux.sh")
            (directory/"install-linux.sh").chmod(0o755)
            with tarfile.open(OUT/f"RAM64-linux-{arch}.tar.gz","w:gz") as archive:
                for name in ("RAM64","RAM64.png","install-linux.sh"):
                    archive.add(directory/name,arcname=name)


def apple(target, tmp):
    mac = target=="macos"
    ios = target=="ios"
    sdk = {"macos":"macosx","ios":"iphoneos","simulator":"iphonesimulator"}[target]
    root = OUT/target/"RAM64.app"
    bundle = root/"Contents" if mac else root
    resources = bundle/"Resources" if mac else bundle
    binary = bundle/"MacOS"/"RAM64" if mac else bundle/"RAM64"
    resources.mkdir(parents=True,exist_ok=True)
    binary.parent.mkdir(exist_ok=True)
    info = dict(CFBundleIdentifier="org.diamond.ram64",CFBundleName="RAM64",
                CFBundleExecutable="RAM64",CFBundlePackageType="APPL",
                CFBundleShortVersionString="1.0",CFBundleVersion="1",
                NSBonjourServices=["_power-ram64._tcp"],
                NSAppTransportSecurity={"NSAllowsLocalNetworking": True},
                NSLocalNetworkUsageDescription="Find Power Intelligence and contribute math on your trusted LAN.")
    if mac:
        info.update(LSMinimumSystemVersion="13.0", NSHighResolutionCapable=True)
        info.update(icons.mac(tmp,resources))
    else:
        info.update(icons.ios(tmp,resources,sdk))
        info.update(MinimumOSVersion="16.0",UIDeviceFamily=[1,2],UILaunchScreen={},
                    CFBundleSupportedPlatforms=["iPhoneOS" if ios else "iPhoneSimulator"])
    (bundle/"Info.plist").write_bytes(plistlib.dumps(info))
    shutil.copyfile(OUT/"RAM64.html",resources/"index.html")
    objects=[]
    for arch in (["arm64","x86_64"] if mac else ["arm64"] if ios else [os.uname().machine]):
        triple=arch+"-apple-"+("macos13.0" if mac else "ios16.0" if ios else "ios16.0-simulator")
        obj=tmp/("center-"+arch)
        run("xcrun","--sdk",sdk,"swiftc","-parse-as-library","-O","-target",triple,
            "-module-cache-path",OUT/"swift-cache",HERE/"Apple.swift","-o",obj)
        objects.append(obj)
    if mac:
        run("xcrun","lipo","-create",*objects,"-output",binary)
    else:
        shutil.copy2(objects[0],binary)
    if ios:
        with ZipFile(OUT/"RAM64-unsigned.ipa","w",ZIP_DEFLATED) as ipa:
            for f in sorted(root.rglob("*")):
                if f.is_file() and "_CodeSignature" not in f.parts:
                    ipa.write(f,"Payload/"+str(f.relative_to(root.parent)))
    else:
        run("codesign","--force","--sign","-",root)
        run("codesign","--verify","--strict",root)
        name = "macos-universal" if mac else "ios-simulator-"+os.uname().machine
        run("ditto","-c","-k","--keepParent",root,OUT/f"RAM64-{name}.zip")


def android(tmp):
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
    run("javac","--release","8","-Xlint:-options","-classpath",jar,"-d",classes,HERE/"MainActivity.java")
    run(tools/"d8","--min-api","26","--lib",jar,"--output",tmp,*classes.rglob("*.class"))
    with ZipFile(tmp/"base.apk","a") as apk:
        apk.write(tmp/"classes.dex","classes.dex")
    run(tools/"zipalign","-f","4",tmp/"base.apk",tmp/"aligned.apk")
    store=OUT/"debug.p12"
    if not store.exists():
        run("keytool","-genkeypair","-keyalg","RSA","-keysize","2048","-alias","debug",
            "-keystore",store,"-storepass","android","-keypass","android","-validity","3650",
            "-dname","CN=RAM64 Local Debug")
    apk=OUT/"RAM64-debug.apk"
    run(tools/"apksigner","sign","--ks",store,"--ks-pass","pass:android","--out",apk,tmp/"aligned.apk")
    run(tools/"apksigner","verify",apk)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reuse-page", action="store_true",
                        help="Package the tested RAM64.html in the output directory")
    parser.add_argument("targets",nargs="*",default=["web"],
                        help="web (default), windows, linux, macos, ios, simulator or android")
    args=parser.parse_args()
    OUT.mkdir(exist_ok=True,parents=True)
    if args.reuse_page:
        html=(OUT/"RAM64.html").read_text(encoding="utf8")
        if 'id="kernel"' not in html or "__KERNEL__" in html:
            parser.error("Missing the compiled web worker")
    else:
        html=page()
    for platform in args.targets:
        print("Building",platform,flush=True)
        with tempfile.TemporaryDirectory(dir=OUT) as scratch:
            tmp=Path(scratch)
            if platform in ("linux","windows"):
                desktop(platform,html,tmp)
            elif platform in ("macos","ios","simulator"):
                apple(platform,tmp)
            elif platform=="android":
                android(tmp)
            elif platform!="web":
                parser.error("Choose windows, linux, macos, ios, simulator, android or web")
    print(OUT)
