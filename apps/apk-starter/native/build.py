#!/usr/bin/env python3
"""Build APK Starter's components one after the other into a staging tree, as flatpak-builder does with the
modules of io.github.Jimbambuli.ApkStarter.yml, and copy that tree into the prefix (native/meson.build).

  build.py build --source NATIVE_DIR --build BUILD_DIR --stage STAGE --prefix PREFIX --jdk JDK --stamp FILE [--digitalis]
  build.py install --stage STAGE --prefix PREFIX        (meson install; honours DESTDIR)
  build.py fetch-jars --source NATIVE_DIR --dest DIR    (packaging/collect-sources.sh)

Each component is installed into STAGE/PREFIX; the next one finds it there (CPATH, LIBRARY_PATH, pkg-config files
rewritten to the staging tree). The build stamps include source revisions, build options and local patch inputs.
"""
import argparse
import configparser
import hashlib
import inspect
import json
import re
import os
import platform
import struct
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

# The configure options of wolfSSL in the Flatpak manifest (module «wolfssl»).
WOLFSSL_OPTS = ["--enable-shared", "--disable-opensslall", "--disable-opensslextra", "--enable-aescbc-length-checks",
                "--enable-curve25519", "--enable-ed25519", "--enable-ed25519-stream", "--enable-oldtls",
                "--enable-base64encode", "--enable-tlsx", "--enable-scrypt", "--disable-examples", "--enable-crl",
                "--enable-jni", "--enable-sessioncerts"]


def log(msg: str) -> None:
    print(f"build.py: {msg}", flush=True)


def run(cmd: list, env: dict, cwd: Path | None = None) -> None:
    log(" ".join(map(str, cmd)))
    subprocess.run([str(c) for c in cmd], env=env, cwd=cwd, check=True)


def prepare_wolfssl(tree: Path, env: dict) -> None:
    # autoreconf writes configure before automake installs its helpers. A
    # stopped ARM build can therefore leave a runnable but incomplete tree.
    required = ("configure", "Makefile.in", "config.in", "build-aux/ltmain.sh",
                "build-aux/missing", "build-aux/install-sh", "build-aux/config.guess",
                "build-aux/config.sub", "build-aux/compile", "build-aux/depcomp")

    def complete():
        return os.access(tree / "configure", os.X_OK) and all(
            (tree / name).is_file() and (tree / name).stat().st_size for name in required)

    if not complete():
        run(["./autogen.sh"], env, cwd=tree)
        if not complete():
            raise RuntimeError(f"wolfSSL autoreconf incomplete in {tree}")


def wrap(source: Path, name: str) -> tuple[Path, str]:
    """The checkout of subprojects/NAME.wrap and its pinned commit; refuses a checkout at another commit."""
    cp = configparser.ConfigParser(interpolation=None)
    cp.read(source / "subprojects" / f"{name}.wrap", encoding="utf-8")
    d = source / "subprojects" / cp["wrap-git"]["directory"]
    rev = cp["wrap-git"]["revision"]
    pinned = d / ".pinned-revision"                  # the offline source bundle (packaging/) carries no .git
    if pinned.is_file():
        head = pinned.read_text(encoding="utf-8").strip()
    else:
        head = subprocess.run(["git", "-C", d, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    if head != rev:
        sys.exit(f"build.py: {d} is at {head or 'nothing'}, {name}.wrap wants {rev}: "
                 f"run `meson subprojects update --reset` in {source}")
    return d, rev


def read_jars(source: Path) -> list[tuple[str, str, str]]:
    """tool-jars.txt: NAME URL SHA256 per line (the jars the manifest's module jni-upcall-deps ships)."""
    out = []
    for line in (source / "tool-jars.txt").read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            name, url, sha = line.split()
            out.append((name, url, sha))
    return out


def digitalis_source(repo: Path) -> tuple[str, str]:
    """URL and sha256 of the Digitalis bundle: the archive of the manifest's module «digitalis»."""
    text = (repo / "io.github.Jimbambuli.ApkStarter.yml").read_text(encoding="utf-8")
    m = re.search(r"- name: digitalis\n.*?\burl: (\S+)\n\s*sha256: ([0-9a-f]{64})", text, re.S)
    if not m:
        sys.exit("build.py: no archive of the module digitalis in the manifest")
    return m[1], m[2]


def fetch_jar(url: str, sha: str, dest: Path, local: Path | None = None, *, local_only: bool = False) -> None:
    """DEST from the bundle's jars directory (LOCAL, offline) or else from URL; always checked against SHA."""
    if dest.is_file() and hashlib.sha256(dest.read_bytes()).hexdigest() == sha:
        return
    if local is not None and local.is_file() and hashlib.sha256(local.read_bytes()).hexdigest() == sha:
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(local, dest)
        return
    if local_only:
        sys.exit(f"Missing or corrupt vendored build JAR: {local}")
    log(f"download {url}")
    with urllib.request.urlopen(url, timeout=120) as r:
        data = r.read()
    if hashlib.sha256(data).hexdigest() != sha:
        sys.exit(f"build.py: {url}: sha256 mismatch")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)


def apply_patch(tree: Path, patch: Path, level: str, env: dict) -> None:
    """Apply once: skipped when the patch is in already (it reverses cleanly)."""
    rev = subprocess.run(["patch", level, "-R", "--dry-run", "-s", "-f", "-i", patch], cwd=tree,
                         capture_output=True)
    if rev.returncode != 0:
        run(["patch", level, "-N", "-i", patch], env, cwd=tree)


def rewrite_pc(stage_prefix: Path, prefix: str, pcdir: Path) -> None:
    """The pkg-config files of the staging tree, pointing into it (ATL takes art's libdir from art-standalone.pc)."""
    pcdir.mkdir(parents=True, exist_ok=True)
    for pc in (stage_prefix / "lib/pkgconfig").glob("*.pc"):
        lines = [f"prefix={stage_prefix}" if line.strip() == f"prefix={prefix}" else line
                 for line in pc.read_text(encoding="utf-8").splitlines()]
        (pcdir / pc.name).write_text("\n".join(lines) + "\n", encoding="utf-8")


def javac_rspfile(bdir: Path) -> None:
    """ninja runs a rule's command as one `sh -c` argument, which Linux limits to 128 KiB (MAX_ARG_STRLEN). ATL's
    javac call names every source of api-impl and has passed that (148 KB at fix-r22, also inside the source tree).
    javac reads arguments from an @file: meson's rule for javac gets the rspfile its rules for other compilers have."""
    f = bdir / "build.ninja"
    text = f.read_text(encoding="utf-8")
    old = "rule java_COMPILER\n command = javac $ARGS $in\n"
    if old in text:
        f.write_text(text.replace(old, "rule java_COMPILER\n command = javac $ARGS @$FOR_JAR.rsp\n"
                                       " rspfile = $FOR_JAR.rsp\n rspfile_content = $in\n"), encoding="utf-8")


def meson_component(src: Path, bdir: Path, prefix: str, stage: Path, env: dict, jobs: str, opts: list[str] = ()) -> None:
    if not (bdir / "build.ninja").is_file():
        run(["meson", "setup", bdir, src, f"--prefix={prefix}", "--libdir=lib", "--buildtype=release", *opts], env)
    javac_rspfile(bdir)
    run(["meson", "compile", "-C", bdir, "-j", jobs], env)
    run(["meson", "install", "-C", bdir, "--destdir", stage, "--no-rebuild"], env)


def phase_key(host_key, upstream_key, stamps, recipe):
    return hashlib.sha256(json.dumps([1, host_key, upstream_key, stamps, recipe],
                                     sort_keys=True).encode()).hexdigest()


def restore_phase(snapshot, stage, stamps, expected, env):
    if snapshot is None or (stage.exists() and any(stage.iterdir())):
        return False
    try:
        receipt = json.loads((snapshot / "receipt.json").read_text())
    except (OSError, ValueError):
        return False
    if receipt != expected or not (snapshot / "payload").is_dir():
        return False
    stage.mkdir(exist_ok=True)
    # Work on a copy; stripping or installing the rest of the runtime must
    # never mutate a checkpoint used by another source revision.
    run(["cp", "-a", "--reflink=auto", str(snapshot / "payload") + "/.", stage], env)
    for component, stamp in expected.items():
        (stamps / component).write_text(stamp, encoding="utf-8")
    log(f"Reusing Android {snapshot.name.split('-', 1)[0]} checkpoint: {snapshot.name}")
    return True


def save_phase(snapshot, stage, expected, env):
    if snapshot is None or snapshot.exists():
        return
    snapshot.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".checkpoint-", dir=snapshot.parent) as tmp:
        bundle = Path(tmp) / "snapshot"
        bundle.mkdir()
        run(["cp", "-a", "--reflink=auto", stage, bundle / "payload"], env)
        (bundle / "receipt.json").write_text(json.dumps(expected, sort_keys=True) + "\n", encoding="utf-8")
        bundle.rename(snapshot)
    log(f"Saved Android {snapshot.name.split('-', 1)[0]} checkpoint: {snapshot.name}")


def build(a: argparse.Namespace) -> None:
    source, bld, stage, prefix, jdk = Path(a.source), Path(a.build), Path(a.stage), a.prefix, a.jdk
    repo = source.parent                             # the starter's own repository
    sp = stage / prefix.lstrip("/")                  # STAGE/PREFIX
    jobs = str(len(os.sched_getaffinity(0)))
    if a.diamond_arm32:
        if struct.calcsize("P") != 4 or platform.machine() not in ("arm", "armv7l", "armv8l"):
            sys.exit("Diamond APK runtime requires native/emulated ARMhf Linux userspace")
        if a.digitalis:
            sys.exit("Digitalis is not an ARM32 native bridge")
        requested = os.environ.get("DIAMOND_JOBS", jobs)
        if not requested.isdecimal() or not 1 <= int(requested) <= 128:
            sys.exit("DIAMOND_JOBS must be between 1 and 128")
        jobs = str(min(int(jobs), int(requested)))
    stamps, pcdir = bld / "stamps", bld / "pkgconfig"
    stamps.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env.update(
        JAVA_HOME=jdk,
        PATH=os.pathsep.join([f"{jdk}/bin", str(sp / "bin"), env.get("PATH", "")]),
        CPATH=str(sp / "include"),
        LIBRARY_PATH=str(sp / "lib"),
        LD_LIBRARY_PATH=str(sp / "lib"),
        PKG_CONFIG_PATH=os.pathsep.join(filter(None, [str(pcdir), env.get("PKG_CONFIG_PATH")])),
    )

    def stamp_key(rev):
        return f"{rev} {prefix} {jdk} diamond_arm32={a.diamond_arm32}\n"

    def step(name: str, rev: str, work) -> None:
        key = stamp_key(rev)
        stamp = stamps / name
        if stamp.is_file() and stamp.read_text(encoding="utf-8") == key:
            log(f"{name}: up to date")
            return
        log(f"{name}: building {rev}")
        work()
        rewrite_pc(sp, prefix, pcdir)
        stamp.write_text(key, encoding="utf-8")

    wolfssl, wolfssl_rev = wrap(source, "wolfssl")
    bionic, bionic_rev = wrap(source, "bionic_translation")
    opensles, opensles_rev = wrap(source, "libopensles-standalone")
    art, art_rev = wrap(source, "art_standalone")
    arm_art_patches = [repo / "build-aux" / name for name in (
        "art-armhf-vfp-probe.patch", "art-armhf-signal-context.patch",
        "art-armhf-compiler-warnings.patch",
    )]
    if a.diamond_arm32:
        for patch in arm_art_patches:
            art_rev += f" {patch.stem}={hashlib.sha256(patch.read_bytes()).hexdigest()}"
    atl, atl_rev = wrap(source, "android_translation_layer")
    doctor, doctor_rev = wrap(source, "atl-doctor")
    wolfssl_opts = list(WOLFSSL_OPTS)
    if a.diamond_arm32:
        wolfssl_opts += ["--disable-crypttests", "--disable-benchmark"]
        wolfssl_rev += " configure=" + hashlib.sha256("\n".join(wolfssl_opts).encode()).hexdigest()
        # Test targets in the pinned Meson projects are otherwise part of the
        # default build. ATL even installs its instrumentation test runner.
        def firmware_only(tree, name, rev):
            patch = repo / f"build-aux/{name}-firmware-no-tests.patch"
            apply_patch(tree, patch, "-p1", env)
            return rev + " no-tests=" + hashlib.sha256(patch.read_bytes()).hexdigest()

        bionic_rev = firmware_only(bionic, "bionic-translation", bionic_rev)
        atl_rev = firmware_only(atl, "android-translation-layer", atl_rev)

    def do_wolfssl() -> None:
        apply_patch(wolfssl, repo / "build-aux/wolfssl-ticket-decline.patch", "-p1", env)
        prepare_wolfssl(wolfssl, env)
        b = bld / "wolfssl"
        b.mkdir(exist_ok=True)
        run([wolfssl / "configure", f"--prefix={prefix}", f"--libdir={prefix}/lib", *wolfssl_opts], env, cwd=b)
        run(["make", f"-j{jobs}"], env, cwd=b)
        run(["make", f"DESTDIR={stage}", "install"], env, cwd=b)

    def do_art() -> None:
        if a.diamond_arm32:
            for patch in arm_art_patches:
                apply_patch(art, patch, "-p1", env)
        arch = ["ARCH=arm"] if a.diamond_arm32 else []
        run(["make", *arch, f"-j{jobs}", f"____PREFIX={prefix}", "____LIBDIR=lib"], env, cwd=art)
        # the .pc file was made with the real prefix above; install copies it as it is
        run(["make", *arch, f"____PREFIX={sp}", "____LIBDIR=lib", "install"], env, cwd=art)
        apply_patch(art, doctor / "tools/openjdkjvmti-gcc14.diff", "-p0", env)
        run(["bash", doctor / "tools/build-jvmti-plugin.sh", art, sp],
            dict(env, J=jobs, **({"ARCH": "arm"} if a.diamond_arm32 else {})))
        shutil.copy2(art / "jvmti-out/libopenjdkjvmti.so", sp / "lib/art/libopenjdkjvmti.so")
        # the script links with -rpath <staging>/lib/art; the plugin sits in that directory: $ORIGIN says the same
        run(["patchelf", "--set-rpath", "$ORIGIN", sp / "lib/art/libopenjdkjvmti.so"], env)

    def do_digitalis() -> None:
        # as the manifest's module «digitalis»: the bundle's system tree in <prefix>/lib/digitalis
        url, sha = digitalis_source(repo)
        archive = bld / "digitalis" / url.rsplit("/", 1)[1]
        fetch_jar(url, sha, archive, source / "jars" / archive.name)
        root = sp / "lib/digitalis"
        shutil.rmtree(root, ignore_errors=True)
        tmp = bld / "digitalis" / "tree"
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir()
        run(["tar", "-xf", archive, "-C", tmp, "--strip-components=1"], env)
        root.mkdir(parents=True)
        shutil.move(tmp / "system", root / "system")
        # the guest linker's namespaces name the real place of the tree (Berberis points it at this file)
        cfg = root / "system/etc/ld.config.arm64.txt"
        cfg.write_text(cfg.read_text(encoding="utf-8").replace("/system", f"{prefix}/lib/digitalis/system"),
                       encoding="utf-8")
        for d in ("etc/init", "etc/binfmt_misc"):
            shutil.rmtree(root / "system" / d, ignore_errors=True)
        for f in (root / "system/bin").glob("berberis_program_runner*"):
            f.unlink()
        lic = sp / "share/licenses/digitalis"
        shutil.rmtree(lic, ignore_errors=True)
        lic.mkdir(parents=True)
        for f in ("LICENSE", "NOTICE", "BUILD-INFO", "README.md"):
            shutil.copy2(tmp / f, lic / f)
        shutil.copytree(tmp / "NOTICES", lic / "NOTICES")

    def do_atl() -> None:
        jars = {}
        for name, url, sha in read_jars(source):
            jars[name] = bld / "jars" / name
            fetch_jar(url, sha, jars[name], source / "jars" / name, local_only=a.diamond_arm32)
        # inside its source tree, as flatpak-builder does: ninja runs a javac command line with every source file,
        # and with paths relative to a build directory elsewhere it passes the kernel's 128 KiB limit (E2BIG)
        bdir = atl / f"_build-{hashlib.sha256(str(bld).encode()).hexdigest()[:8]}"
        bridge = ([f"-Dnative_bridge={prefix}/lib/digitalis/system/lib64/libberberis_arm64.so",
                   "-Dnative_bridge_abi=arm64-v8a"] if a.digitalis else [])
        meson_component(atl, bdir, prefix, stage, env, jobs, [*wrap_mode,
            "-Ddownload_tool_deps=false", f"-Dasm_jar_path={jars['asm.jar']}",
            f"-Dasm_tree_jar_path={jars['asm-tree.jar']}", f"-Dgetopt_jar_path={jars['java-getopt.jar']}", *bridge])

    def do_doctor() -> None:
        b = bld / "atl-doctor"
        if not (b / "build.ninja").is_file():
            run(["meson", "setup", b, doctor / "agent", f"--prefix={prefix}", f"-Djdk={jdk}", *wrap_mode], env)
        run(["ninja", "-C", b, "-j", jobs, "libatl_doctor_agent.so", "atl-doctor-tracecount"], env)
        (sp / "lib/atl-doctor").mkdir(parents=True, exist_ok=True)
        for f in ("libatl_doctor_agent.so", "atl-doctor-tracecount"):
            shutil.copy2(b / f, sp / "lib/atl-doctor" / f)
        share = sp / "share/apk-starter"
        shutil.rmtree(share / "atl_doctor", ignore_errors=True)
        shutil.copytree(doctor / "atl_doctor", share / "atl_doctor", ignore=shutil.ignore_patterns("__pycache__"))
        lic = sp / "share/licenses/io.github.Jimbambuli.ApkStarter"
        lic.mkdir(parents=True, exist_ok=True)
        shutil.copy2(doctor / "LICENSE", lic / "atl-doctor-LICENSE")
        code = ("import pathlib, sys; from atl_doctor.sources.stubs import build_stub_list, save_stub_tsv; "
                "jars = sorted(pathlib.Path(sys.argv[2]).glob('*.jar')); "
                "save_stub_tsv(build_stub_list(pathlib.Path(sys.argv[1]), jars), pathlib.Path(sys.argv[3]))")
        run([sys.executable, "-c", code, atl, sp / "lib/java/dex/android_translation_layer", share / "stubs.tsv"],
            dict(env, PYTHONPATH=str(share)))

    wrap_mode = ["--wrap-mode=nodownload"] if a.diamond_arm32 else []
    base_stamps = {name: stamp_key(rev) for name, rev in (
        ("wolfssl", wolfssl_rev), ("bionic_translation", bionic_rev), ("libopensles-standalone", opensles_rev),
    )}
    art_stamps = dict(base_stamps, art_standalone=stamp_key(art_rev))
    base_snapshot = art_snapshot = None
    cache = env.get("DIAMOND_APK_STAGE_CACHE")
    base_input, art_input = env.get("DIAMOND_APK_BASE_KEY", ""), env.get("DIAMOND_APK_ART_KEY", "")
    if a.diamond_arm32 and cache and all(re.fullmatch(r"[a-f0-9]{64}", key) for key in (base_input, art_input)):
        shared_recipe = [inspect.getsource(fn) for fn in (
            run, apply_patch, step, stamp_key, rewrite_pc, meson_component, javac_rspfile,
        )]
        wolf_patch = repo / "build-aux/wolfssl-ticket-decline.patch"
        base_key = phase_key(base_input, "", base_stamps,
                             [shared_recipe, inspect.getsource(do_wolfssl), inspect.getsource(prepare_wolfssl), wrap_mode,
                              hashlib.sha256(wolf_patch.read_bytes()).hexdigest()])
        art_key = phase_key(art_input, base_key, art_stamps, inspect.getsource(do_art))
        base_snapshot = Path(cache) / f"base-{base_key}"
        art_snapshot = Path(cache) / f"art-{art_key}"
    art_started, tail_started = bld / ".diamond-art-started", bld / ".diamond-tail-started"
    if restore_phase(art_snapshot, stage, stamps, art_stamps, env):
        art_started.touch()
        rewrite_pc(sp, prefix, pcdir)
    elif restore_phase(base_snapshot, stage, stamps, base_stamps, env):
        rewrite_pc(sp, prefix, pcdir)
    step("wolfssl", wolfssl_rev, do_wolfssl)
    step("bionic_translation", bionic_rev, lambda: meson_component(bionic, bld / "bionic", prefix, stage, env, jobs, wrap_mode))
    step("libopensles-standalone", opensles_rev,
         lambda: meson_component(opensles, bld / "opensles", prefix, stage, env, jobs, wrap_mode))
    if not art_started.exists():
        save_phase(base_snapshot, stage, base_stamps, env)
    art_started.touch()
    step("art_standalone", art_rev, do_art)
    if not tail_started.exists():
        save_phase(art_snapshot, stage, art_stamps, env)
    tail_started.touch()
    if a.digitalis:
        step("digitalis", digitalis_source(repo)[1], do_digitalis)
    step("android_translation_layer", f"{atl_rev} digitalis={a.digitalis}", do_atl)
    step("atl-doctor", f"{doctor_rev} {atl_rev}", do_doctor)
    if a.strip:
        strip_tree(sp, env)
    install_starter(repo, sp, prefix, jdk, env)
    if a.diamond_arm32:
        validate_arm32(sp)
        # The stock firmware must carry a real signed Aurora APK. The seed is
        # independent of the network on the device, and isn't installed on the build host.
        share = sp / "share/apk-starter"
        run([sys.executable, "-m", "apk_starter.diamond", "--fetch-seed", share / "aurora.apk"],
            dict(env, PYTHONPATH=str(share)))
    Path(a.stamp).write_text("ok\n", encoding="utf-8")


def validate_arm32(sp: Path) -> None:
    required = ("bin/android-translation-layer", "bin/dalvikvm", "bin/dex2oat",
                "lib/art/libart.so", "lib/art/libart-compiler.so",
                "lib/java/dex/android_translation_layer/api-impl.jar",
                "lib/java/dex/android_translation_layer/ghax.jar")
    for name in required:
        if not (sp / name).is_file():
            sys.exit(f"missing Diamond ARM32 runtime component: {name}")
    for path in sp.rglob("*"):
        if not path.is_file() or path.is_symlink():
            continue
        with path.open("rb") as f:
            header = f.read(52)
        if header[:4] != b"\x7fELF":
            continue
        if (len(header) < 52 or header[4:6] != b"\x01\x01"
                or int.from_bytes(header[18:20], "little") != 40):
            sys.exit(f"not a little-endian ARM32 ELF: {path}")
        # Linux armhf executables/DSOs have the hard-float ABI flag.
        if int.from_bytes(header[16:18], "little") in (2, 3):
            if not int.from_bytes(header[36:40], "little") & 0x400:
                sys.exit(f"not an ARM hard-float executable/library: {path}")


def strip_tree(sp: Path, env: dict) -> None:
    """Without debug information (meson option strip, the default): every ELF library and program of the staging
    tree; ART's compiled boot image (.oat/.odex/.art) and the Digitalis bundle (Android's binaries, partly arm64)
    stay as they are. Done again each build, it is quick."""
    for f in sorted(sp.rglob("*")):
        if (f.is_symlink() or not f.is_file() or f.suffix in (".oat", ".odex", ".vdex", ".art")
                or (sp / "lib/digitalis") in f.parents):
            continue
        with open(f, "rb") as fh:
            if fh.read(4) != b"\x7fELF":
                continue
        subprocess.run(["strip", "--strip-unneeded", f], env=env, check=True)


def desktop_exec_arg(s: str) -> str:
    """An Exec argument quoted as the Desktop Entry spec says (as portal.py does for the apps' entries)."""
    return '"' + re.sub(r'([\\"`$])', r'\\\1', s).replace("\\", "\\\\").replace("%", "%%") + '"'


def install_starter(repo: Path, sp: Path, prefix: str, jdk: str, env: dict) -> None:
    """The manifest's module «apk-starter», every time (it takes a second); menu entry with absolute paths."""
    share = sp / "share/apk-starter"
    (sp / "bin").mkdir(parents=True, exist_ok=True)
    shutil.copy2(repo / "apk-starter", sp / "bin/apk-starter")
    shutil.rmtree(share / "apk_starter", ignore_errors=True)
    shutil.copytree(repo / "src/apk_starter", share / "apk_starter", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy2(repo / "data/build-info", share / "build-info")
    shutil.copyfile(Path(jdk) / "lib/security/cacerts", share / "cacerts")
    for lang in (repo / "po/LINGUAS").read_text(encoding="utf-8").split():
        d = sp / "share/locale" / lang / "LC_MESSAGES"
        d.mkdir(parents=True, exist_ok=True)
        run(["msgfmt", "--check", "-o", d / "apk-starter.mo", repo / "po" / f"{lang}.po"], env)
    app = "io.github.Jimbambuli.ApkStarter"
    icon = sp / "share/icons/hicolor/scalable/apps" / f"{app}.svg"
    icon.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(repo / "data/icons" / f"{app}.svg", icon)
    for kind, src, dest in (("--desktop", "desktop.in", f"applications/{app}.desktop"),
                            ("--xml", "metainfo.xml.in", f"metainfo/{app}.metainfo.xml")):
        out = sp / "share" / dest
        out.parent.mkdir(parents=True, exist_ok=True)
        run(["msgfmt", kind, f"--template={repo / 'data' / f'{app}.{src}'}", "-d", repo / "po", "-o", out], env)
    # not in a Flatpak: the desktop has neither the command in PATH nor the icon in its theme
    entry = sp / f"share/applications/{app}.desktop"
    real_icon = f"{prefix}/share/icons/hicolor/scalable/apps/{app}.svg"
    lines = [f"Exec={desktop_exec_arg(prefix + '/bin/apk-starter')} %f" if line.startswith("Exec=") else
             f"Icon={real_icon}" if line.startswith("Icon=") else line
             for line in entry.read_text(encoding="utf-8").splitlines()]
    entry.write_text("\n".join(lines) + "\n", encoding="utf-8")


def install(a: argparse.Namespace) -> None:
    sp = Path(a.stage) / a.prefix.lstrip("/")
    dest = Path(os.environ.get("MESON_INSTALL_DESTDIR_PREFIX", a.prefix))
    log(f"install {sp} -> {dest}")
    # over an earlier install: each file and link is replaced (copytree cannot overwrite a symlink)
    for root, _dirs, files in os.walk(sp):
        out = dest / Path(root).relative_to(sp)
        out.mkdir(parents=True, exist_ok=True)
        for f in files:
            src, dst = Path(root) / f, out / f
            if dst.is_symlink() or src.is_symlink():
                dst.unlink(missing_ok=True)
            if src.is_symlink():
                os.symlink(os.readlink(src), dst)
            else:
                shutil.copy2(src, dst)


def fetch_jars(a: argparse.Namespace) -> None:
    """For the offline source bundle: every jar of tool-jars.txt into DEST (sha256 checked)."""
    source = Path(a.source)
    for name, url, sha in read_jars(source):
        fetch_jar(url, sha, Path(a.dest) / name)


def main() -> None:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    for opt in ("--source", "--build", "--stage", "--prefix", "--jdk", "--stamp"):
        b.add_argument(opt, required=True)
    b.add_argument("--diamond-arm32", action="store_true", help="require ARMhf runtime and bundle the verified Aurora seed")
    b.add_argument("--strip", action="store_true", help="install without debug information")
    b.add_argument("--digitalis", action="store_true", help="x86_64: Digitalis as ATL's native bridge")
    i = sub.add_parser("install")
    i.add_argument("--stage", required=True)
    i.add_argument("--prefix", required=True)
    f = sub.add_parser("fetch-jars")
    f.add_argument("--source", required=True)
    f.add_argument("--dest", required=True)
    a = p.parse_args()
    {"build": build, "install": install, "fetch-jars": fetch_jars}[a.cmd](a)


if __name__ == "__main__":
    main()
