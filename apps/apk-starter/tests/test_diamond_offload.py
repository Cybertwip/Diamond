"""Exercise Android app management through the APK Starter entry point."""
import json
import zipfile

import pytest

from apk_starter import cli, dexopt, install_request, offload
from apk_starter.cli import install_files, main
from apk_starter.errors import UsageError
from apk_starter.gui_model import load_rows
from apk_starter.launch import remember_size
from apk_starter.paths import Paths
from apkgen import axml_manifest, make_apk
from test_cli import PKG, box  # noqa: F401, fixture
from test_install_splits import parts


def setup(box):
    env = dict(box.env, DIAMOND_APK_ENVIRONMENT="1", ANDROID_DATA=str(box.tmp / "art"))
    paths = Paths.from_env(env)
    originals = parts(box.tmp)
    assert main(["--install", *map(str, originals)], env=env) == 0
    paths.data(PKG).mkdir(parents=True, exist_ok=True)
    document = paths.data(PKG) / "saved"
    document.write_bytes(b"saved-app-data")
    return env, paths, originals, document


def test_offload_releases_code_and_restores_exact_split_set(box, capsys):
    env, paths, originals, document = setup(box)
    # An upgraded card can still have compiled code from the previous image.
    code = dexopt.cache_file(paths, str(paths.apk(PKG)), env)
    code.parent.mkdir(parents=True, exist_ok=True)
    code.write_bytes(b"old compiled app")
    assert main(["--offload", PKG], env=env) == 0
    assert not paths.apk(PKG).exists()
    assert not paths.splits_dir(PKG).exists()
    assert not dexopt.cache_file(paths, str(paths.apk(PKG)), env).exists()
    row, = load_rows(paths)
    assert row.package == PKG and row.offloaded and not row.prepared
    assert document.read_bytes() == b"saved-app-data"
    assert main([PKG], env=env) == 2
    assert "offloaded" in capsys.readouterr().err
    # The base APK alone cannot recover this install.
    assert main(["--install", str(originals[0])], env=env) == 1
    assert offload.KEY in json.loads(paths.meta(PKG).read_text())
    assert main(["--install", *map(str, originals)], env=env) == 0
    row, = load_rows(paths)
    assert row.package == PKG and not row.offloaded
    assert len(paths.installed_splits(PKG)) == 2
    assert main([PKG], env=env) == 0
    assert document.read_bytes() == b"saved-app-data"


@pytest.mark.parametrize("bits, jit, cores, concurrent", [(32, "false", 8, 2), (32, "false", 2, 1),
                                                         (64, "true", 4, 1), (64, "true", 1, 0)])
def test_diamond_install_and_launch_do_not_wait_for_a_compiler(box, monkeypatch, bits, jit, cores, concurrent):
    monkeypatch.setattr("apk_starter.cli.sys.maxsize", 2 ** (bits - 1) - 1)
    monkeypatch.setattr("os.sched_getaffinity", lambda _: set(range(cores)), raising=False)
    env, paths, _, _ = setup(box)
    remember_size(paths, PKG, (1200, 840))
    env.update(DIAMOND_APP_WIDTH="640", DIAMOND_APP_HEIGHT="448")
    assert main([PKG], env=env) == 0
    assert box.art() == []
    record = json.loads(box.record.read_text())
    args = record["argv"]
    assert args[args.index("-w") : args.index("-w") + 4] == ["-w", "640", "-h", "448"]
    assert record["cache_home"] == str(paths.cache_home / "atl-arm32" if bits == 32 else paths.cache_home)
    assert env["XDG_CACHE_HOME"] == str(paths.cache_home)
    assert record["skip_extraction"] == "1"
    assert f"-Djava.io.tmpdir={paths.data(PKG) / 'tmp'}" in args
    assert (paths.data(PKG) / "tmp").is_dir()
    if cores > 1:
        assert f"-XX:ParallelGCThreads={cores - 1}" in args
        assert f"-XX:ConcGCThreads={concurrent}" in args
    else:
        assert not any("GCThreads=" in arg for arg in args)
    assert "-Xnoimage-dex2oat" in args and f"-Xusejit:{jit}" in args
    assert "-Xint" not in args
    assert str(paths.apk(PKG)) in args
    assert all(str(p) in args for p in paths.installed_splits(PKG))
    assert main(["--size", "512x400", PKG], env=env) == 0
    args = json.loads(box.record.read_text())["argv"]
    assert args[args.index("-w") : args.index("-w") + 4] == ["-w", "512", "-h", "400"]


def test_failed_native_preparation_leaves_extraction_to_atl(box, monkeypatch):
    env, _, _, _ = setup(box)

    def fail(*args):
        raise OSError("cannot extract")

    monkeypatch.setattr(dexopt, "prepare_natives", fail)
    env["ATL_SKIP_NATIVES_EXTRACTION"] = "1"
    assert main([PKG], env=env) == 0
    assert json.loads(box.record.read_text())["skip_extraction"] is None


def test_uncached_installed_launch_reads_manifest_without_icon_and_resources(box, monkeypatch):
    env, paths, _, _ = setup(box)
    for entry in (paths.cache_home / "apk-starter/apkinfo").glob("*.json"):
        entry.unlink()
    original = cli.read_apk_info
    calls = []

    def track(path, lang):
        calls.append(path)
        return original(path, lang)

    monkeypatch.setattr(cli, "read_apk_info", track)
    assert main([PKG], env=env) == 0
    assert not calls
    metadata = offload.metadata(paths, PKG)
    metadata["version_code"] = -1
    paths.meta(PKG).write_text(json.dumps(metadata))
    assert cli._installed_info(paths, paths.apk(PKG), None).version_code != -1
    assert calls == [paths.apk(PKG)]


def test_modified_restore_is_conflict_for_store_and_never_binds_retained_data(box, monkeypatch):
    env, paths, originals, document = setup(box)
    assert main(["--offload", PKG], env=env) == 0
    meta = paths.meta(PKG).read_bytes()
    wrong_package = make_apk(box.tmp / "wrong.apk", manifest=axml_manifest(package="org.example.wrong"))
    with pytest.raises(UsageError, match="Choose the APK files"):
        install_files(paths, [wrong_package], None, env, expected_package=PKG)
    with zipfile.ZipFile(originals[1], "a") as out:
        out.writestr("changed-file", b"different bytes in the matching split")
    monkeypatch.setattr(install_request, "ask", lambda *_a: True)
    assert main(["--install-request", *map(str, originals)], env=env) == 5
    assert not paths.apk(PKG).exists() and paths.meta(PKG).read_bytes() == meta
    assert document.read_bytes() == b"saved-app-data"


def test_running_app_cannot_be_offloaded_or_deleted_and_system_apps_stay(box):
    env, paths, _originals, document = setup(box)
    with offload.lifetime(paths, PKG, editing=False, env=env):
        assert main(["--offload", PKG], env=env) == 2
        assert main(["--remove", PKG, "--purge"], env=env) == 2
        assert paths.apk(PKG).is_file() and document.is_file()
    assert main(["--offload", PKG], env=box.env) == 2
    assert main(["--offload", "com.aurora.store"], env=env) == 2
    assert main(["--remove", "com.aurora.store", "--purge"], env=env) == 2
    assert main(["--offload", PKG], env=env) == 0
    assert main(["--remove", PKG, "--purge"], env=env) == 0
    assert not paths.meta(PKG).exists() and not document.exists()


def test_partial_offload_cannot_launch_and_can_be_retried(box, monkeypatch):
    env, paths, _originals, document = setup(box)
    path_type = type(paths.apk(PKG))
    original = path_type.unlink
    def unlink(path, *args, **kwargs):
        if path == paths.apk(PKG):
            raise OSError("interrupted removing the app")
        return original(path, *args, **kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(path_type, "unlink", unlink)
        assert main(["--offload", PKG], env=env) == 1
    assert paths.apk(PKG).is_file()
    assert offload.KEY in json.loads(paths.meta(PKG).read_text())
    assert main([PKG], env=env) == 2
    assert main(["--offload", PKG], env=env) == 0
    assert not paths.apk(PKG).exists() and document.is_file()
