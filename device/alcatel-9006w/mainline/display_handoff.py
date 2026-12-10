# SPDX-License-Identifier: GPL-2.0-only
"""Validate the early MDSS/backlight ordering prerequisites in the actual DT."""
import struct


def validate_display_handoff_cmdline(command_line):
    """Check the packaged kernel arguments without rewriting an override.

    The Linux 6.12 driver core defaults to managed/runtime-PM fw_devlink
    dependencies. Both explicit managed modes retain supplier probe ordering;
    off/permissive cannot provide the MDSS-before-PM-attach prerequisite.
    Bootloader additions made after packaging are not observable here.
    """
    from emmc_bootlog import _kernel_parameters

    # next_arg() also separates tabs/newlines outside double quotes. Preserve
    # quoted values and use the existing next_arg-style parameter reader.
    if "\0" in command_line:
        raise ValueError("display handoff command line contains a NUL byte")
    quoted, normalized = False, []
    for char in command_line:
        if char == '"':
            quoted = not quoted
        normalized.append(" " if not quoted and char in "\t\r\n\f\v" else char)
    mode = "rpm"
    explicit = False
    for name, value in _kernel_parameters("".join(normalized)):
        if name.replace("-", "_") != "fw_devlink":
            continue
        if value not in ("off", "permissive", "on", "rpm"):
            raise ValueError("invalid fw_devlink argument for the 9006W display handoff: "
                             f"{value!r}; use on/rpm or omit it for the kernel default")
        mode, explicit = value, True
    if mode in ("off", "permissive"):
        raise ValueError(f"fw_devlink={mode} disables the 9006W backlight supplier ordering "
                         "required before MDSS power-domain attachment/reset; remove that "
                         "argument or use fw_devlink=on/rpm")
    return {"validated": True, "fw_devlink": mode, "explicit": explicit,
            "scope": "packaged kernel arguments; bootloader-added arguments are not observed"}


def cells(value):
    if len(value) % 4:
        raise ValueError("display handoff phandle cells are truncated")
    return list(struct.unpack(">" + "I" * (len(value) // 4), value))


def validate_display_handoff_dtb(dtb, parse_fdt):
    nodes = parse_fdt(dtb)
    board = nodes.get("/", {}).get("compatible", b"").split(b"\0")
    if b"alcatel,9006w" not in board or b"qcom,msm8916" not in board:
        raise ValueError("display handoff requires the exact Alcatel 9006W/MSM8916 board")
    handles = {cells(prop["phandle"])[0]: path for path, prop in nodes.items() if "phandle" in prop}

    def compatible(name):
        matches = [(path, prop) for path, prop in nodes.items()
                   if name.encode() in prop.get("compatible", b"").split(b"\0")]
        if len(matches) != 1:
            raise ValueError("display handoff requires exactly one " + name)
        return matches[0]

    def enabled(path):
        while path:
            if nodes.get(path, {}).get("status", b"okay\0") not in (b"okay\0", b"ok\0"):
                raise ValueError("display handoff supplier/display node is disabled: " + path)
            path = path.rsplit("/", 1)[0] or "/" if path != "/" else ""

    def one_handle(prop, name):
        value = cells(prop.get(name, b""))
        if len(value) != 1 or value[0] not in handles:
            raise ValueError("display handoff requires a valid " + name + " supplier")
        return handles[value[0]]

    mdss_path, mdss = compatible("qcom,mdss")
    if (mdss.get("compatible") != b"qcom,mdss\0" or "iommus" in mdss
            or cells(mdss.get("reg", b"")) != [0x1a00000, 0x1000, 0x1ac8000, 0x3000]):
        raise ValueError("MDSS must remain the exact non-IOMMU, driver-populated MSM8916 parent")
    mdp_path, _ = compatible("qcom,msm8916-mdp5")
    if mdp_path.rsplit("/", 1)[0] != mdss_path:
        raise ValueError("MDP must be created as an MDSS child after the early guard")
    panel_path, panel = compatible("alcatel,9006w-hx8279a")
    if not panel_path.startswith(mdss_path + "/"):
        raise ValueError("captured panel must remain under MDSS")
    backlight_path = one_handle(mdss, "backlight")
    if backlight_path != one_handle(panel, "backlight"):
        raise ValueError("MDSS and panel must use the same backlight supplier")
    if nodes[backlight_path].get("compatible") != b"pwm-backlight\0":
        raise ValueError("display handoff requires the captured PWM backlight")
    for path in (mdss_path, mdp_path, panel_path, backlight_path):
        enabled(path)

    # Follow the actual supplier graph, including provider ancestors. A
    # display descendant here would make the early parent wait for itself.
    specifiers = {
        "pwms": "#pwm-cells", "clocks": "#clock-cells", "resets": "#reset-cells",
        "power-domains": "#power-domain-cells", "phys": "#phy-cells",
        "io-channels": "#io-channel-cells", "iommus": "#iommu-cells",
        "interrupts-extended": "#interrupt-cells", "interconnects": "#interconnect-cells",
    }
    pending, visited = [backlight_path], set()
    while pending:
        path = pending.pop()
        if path in visited:
            continue
        if path == mdss_path or path.startswith(mdss_path + "/"):
            raise ValueError("backlight supplier dependency reaches an MDSS child/parent")
        enabled(path)
        visited.add(path)
        if len(visited) > 256:
            raise ValueError("backlight supplier graph exceeds the bounded board topology")
        prop = nodes[path]
        parent = path.rsplit("/", 1)[0] or "/"
        if path != "/" and parent in nodes:
            pending.append(parent)
        for name, data in prop.items():
            count_name = specifiers.get(name)
            plain = (name.endswith("-supply") or name in ("backlight", "interrupt-parent")
                     or (name.startswith("pinctrl-") and name[8:].isdigit()))
            if not count_name and not plain:
                continue
            values = cells(data)
            while values:
                handle, *values = values
                if handle not in handles:
                    raise ValueError("backlight supplier graph contains an unresolved " + name)
                provider = handles[handle]
                pending.append(provider)
                count = cells(nodes[provider].get(count_name, b"")) if count_name else [0]
                if len(count) != 1 or count[0] > len(values):
                    raise ValueError("backlight supplier graph has invalid " + name + " arguments")
                values = values[count[0]:]
    return {"validated": True, "mdss": mdss_path, "mdp": mdp_path, "panel": panel_path,
            "backlight": backlight_path, "supplier_nodes_checked": sorted(visited),
            "ordering": "fw_devlink supplier readiness before platform PM attach; MDSS guard before reset/child creation",
            "release": "panel enable after two observed fresh vblanks", "hardware_flash_tested": False}
