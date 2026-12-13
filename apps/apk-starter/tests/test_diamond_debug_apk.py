"""Exercise Diamond USB debug actions using APK Starter's real RSA/v2 verification."""
import json
import os
import shutil
import struct
import subprocess
import sys
import zipfile

import pytest

from apk_starter import apksig, debug_install
from apk_starter.cli import main
from apk_starter.paths import Paths
from apk_starter.run import run_atl
from apkgen import axml_manifest, make_apk
from test_cli import PKG, box  # noqa: F401


def _lp(value):
    return struct.pack("<I", len(value)) + value


@pytest.fixture(scope="module")
def identities(tmp_path_factory):
    if not shutil.which("openssl"):
        pytest.skip("OpenSSL is required to generate real APK signature fixtures")
    root = tmp_path_factory.mktemp("diamond-debug-signers")
    result = []
    for label in ("one", "two"):
        key, cert = root / f"{label}.key", root / f"{label}.crt"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                        "-subj", f"/CN={label}", "-keyout", key, "-out", cert],
                       check=True, capture_output=True)
        der = subprocess.check_output(["openssl", "x509", "-in", cert, "-outform", "DER"])
        pub = subprocess.check_output(["openssl", "pkey", "-in", key, "-pubout", "-outform", "DER"])
        result.append((key, der, pub))
    return result


def _signed_apk(path, identity, package=PKG, content=b"hello from Diamond", *,
                split=None, version=7, algorithm=0x0103):
    key, cert, pub = identity
    make_apk(path, manifest=axml_manifest(package=package, split=split, version_code=version),
             files={"assets/fixture.txt": content})
    data = path.read_bytes()
    eocd = data.rindex(b"PK\x05\x06")
    central = struct.unpack_from("<I", data, eocd + 16)[0]
    ranges = [(0, central), (central, eocd), (eocd, len(data))]
    digest = apksig._content_digest(data, ranges, (eocd, central), "sha256")
    algo = struct.pack("<I", algorithm)
    signed_data = _lp(_lp(algo + _lp(digest))) + _lp(_lp(cert)) + _lp(b"")
    signature = subprocess.run(["openssl", "dgst", "-sha256", "-sign", key], input=signed_data,
                               check=True, capture_output=True).stdout
    signer = _lp(signed_data) + _lp(_lp(algo + _lp(signature))) + _lp(pub)
    signers = _lp(_lp(signer))
    pair = struct.pack("<QI", 4 + len(signers), apksig.V2_ID) + signers
    size = struct.pack("<Q", len(pair) + 24)
    block = size + pair + size + apksig.MAGIC
    new_eocd = data[eocd:eocd + 16] + struct.pack("<I", central + len(block)) + data[eocd + 20:]
    path.write_bytes(data[:central] + block + data[central:eocd] + new_eocd)
    return path


@pytest.fixture
def debug_profile(box, monkeypatch):  # noqa: F811
    payload = box.tmp / "mounted.apk"
    monkeypatch.setattr(debug_install, "APK", payload)
    box.env["DIAMOND_APK_ENVIRONMENT"] = "1"
    return payload, Paths.from_env(box.env)


def test_apkm_verified_armv7_install_and_update(box, debug_profile, identities, monkeypatch):  # noqa: F811
    payload, paths = debug_profile
    monkeypatch.setattr(debug_install.splits.platform, "machine", lambda: "armv7l")
    base = _signed_apk(box.tmp / "base.apk", identities[0])
    other = _signed_apk(box.tmp / "arm64.apk", identities[0], split="config.arm64_v8a")
    for content in (b"first", b"changed"):
        arm = _signed_apk(box.tmp / "arm.apk", identities[0], split="config.armeabi_v7a", content=content)
        with zipfile.ZipFile(payload, "w", zipfile.ZIP_DEFLATED) as bundle:
            bundle.writestr("info.json", '{"pname":"incorrect"}')
            bundle.write(base, "base.apk")
            bundle.write(other, "split_config.arm64_v8a.apk")
            bundle.write(arm, "split_config.armeabi_v7a.apk")
        assert main(["--diamond-debug-install"], env=box.env) == 0
        assert paths.apk(PKG).read_bytes() == base.read_bytes()
        assert paths.installed_splits(PKG) == [paths.splits_dir(PKG) / "config.armeabi_v7a.apk"]
        assert paths.installed_splits(PKG)[0].read_bytes() == arm.read_bytes()
        assert not box.record.exists()


@pytest.mark.parametrize("invalid", ["wrong-signer", "wrong-version", "wrong-package", "corrupt", "missing-base"])
def test_bad_apkm_never_replaces_base(box, debug_profile, identities, invalid):  # noqa: F811
    payload, paths = debug_profile
    _signed_apk(payload, identities[0])
    assert main(["--diamond-debug-install"], env=box.env) == 0
    old = paths.apk(PKG).read_bytes()
    base = _signed_apk(box.tmp / "base.apk", identities[0], content=b"new")
    part = _signed_apk(box.tmp / "lang.apk", identities[int(invalid == "wrong-signer")],
                       split="config.en", version=8 if invalid == "wrong-version" else 7,
                       package="org.other.app" if invalid == "wrong-package" else PKG)
    with zipfile.ZipFile(payload, "w") as bundle:
        if invalid != "missing-base":
            bundle.write(base, "base.apk")
        bundle.writestr("split_config.en.apk", b"bad" * 100 if invalid == "corrupt" else part.read_bytes())
    assert main(["--diamond-debug-install"], env=box.env) != 0
    assert paths.apk(PKG).read_bytes() == old
    assert not paths.installed_splits(PKG)


def test_dsa_v2_signature_and_content(tmp_path):
    if not shutil.which("openssl"):
        pytest.skip("OpenSSL is required to generate a DSA fixture")
    key, params = tmp_path / "key", tmp_path / "params"
    subprocess.run(["openssl", "genpkey", "-genparam", "-algorithm", "DSA", "-pkeyopt",
                    "dsa_paramgen_bits:2048", "-out", params], check=True, capture_output=True)
    subprocess.run(["openssl", "genpkey", "-paramfile", params, "-out", key], check=True, capture_output=True)
    cert = subprocess.check_output(["openssl", "req", "-new", "-x509", "-key", key, "-subj", "/CN=DSA",
                                   "-outform", "DER"])
    pub = subprocess.check_output(["openssl", "pkey", "-in", key, "-pubout", "-outform", "DER"])
    signed = _signed_apk(tmp_path / "app.apk", (key, cert, pub), algorithm=0x0301)
    assert apksig.verify(signed).cert_sha256 in apksig.signers(signed)
    data = bytearray(signed.read_bytes())
    data[35] ^= 1
    signed.write_bytes(data)
    with pytest.raises(apksig.ApkError):
        apksig.verify(signed)


def test_signed_headless_install_and_real_launch_dispatch(box, debug_profile, identities, capsys):  # noqa: F811
    payload, paths = debug_profile
    _signed_apk(payload, identities[0])
    assert main(["--diamond-debug-install"], env=box.env) == 0
    assert paths.apk(PKG).read_bytes() == payload.read_bytes()
    assert not box.record.exists()
    assert f"Installed {PKG}" in capsys.readouterr().out
    old_time = paths.apk(PKG).stat().st_mtime_ns
    box.env["FAKE_ATL_MODE"] = "exit:42"
    assert main(["--diamond-debug-run"], env=box.env) == 42
    assert str(paths.apk(PKG)) in json.loads(box.record.read_text())["argv"]
    assert paths.apk(PKG).stat().st_mtime_ns == old_time
    output = capsys.readouterr()
    assert "fake atl output" in output.out


def test_foreign_signature_never_replaces_existing_app(box, debug_profile, identities, capsys):  # noqa: F811
    payload, paths = debug_profile
    _signed_apk(payload, identities[0])
    assert main(["--diamond-debug-install"], env=box.env) == 0
    before = paths.apk(PKG).read_bytes()
    _signed_apk(payload, identities[1], content=b"wrong signer")
    assert main(["--diamond-debug-install"], env=box.env) != 0
    assert paths.apk(PKG).read_bytes() == before
    assert "Signing certificate does not match" in capsys.readouterr().err
    _signed_apk(payload, identities[0], content=b"same signer update")
    assert main(["--diamond-debug-install"], env=box.env) == 0
    assert paths.apk(PKG).read_bytes() == payload.read_bytes()


def test_invalid_input_never_creates_an_apk(box, debug_profile, identities):  # noqa: F811
    payload, paths = debug_profile
    make_apk(payload, manifest=axml_manifest())
    assert main(["--diamond-debug-install"], env=box.env) != 0
    _signed_apk(payload, identities[0])
    raw = bytearray(payload.read_bytes())
    raw[35] ^= 1
    payload.write_bytes(raw)
    assert main(["--diamond-debug-install"], env=box.env) != 0
    _signed_apk(payload, identities[0], package="com.aurora.store")
    assert main(["--diamond-debug-install"], env=box.env) != 0
    assert not paths.apk("com.aurora.store").exists()
    assert not paths.apk(PKG).exists()
    payload.unlink()
    payload.symlink_to(box.apk)
    assert main(["--diamond-debug-install"], env=box.env) != 0


def test_fixed_arguments_and_sd_scope(box, debug_profile, identities):  # noqa: F811
    payload, paths = debug_profile
    _signed_apk(payload, identities[0])
    assert main(["--diamond-debug-install", str(payload)], env=box.env) != 0
    box.env.pop("DIAMOND_APK_ENVIRONMENT")
    assert main(["--diamond-debug-install"], env=box.env) != 0
    assert not paths.apk(PKG).exists()


def test_debug_stream_keeps_stdout_stderr_separate(capsys):
    result = run_atl([sys.executable, "-c", "import sys; print('STDOUT'); print('STDERR',file=sys.stderr); sys.exit(17)"],
                     os.environ, None, {}, preserve_streams=True)
    assert result == 17
    captured = capsys.readouterr()
    assert captured.out == "STDOUT\n"
    assert captured.err == "STDERR\n"
