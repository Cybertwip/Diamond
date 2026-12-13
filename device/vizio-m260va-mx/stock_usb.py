# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Pass one fitted VA firmware record to an authorized local TPV packager."""
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile

import stock
import tpv

OUTPUT = stock.ROOT / "build/package/armv5te/vizio-m260va-mx"
REQUEST = "package-request.json"


def package_request(info, record):
    """Use validated identification fields from the backup. No backup data is sent anywhere."""
    usb = info["usb_loader"]
    if ("startup" not in usb or info["loader"]["decoded_sha256"] != stock.VA_LOADER_SHA256 or
            info["project"] != "5387DTD_TPVLST_P_atdna" or "M260VA-MX" not in info["models_in_firmware"]):
        raise ValueError("Unrecognized Vizio loader or project")
    item, = tpv.records(record)
    component = item.payload()
    if item.tag != b"firm" or not component.startswith(b"P935"):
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
    if (len(data) != tpv.ENVELOPE_BYTES + len(record) or data[tpv.ENVELOPE_BYTES:] != record or
            hashlib.sha256(record).hexdigest() != request["record_sha256"]):
        raise ValueError("Package must contain exactly the tested firmware record")
    if len(set(data[:tpv.ENVELOPE_BYTES])) == 1:
        raise ValueError("Missing TPV envelope")
    if (not isinstance(verification, dict) or verification.get("authenticated") is not True or
            verification.get("newer_than_installed") is not True or
            verification.get("sha256") != hashlib.sha256(data).hexdigest() or
            any(verification.get(key) != request[key] for key in
                ("model", "project", "family", "installed_version"))):
        raise ValueError("Missing TPV verification for this package, project or installed version")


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
        if OUTPUT.is_symlink():
            raise ValueError("Refusing to publish through a symlink")
        OUTPUT.mkdir(parents=True, exist_ok=True)
        dest = OUTPUT / candidate.name
        if any(OUTPUT.iterdir()):
            raise ValueError(f"Refusing to replace existing files in {OUTPUT}")
        checked = folder / "verified"
        with checked.open("xb") as f:
            f.write(data)
        os.link(checked, dest)
    return dest
