#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
# The secret exists only for this step. Keep the PEM out of argv, child
# environments, the checkout, build cache and every uploaded directory.
set +x
set -euo pipefail
if [[ -z "${DIAMOND_UPDATE_KEY:-}" ]]; then
  if [[ "$1" == checksums ]]; then
    echo '::error::Monthly releases require DIAMOND_UPDATE_KEY'
    exit 1
  fi
  echo 'No update signing key configured. Publishing raw images.'
  exit 0
fi
pem=$DIAMOND_UPDATE_KEY
unset DIAMOND_UPDATE_KEY

kind=$1
package=$2
if [[ "$kind" == boot ]]; then
  python3 - "$RUNNER_TEMP/apps/update" "$3" <<'PY'
from pathlib import Path
import sys

sys.path.insert(0, "device/common")
import split_ctw

index = split_ctw.full_directory(Path(sys.argv[1])) / "apps.ctw"
if split_ctw._read(index, split_ctw.PUBLIC_KEY).arch != int(sys.argv[2]):
    raise SystemExit("Boot and apps updates must target the same architecture")
PY
fi
(
  umask 077
  key=$(mktemp "${RUNNER_TEMP:?}/diamond-signing.XXXXXXXX")
  trap 'rm -f -- "$key"' EXIT
  trap 'exit 130' HUP INT TERM
  printf '%s\n' "$pem" > "$key"
  unset pem
  if [[ "$kind" == checksums ]]; then
    openssl pkeyutl -sign -rawin -inkey "$key" -in "$package/SHA256SUMS" -out "$package/SHA256SUMS.sig"
    openssl pkeyutl -verify -rawin -pubin -inkey device/j36-ultra/resources/update-public.pem \
      -in "$package/SHA256SUMS" -sigfile "$package/SHA256SUMS.sig"
  else
    DIAMOND_UPDATE_KEY="$key" python3 device/common/update_package.py "$@"
  fi
)
unset pem
if [[ "$kind" == checksums ]]; then exit 0; fi

# Check the signed header against the component's original build receipt.
# Apps and boot advance independently, even when shipped in the same run.
python3 - "$@" <<'PY'
import json
from pathlib import Path
import sys

sys.path.insert(0, "device/common")
import split_ctw

kind, package, bits, *boards = sys.argv[1:]
root = Path(package)
if kind == "apps":
    receipt = json.loads((root / "apps-image.json").read_text())
    version = receipt["ctw_version"]
    index = split_ctw.full_directory(root / "update") / "apps.ctw"
    role, board = split_ctw.APPS, 0
else:
    version = int((root / "ctw-version.txt").read_text())
    index = root / "update.ctw"
    role, board = split_ctw.BOOT, split_ctw.BOARDS[boards[0]]
with index.open("rb") as stream:
    header = split_ctw.HEADER.unpack(stream.read(split_ctw.HEADER.size))
if header[:5] != (split_ctw.MAGIC, role, int(bits), board, version):
    raise SystemExit("Update target or version differs from the build receipt")
print(f"Verified {kind} ARM{bits} update version {version}")
PY
(cd "$package" && sha256sum -c --quiet SHA256SUMS)
