# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Output the fitted VA firmware for offline inspection or authorized TPV packaging."""
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile

import stock
import tpv
import update

OUTPUT = stock.ROOT / stock.PACKAGE_DIR
REQUEST = "package-request.json"
UNSIGNED = "diamond-unsigned.pkg"


def package_request(info, record):
    """Use validated identification fields from the backup. No backup data is sent anywhere."""
    usb = info["usb_loader"]
    if ("startup" not in usb or info["loader"]["decoded_sha256"] != stock.VA_LOADER_SHA256 or
            info["project"] != "5387DTD_TPVLST_P_atdna" or "M260VA-MX" not in info["models_in_firmware"]):
        raise ValueError("Unrecognized Vizio loader or project")
    item, = tpv.records(record)
    component = item.payload()
    if (item.tag != b"firm" or item.flags or not item.body.startswith(tpv.MEDIA.pack(b"iMtK", 0))
            or not component.startswith(b"P935")):
        raise ValueError("Expected only the fitted P935 firmware")
    # decode_p935 has already checked these nul-terminated header fields.
    def field(offset, size):
        return component[offset:offset+size].split(b"\0", 1)[0].decode("ascii")

    return {
        "model": "M260VA-MX", "project": info["project"], "manufacturer": field(32, 16),
        "family": field(48, 32), "product": field(80, 16),
        "installed_version": info["software_version"], "source_sha256": info["sha256"],
        "filename": usb["default_filename"], "maximum_file_bytes": usb["startup"]["maximum_file_bytes"],
        "authentication": usb["startup"]["authentication"],
        "record_sha256": hashlib.sha256(record).hexdigest(), "record_bytes": len(record),
        "firm_sha256": hashlib.sha256(component).hexdigest(), "firm_bytes": len(component),
    }


def check_result(request, record, data, verification):
    """Only the external vendor tool can authenticate the envelope and check its version."""
    envelope = data[:tpv.ENVELOPE_BYTES]
    if len(envelope) != tpv.ENVELOPE_BYTES or len(set(envelope)) == 1:
        raise ValueError("Missing TPV envelope")
    if hashlib.sha256(envelope).hexdigest() == tpv.TCL_ENVELOPE_SHA256:
        raise ValueError("Refusing the TCL 32M150 envelope on a Vizio package")
    if hashlib.sha256(record).hexdigest() != request["record_sha256"]:
        raise ValueError("Firmware record changed after testing")
    if (not isinstance(verification, dict) or verification.get("authenticated") is not True or
            verification.get("newer_than_installed") is not True or
            verification.get("sha256") != hashlib.sha256(data).hexdigest() or
            any(verification.get(key) != request[key] for key in
                ("model", "project", "family", "installed_version"))):
        raise ValueError("Missing TPV verification for this package, project or installed version")
    if data[tpv.ENVELOPE_BYTES:] == record:
        return
    # A vendor packager may add a versioned media header. Require the verifier
    # to confirm it for this board. Never transplant a version from a sample.
    packaged, = tpv.records(data, tpv.ENVELOPE_BYTES)
    version = packaged.media_version()
    if (not version or packaged.flags or verification.get("media_version") != version or
            verification.get("media_version_supported") is not True):
        raise ValueError("Unverified TPV firmware media version or unexpected package layout")
    component = packaged.payload()
    original = tpv.Record(b"firm", tpv.MEDIA.pack(b"iMtK", 0) + component).encode()
    if (original != record or len(component) != request.get("firm_bytes") or
            hashlib.sha256(component).hexdigest() != request.get("firm_sha256")):
        raise ValueError("Package must contain exactly the tested P935 firmware")


def unsigned_program(data):
    item, = tpv.records(data)
    if item.tag != b"firm" or item.flags or not item.body.startswith(tpv.MEDIA.pack(b"iMtK", 0)):
        raise ValueError("Expected a single unwrapped firmware record")
    program = stock.decode_p935(item.payload())
    if not program.startswith(stock.WARM_ID, 4):
        raise ValueError("Expected the Diamond ARM926 launcher")
    return program


def package_files(folder, *, board=False):
    for path in folder.iterdir():
        companion = board and path.name in (stock.VGA_NAME, update.NAME)
        if (path.name == ".DS_Store" or companion) and not path.is_symlink() and path.is_file():
            continue
        yield path


def publish_unsigned(record, program_sha256, output=OUTPUT):
    """Write exactly the tested TPV record, without a placeholder USB envelope."""
    if hashlib.sha256(unsigned_program(record)).hexdigest() != program_sha256:
        raise ValueError("Unsigned firmware differs from the tested program")
    if output.is_symlink():
        raise ValueError("Refusing to publish through a symlink")
    output.mkdir(parents=True, exist_ok=True)
    dest = output / UNSIGNED
    if dest.is_symlink() or any(p != dest for p in package_files(output, board=True)):
        raise ValueError(f"Refusing to mix unsigned output with other files in {output}")
    if dest.exists():
        if not dest.is_file():
            raise ValueError(f"Expected a regular file at {dest}")
        old = dest.read_bytes()
        if old == record:
            return dest
        unsigned_program(old)  # Never replace an unrelated file.
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        candidate = Path(tmp) / UNSIGNED
        candidate.write_bytes(record)
        if candidate.read_bytes() != record:
            raise ValueError("Unsigned package readback failed")
        os.replace(candidate, dest)
    return dest


def verified_output(output):
    """Keep a previous offline build out of the verified USB directory."""
    if output.is_symlink():
        raise ValueError("Refusing to publish through a symlink")
    output.mkdir(parents=True, exist_ok=True)
    if any(p.name in (UNSIGNED, stock.VGA_NAME, update.NAME) and p.is_file() and not p.is_symlink()
           for p in package_files(output)):
        if any(p.name not in (UNSIGNED, "usb") for p in package_files(output, board=True)):
            raise ValueError(f"Unexpected files in {output}")
        output = output / "usb"
        if output.is_symlink():
            raise ValueError("Refusing to publish through a symlink")
        output.mkdir(exist_ok=True)
    if any(package_files(output)):
        raise ValueError(f"Refusing to replace existing files in {output}")
    return output


def publish(request, record, stage, adapter):
    """Run an explicitly configured local adapter. Do not search the firmware directory for tools."""
    if not adapter:
        raise ValueError("An authorized TPV packager and verifier is required for the V2.19 HMAC. "
                         f"Local inputs are in {stage}. No USB package was created.")
    tool = Path(adapter)
    if not tool.is_absolute() or not tool.is_file() or not os.access(tool, os.X_OK):
        raise ValueError("VIZIO_TPV_PACKAGER must name an absolute executable path")
    with tempfile.TemporaryDirectory(dir=stage) as tmp:
        folder = Path(tmp)
        spec = folder / REQUEST
        spec.write_text(json.dumps(request, indent=2) + "\n")
        source = folder / "diamond.tpv-records"
        source.write_bytes(record)
        candidate = folder / request["filename"]
        subprocess.run([tool, "pack", spec, source, candidate], cwd=folder, check=True)
        details = candidate.lstat()
        if not stat.S_ISREG(details.st_mode) or details.st_size > request["maximum_file_bytes"]:
            raise ValueError("Expected a regular package within the loader size limit")
        data = candidate.read_bytes()
        spec.write_text(json.dumps(request, indent=2) + "\n")
        verification = subprocess.check_output([tool, "verify", spec, candidate], cwd=folder)
        check_result(request, record, data, json.loads(verification))
        # Publish only the exact bytes covered by the verification result.
        dest = verified_output(OUTPUT) / candidate.name
        checked = folder / "verified"
        with checked.open("xb") as f:
            f.write(data)
        os.link(checked, dest)
    return dest
