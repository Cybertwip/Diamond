"""Exercise Diamond USB debug actions using APK Starter's real RSA/v2 verification."""
import json
import os
import shutil
import struct
import subprocess
import sys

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


def _signed_apk(path, identity, package=PKG, content=b"hello from Diamond"):
    key, cert, pub = identity
    make_apk(path, manifest=axml_manifest(package=package), files={"assets/fixture.txt": content})
    data = path.read_bytes()
    eocd = data.rindex(b"PK\x05\x06")
    central = struct.unpack_from("<I", data, eocd + 16)[0]
    ranges = [(0, central), (central, eocd), (eocd, len(data))]
    digest = apksig._content_digest(data, ranges, (eocd, central), "sha256")
    algo = struct.pack("<I", 0x0103)  # RSA PKCS#1 v1.5 with SHA-256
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
