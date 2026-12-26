"""Exercise Android app management through the APK Starter entry point."""
import json
import zipfile

import pytest

from apk_starter import dexopt, install_request, offload
from apk_starter.cli import install_files, main
from apk_starter.errors import UsageError
from apk_starter.gui_model import load_rows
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


@pytest.mark.parametrize("bits, jit", [(32, "false"), (64, "true")])
def test_diamond_install_and_launch_do_not_wait_for_a_compiler(box, monkeypatch, bits, jit):
    monkeypatch.setattr("apk_starter.cli.sys.maxsize", 2 ** (bits - 1) - 1)
    env, paths, _, _ = setup(box)
    assert main([PKG], env=env) == 0
    assert box.art() == []
    args = json.loads(box.record.read_text())["argv"]
    assert "-Xnoimage-dex2oat" in args and f"-Xusejit:{jit}" in args
    assert str(paths.apk(PKG)) in args
    assert all(str(p) in args for p in paths.installed_splits(PKG))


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
