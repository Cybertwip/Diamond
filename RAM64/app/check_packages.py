"""Inspect packaged launcher icons and the embedded, tested worker."""
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import tarfile
import zipfile

from icons import llvm_tool

OUT = Path(__file__).resolve().parents[2] / "build/ram64/apps"
PAGE = (OUT / "RAM64.html").read_bytes()
WORKER = PAGE.split(b'id="kernel">', 1)[1].split(b"</script>", 1)[0]
assert b'power-ram64.v1' in WORKER and b'id="autoJoin"' in PAGE and b'lan: ["LAN"' in PAGE


def check(platform):
    if platform in ("windows", "linux"):
        for arch in ("amd64", "arm64"):
            name = f"RAM64-{platform}-{arch}"
            if platform == "windows":
                exe = OUT / ("windows-"+arch) / "RAM64.exe"
                with zipfile.ZipFile(OUT / (name+".zip")) as package:
                    assert package.namelist() == ["RAM64.exe"]
                    assert package.read("RAM64.exe") == exe.read_bytes()
                    assert WORKER in exe.read_bytes()
                    assert b"_power-ram64._tcp" in exe.read_bytes()
                table = subprocess.check_output([llvm_tool("llvm-readobj"), "--coff-resources", exe])
                assert b"GROUP_ICON" in table and b"Type: ICON " in table
            else:
                with tarfile.open(OUT / (name+".tar.gz")) as package:
                    assert set(package.getnames()) == {"RAM64", "RAM64.png", "install-linux.sh"}
                    assert package.getmember("RAM64").mode & 0o111
                    assert WORKER in package.extractfile("RAM64").read()
                    assert b"_power-ram64._tcp" in package.extractfile("RAM64").read()
                    assert package.extractfile("RAM64.png").read(8) == b"\x89PNG\r\n\x1a\n"
    elif platform == "android":
        with zipfile.ZipFile(OUT / "RAM64-debug.apk") as package:
            assert package.read("assets/index.html") == PAGE
            assert b"_power-ram64._tcp" in package.read("classes.dex")
            assert "res/mipmap-anydpi-v26/ic_launcher.xml" in package.namelist()
            assert all(not name.endswith(".p12") for name in package.namelist())
    elif platform == "macos":
        with zipfile.ZipFile(OUT / "RAM64-macos-universal.zip") as package:
            prefix = "RAM64.app/Contents/"
            info = plistlib.loads(package.read(prefix+"Info.plist"))
            assert "_power-ram64._tcp" in info["NSBonjourServices"]
            assert package.read(prefix+"Resources/"+info["CFBundleIconFile"])[:4] == b"icns"
            assert package.read(prefix+"Resources/index.html") == PAGE
    elif platform == "ios":
        for archive, prefix in [("RAM64-unsigned.ipa", "Payload/RAM64.app/"),
                                (f"RAM64-ios-simulator-{os.uname().machine}.zip", "RAM64.app/")]:
            with zipfile.ZipFile(OUT / archive) as package:
                info = plistlib.loads(package.read(prefix+"Info.plist"))
                assert "_power-ram64._tcp" in info["NSBonjourServices"]
                assert info["CFBundleIcons"]["CFBundlePrimaryIcon"]
                assert package.read(prefix+"index.html") == PAGE
                assert (prefix+"Assets.car" in package.namelist()
                        or prefix+"AppIcon60x60@3x.png" in package.namelist())
    else:
        raise ValueError(platform)
    print(platform, "passed")


if __name__ == "__main__":
    for target in sys.argv[1:] or ("windows", "linux", "macos", "ios", "android"):
        check(target)
