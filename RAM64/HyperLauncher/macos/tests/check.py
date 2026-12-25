#!/usr/bin/env python3
"""Exercise the actual packaged app and a separate C program, with no GUI."""
import plistlib
import re
import signal
import subprocess as sp
import tempfile
import time
from pathlib import Path

here = Path(__file__).resolve().parent
app = here.parents[3] / "build/package/hyperram/Hyper64.app"
launcher = app / "Contents/MacOS/Hyper64"


def run(*args, code=0, contains=""):
    p = sp.run([launcher, *map(str, args)], text=True, capture_output=True, timeout=40)
    out = p.stderr + p.stdout
    assert p.returncode == code and contains in out, (args, p.returncode, out)
    return {k: int(v) for k,v in re.findall(r"(\w+)=(\d+)", out)}


def build(client):
    sp.run(["xcrun","clang","-O2","-Wall","-Werror","-mmacosx-version-min=14.0",
            here / "Client.c","-o",client], check=True)


sp.run(["codesign","--verify","--strict","--deep", app], check=True)
for binary in [launcher,app/"Contents/Helpers/Exhaust",app/"Contents/Frameworks/HyperRAM.dylib"]:
    sp.run(["lipo",binary,"-verify_arch","x86_64","arm64"],check=True)
for size in [16,33,64]:
    stats = run("--test", size, contains="Every byte verified")
    assert stats["peak"] == stats["written"] == stats["verified"] == size*16*1048576
    assert stats["denied"] == 1 and stats["packed"] and stats["restored"] == size*16*4
    assert 0 < stats["cache"]+stats["stored"] <= size*1048576
    print(f"{size} MB → {size*16} MB filled, refused overflow and verified")

for size in (0,15,1048577):
    run("--test",size,code=1,contains="Choose")
run("--run",32,"/usr/bin/true",code=1,contains="protects system")
run("--test","abc",code=64)
with tempfile.TemporaryDirectory(prefix="Hyper RAM ") as d:
    blocks = Path(d)/"Hyper64 blocks"
    sp.run(["xcrun","clang","-O2","-Wall","-Werror",app/"Contents/Resources/Client.c","-o",blocks],check=True)
    sp.run(["codesign","--force","--sign","-",blocks],check=True)
    activity = run("--run",16,blocks,"two words",contains="Native client passed")
    assert activity["CPU64"] == activity["VRAM64"] == 1
    assert activity["packed"] >= 2 and activity["restored"] >= 1
    client = Path(d)/"Test Client"
    build(client)
    sp.run(["codesign","--force","--sign","-",client],check=True)
    stats = run("--run",32,client,contains="Client passed")
    assert stats["raw"] and stats["packed"] and stats["restored"] and stats["denied"]
    run("--run",32,client,"none",code=1,contains="No eligible")
    run("--run",32,client,"fail",code=15,contains="status 15")
    bundle = Path(d)/"Test Program.app"
    exe = bundle/"Contents/MacOS/Client"
    exe.parent.mkdir(parents=True)
    (bundle/"Contents/Info.plist").write_bytes(plistlib.dumps(dict(
        CFBundleExecutable="Client",CFBundleIdentifier="local.hyperram.client",CFBundlePackageType="APPL")))
    build(exe)
    sp.run(["codesign","--force","--sign","-",bundle],check=True)
    run("--run",32,bundle,"arguments with spaces",contains="arguments ok")
    sp.run(["codesign","--force","--options","runtime","--sign","-",client],check=True)
    run("--run",32,client,code=1,contains="hardened")
    # Require both existing runtime permissions, as in PowerEngine's
    # developer build. A sandboxed bundle stays excluded even with both.
    loader = "com.apple.security.cs.allow-dyld-environment-variables"
    library = "com.apple.security.cs.disable-library-validation"
    sandbox = "com.apple.security.app-sandbox"
    profile = Path(d)/"Test.entitlements"
    for rights, expected in [
        ({loader:True}, "hardened"),
        ({library:True}, "hardened"),
        ({loader:True,library:False}, "hardened"),
        ({loader:True,library:True,sandbox:True}, "sandboxed"),
        ({loader:True,library:True}, "Client passed"),
    ]:
        profile.write_bytes(plistlib.dumps(rights))
        sp.run(["codesign","--force","--options","runtime","--sign","-",
                "--entitlements",profile,bundle],check=True)
        accepted = expected=="Client passed"
        counters = run("--run",32,bundle,code=0 if accepted else 1,contains=expected)
        if accepted:
            assert counters["packed"] and counters["restored"] and counters["peak"] == 512*1048576
    stats = run("--run",32,bundle,"editor",contains="Editor startup passed")
    assert stats["packed"] and stats["restored"] and not stats["denied"]
    print("Hardened opt-in, host crash handlers and direct file reads passed")
    parallel = Path(d)/"Parallel Client"
    sp.run(["xcrun","clang","-O2","-Wall","-Werror","-mmacosx-version-min=14.0",
            here/"WorkingSet.c","-o",parallel],check=True)
    sp.run(["codesign","--force","--sign","-",parallel],check=True)
    counters = run("--run",512,parallel,contains="Parallel working set passed")
    assert counters["peak"] == 256*1048576
    assert not any(counters[k] for k in ("denied","packed","raw","restored","cache","stored"))
    print("Four workers reused 256 MB without pager traffic")
    script = Path(d)/"script"
    script.write_text("#!/bin/sh\necho should-never-run\n")
    script.chmod(0o755)
    run("--run",32,script,code=1,contains="Mach-O")
    print("CLI, .app, capacity API, mixed allocations, threads and launch restrictions passed")

with sp.Popen([launcher,"--test","512"],stderr=sp.PIPE,text=True) as p:
    time.sleep(0.45)
    p.send_signal(signal.SIGINT)
    out = p.communicate(timeout=5)[1]
    assert p.returncode == 130 and "Stopped" in out, out
print("Cancellation passed")
