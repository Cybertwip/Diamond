"""Package the RAM64 diamond for the desktop and mobile launchers."""
import json
import os
from pathlib import Path
import plistlib
import shutil
import struct
import subprocess
import sys
from xml.etree import ElementTree

HERE = Path(__file__).resolve().parent
SVG = HERE/"icon.svg"
NS = "http://www.w3.org/2000/svg"


def render(tmp, sizes, style="desktop"):
    directory = tmp/style
    directory.mkdir(exist_ok=True)
    path = directory/"icon.svg"
    ElementTree.register_namespace("",NS)
    doc = ElementTree.parse(SVG)
    root = doc.getroot()
    plate = root.find("*[@id='plate']")
    gem = root.find("*[@id='gem']")
    if style == "ios":
        plate.attrib.update(x="0", y="0", width="1024", height="1024", rx="0", stroke="none")
        gem.set("transform","translate(46 46) scale(.91)")
    elif style == "foreground":
        root.remove(plate)
        gem.set("transform","translate(138 138) scale(.73)")
    doc.write(path, encoding="utf-8")
    if sys.platform == "darwin":
        mode = "opaque" if style == "ios" else "alpha"
        subprocess.run(["xcrun","--sdk","macosx","swift","-module-cache-path",
                        tmp.parent/"swift-cache",HERE/"render.swift",path,mode,*map(str,sizes)],
                       cwd=directory,check=True)
    else:
        for size in sizes:
            subprocess.run(["rsvg-convert","-w",str(size),"-h",str(size),
                            "-o",directory/f"{size}.png",path],check=True)
    return {size:directory/f"{size}.png" for size in sizes}


def llvm_tool(name):
    for directory in [os.environ.get("LLVM_BIN"),"/opt/homebrew/opt/llvm/bin","/usr/local/opt/llvm/bin"]:
        if directory and (Path(directory)/name).is_file():
            return Path(directory)/name
    return name


def windows(tmp):
    images = render(tmp,[16,24,32,48,64,128,256])
    # ICO entries may contain PNGs. An edge encoded as zero means 256 pixels.
    offset = 6+16*len(images)
    header = bytearray(struct.pack("<3H",0,1,len(images)))
    payload = bytearray()
    for size,png in images.items():
        data = png.read_bytes()
        edge = size % 256
        header.extend(struct.pack("<4B2H2I",edge,edge,0,0,1,32,len(data),offset))
        payload.extend(data)
        offset += len(data)
    (tmp/"icon.ico").write_bytes(header+payload)
    (tmp/"icon.rc").write_text('1 ICON "icon.ico"\n')
    subprocess.run([llvm_tool("llvm-rc"),"/no-preprocess","/fo","icon.res","icon.rc"],cwd=tmp,check=True)
    for arch,target in (("amd64","X64"),("arm64","ARM64")):
        subprocess.run([llvm_tool("llvm-cvtres"),"/machine:"+target,"/timestamp:0",
                        "/out:icon_windows_"+arch+".syso","icon.res"],cwd=tmp,check=True)


def mac(tmp, resources):
    images = render(tmp,[16,32,64,128,256,512,1024])
    folder = tmp/"RAM64.iconset"
    folder.mkdir()
    for size in (16,32,128,256,512):
        for suffix,scale in (("",1),("@2x",2)):
            shutil.copyfile(images[size*scale],folder/f"icon_{size}x{size}{suffix}.png")
    subprocess.run(["iconutil","-c","icns",folder,"-o",resources/"RAM64.icns"],check=True)
    return {"CFBundleIconFile":"RAM64.icns"}


def ios(tmp, resources, sdk):
    catalog = tmp/"Assets.xcassets"
    icons = catalog/"AppIcon.appiconset"
    icons.mkdir(parents=True)
    info = {"version":1,"author":"xcode"}
    (catalog/"Contents.json").write_text(json.dumps({"info":info}))
    entries = []
    sizes = set()
    for idiom,points,scales in (("iphone",[20,29,40,60],[2,3]),("ipad",[20,29,40,76],[1,2]),
                               ("ipad",[83.5],[2]),("ios-marketing",[1024],[1])):
        for pt in points:
            for scale in scales:
                size=int(pt*scale)
                sizes.add(size)
                entries.append(dict(idiom=idiom,size=f"{pt}x{pt}",scale=f"{scale}x",
                                    filename=f"RAM64-{size}.png"))
    images=render(tmp, sorted(sizes), "ios")
    for size,png in images.items():
        shutil.copyfile(png,icons/f"RAM64-{size}.png")
    (icons/"Contents.json").write_text(json.dumps({"info":info,"images":entries}))
    partial=tmp/"Icons.plist"
    result=subprocess.run(["xcrun","--sdk",sdk,"actool","--compile",resources,"--platform",sdk,
                    "--minimum-deployment-target","16.0","--target-device","iphone",
                    "--target-device","ipad","--app-icon","AppIcon",
                    "--output-partial-info-plist",partial,catalog],stdout=subprocess.PIPE)
    if result.returncode:
        if b"No available simulator runtimes" not in result.stdout:
            sys.stderr.buffer.write(result.stdout)
            result.check_returncode()
        # A local SDK-only install can cross-compile the app but cannot
        # produce Assets.car. Supply explicit iPhone/iPad icon files.
        print("No simulator runtime. Bundling PNG icons for local development.",flush=True)
        for size,filename in [(120,"AppIcon60x60@2x.png"),(180,"AppIcon60x60@3x.png"),
                              (76,"AppIcon76x76~ipad.png"),(152,"AppIcon76x76@2x~ipad.png"),
                              (167,"AppIcon83.5x83.5@2x~ipad.png")]:
            shutil.copyfile(images[size],resources/filename)
        return {key:{"CFBundlePrimaryIcon":{"CFBundleIconFiles":names}} for key,names in
                [("CFBundleIcons",["AppIcon60x60"]),
                 ("CFBundleIcons~ipad",["AppIcon76x76","AppIcon83.5x83.5"])]}
    return plistlib.loads(partial.read_bytes())


def android(tmp):
    # The foreground is inset so each launcher can apply its own adaptive mask.
    root=tmp/"res"
    fg=root/"drawable-nodpi"
    fg.mkdir(parents=True)
    shutil.copyfile(render(tmp,[432],"foreground")[432],fg/"ram64_gem.png")
    xml=root/"mipmap-anydpi-v26"
    xml.mkdir()
    (xml/"ic_launcher.xml").write_text("""<adaptive-icon xmlns:android="http://schemas.android.com/apk/res/android">
    <background android:drawable="@drawable/ram64_plate"/>
    <foreground android:drawable="@drawable/ram64_gem"/>
</adaptive-icon>""")
    shapes=root/"drawable"
    shapes.mkdir()
    (shapes/"ram64_plate.xml").write_text("""<shape xmlns:android="http://schemas.android.com/apk/res/android" android:shape="rectangle">
    <gradient android:angle="315" android:startColor="#174f48" android:endColor="#071b20"/>
</shape>""")
    return root
