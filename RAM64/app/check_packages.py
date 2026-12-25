"""Inspect the launchers as published, including icons and the tested worker."""
from pathlib import Path
import plistlib
import subprocess
import sys
import zipfile

from icons import llvm_tool

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import layout

if sys.argv[1:] != ["android"]:
    PAGE = (layout.STAGE / "apps/RAM64.html").read_bytes()
    WORKER = PAGE.split(b'id="kernel">', 1)[1].split(b"</script>", 1)[0]
    assert b'power-ram64.v1' in PAGE and b'WebAssembly.Memory' in WORKER
    assert all(name in PAGE for name in (b'id="graph"', b'id="cpus"', b'id="ram"'))
    assert all(name not in PAGE for name in (b'id="run"', b'/matrix.csv', b'Join center'))


def contents(folder):
    return {item.name for item in folder.iterdir() if item.name != ".DS_Store"}


def check(platform):
    folder = layout.APPS / ("ios-simulator" if platform == "simulator" else platform)
    if platform in ("windows", "linux"):
        assert contents(folder) == {"amd64", "arm64"}
        for arch in ("amd64", "arm64"):
            root = folder / arch
            if platform == "windows":
                assert contents(root) == {"RAM64.exe"}
                exe = root / "RAM64.exe"
                table = subprocess.check_output([llvm_tool("llvm-readobj"), "--coff-resources", exe])
                assert b"GROUP_ICON" in table and b"Type: ICON " in table
            else:
                assert contents(root) == {"RAM64", "RAM64.png", "install-linux.sh"}
                exe = root / "RAM64"
                assert exe.stat().st_mode & 0o111
                assert (root/"install-linux.sh").stat().st_mode & 0o111
                assert (root/"RAM64.png").read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
            data = exe.read_bytes()
            assert WORKER in data and b"_power-ram64._tcp" in data
            assert b"&rank=1" in data and b"/worker" in data
            if platform == "windows":
                assert b"Shell_NotifyIconW" in data
    elif platform == "android":
        files = contents(folder)
        assert files in ({"Hyper64-debug.apk"}, {"Hyper64.apk"})
        with zipfile.ZipFile(folder / next(iter(files))) as package:
            assert "assets/index.html" not in package.namelist()
            assert not any(name.endswith((".dex",".jar",".class")) for name in package.namelist())
            for abi in ("arm64-v8a","armeabi-v7a","x86_64","x86"):
                library = package.read("lib/"+abi+"/libram64.so")
                assert library.startswith(b"\x7fELF") and b"&rank=1" in library
                assert b"Hyper64Configure" in library and b"_power-ram64._tcp" in library
                assert b"ANativeActivity_onCreate" in library and b"Hyper64Screen" in library
            assert "res/mipmap-anydpi-v26/ic_launcher.xml" in package.namelist()
            assert all(not name.endswith(".p12") for name in package.namelist())
    elif platform in ("macos", "ios", "simulator"):
        assert contents(folder) == {"RAM64.app"}
        app = folder / "RAM64.app"
        mac = platform == "macos"
        bundle = app/"Contents" if mac else app
        resources = bundle/"Resources" if mac else bundle
        binary = bundle/"MacOS/RAM64" if mac else bundle/"RAM64"
        assert binary.stat().st_mode & 0o111
        assert b"&rank=1" in binary.read_bytes()
        info = plistlib.loads((bundle/"Info.plist").read_bytes())
        assert "_power-ram64._tcp" in info["NSBonjourServices"]
        assert (resources/"index.html").read_bytes() == PAGE
        if mac:
            assert (resources/info["CFBundleIconFile"]).read_bytes()[:4] == b"icns"
            assert b"NSStatusBar" in binary.read_bytes()
        else:
            assert "processing" in info["UIBackgroundModes"]
            assert info["BGTaskSchedulerPermittedIdentifiers"] == ["org.diamond.ram64.compute.*"]
            assert info["CFBundleSupportedPlatforms"] == ["iPhoneOS" if platform == "ios" else "iPhoneSimulator"]
            assert info["CFBundleIcons"]["CFBundlePrimaryIcon"]
            assert (resources/"Assets.car").exists() or (resources/"AppIcon60x60@3x.png").exists()
        if platform != "ios":
            subprocess.run(["codesign", "--verify", "--strict", app], check=True)
    elif platform == "web":
        assert contents(folder) == {"RAM64.html"}
        assert (folder/"RAM64.html").read_bytes() == PAGE
    else:
        raise ValueError(platform)
    print(platform, "passed")


if __name__ == "__main__":
    for target in sys.argv[1:] or ("windows", "linux", "macos", "ios", "android"):
        check(target)
