# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
# Read Android bootconfig and/or the kernel cmdline. Never log the full
# contents, which may include the phone's serial number.
BEGIN {
    count = split(models, model, " ")
    for (i = 1; i <= count; ++i) valid[model[i]] = 1
}
{
    gsub(/[[:space:]]*=[[:space:]]*/, "=")
    gsub(/"/, "")
    for (field = 1; field <= NF; ++field) {
        split($field, kv, "=")
        key = kv[1]
        value = kv[2]
        if (key == "androidboot.product.device") {
            if (value == device) matched = 1
            else mismatch = 1
        } else if (key == "androidboot.product.model" || key == "androidboot.hardware.sku") {
            if (value !~ /^SM-/) continue
            sub(/\/DS(N)?$/, "", value)
            if (value in valid) matched = 1
            else mismatch = 1
        } else if (key == "androidboot.bootloader" && value ~ /^A[0-9][0-9][0-9]/) {
            # Samsung firmware revisions start with the model minus "SM-".
            found = 0
            for (i = 1; i <= count; ++i)
                if (index(value, substr(model[i], 4)) == 1) found = 1
            if (found) matched = 1
            else mismatch = 1
        }
    }
}
END { exit (!matched || mismatch) }
