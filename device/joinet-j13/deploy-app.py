#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Authorized APK deployment on the verified stock Joinet J13; no Diamond runtime."""
from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys

settings = importlib.util.spec_from_file_location("j13_diagnostics", Path(__file__).with_name("deploy-diagnostic.py"))
diagnostics = importlib.util.module_from_spec(settings)
settings.loader.exec_module(diagnostics)
DeploymentError = diagnostics.DeploymentError
PACKAGE = re.compile(r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+\Z")


def running_pids(table, package):
    lines = table.splitlines()
    if not lines:
        return []
    columns = lines[0].split()
    if "PID" not in columns:
        raise DeploymentError("Cannot identify app processes in stock Android ps.")
    pid_index = columns.index("PID")
    values = []
    for line in lines[1:]:
        row = line.split()
        if len(row) > pid_index and row[-1] == package and row[pid_index].isascii() and row[pid_index].isdigit():
            pid = int(row[pid_index])
            if pid > 0:
                values.append(pid)
    return sorted(set(values))


def operation(call, command, value, follow=False, *, stream=None):
    # Reuse the exact observed stock identity. Do not deploy to any other
    # Android targets merely because their ADB sessions are authorized.
    diagnostics.check_identity(call)
    if command == "install":
        apk = Path(value).absolute()
        if apk.is_symlink() or not apk.is_file() or apk.suffix.lower() != ".apk":
            raise DeploymentError("Choose one regular .apk file.")
        result = call("install", "-r", str(apk), timeout=180)
        if result.strip().splitlines()[-1:] != ["Success"]:
            raise DeploymentError(result or "Android Package Manager did not report success.")
        return result
    if not PACKAGE.fullmatch(value):
        raise DeploymentError("Specify the Android package ID (for example, com.example.app).")
    if command == "run":
        output = call("shell", "am", "start", "-a", "android.intent.action.MAIN",
                      "-c", "android.intent.category.LAUNCHER", "-p", value, "-W")
        if "Status: ok" not in output:
            raise DeploymentError(output or "Android did not report that the app started.")
        return output
    if command == "stop":
        call("shell", "am", "force-stop", value)
        return "Stopped " + value
    pids = running_pids(call("shell", "ps"), value)
    if command == "app-status":
        return json.dumps({"package": value, "running": bool(pids), "pids":pids})
    if len(pids) != 1:
        raise DeploymentError("Start the app first. Logs are available only for one exact app process.")
    # Older Android logcat builds may not support --pid. Do not fall back
    # to a system-wide log stream; keep other apps' data out of this command.
    help_text = call("logcat", "--help")
    if "--pid" not in help_text:
        raise DeploymentError("Stock Android logcat cannot isolate this app's PID.")
    args = ["logcat", f"--pid={pids[0]}", "-v", "threadtime"]
    if follow:
        if stream is None:
            raise DeploymentError("Log streaming is unavailable.")
        stream(*args)
        return ""
    return call(*args, "-d")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("install", "run", "stop", "app-status", "logs"))
    parser.add_argument("value", help="Local APK for install, Android package ID for other commands")
    parser.add_argument("--serial", help="Select an already-authorized ADB device")
    parser.add_argument("-f", "--follow", action="store_true", help="Follow PID-scoped logs if stock logcat supports it")
    args = parser.parse_args(argv)
    if args.follow and args.command!="logs":
        parser.error("--follow applies to logs")
    def stream(*cmd):
        process=subprocess.run(["adb","-s",serial,*cmd])
        if process.returncode:
            raise DeploymentError("Stock app log stream ended with an error.")
    try:
        serial=diagnostics.choose_serial(diagnostics.invoke("devices"),args.serial)
        call=lambda *cmd,**optional: diagnostics.invoke("-s",serial,*cmd,**optional)
        text=operation(call,args.command,args.value,args.follow,stream=stream)
        if text:
            print(text)
    except (DeploymentError,OSError,subprocess.SubprocessError) as failure:
        raise SystemExit(str(failure)) from None


if __name__ == "__main__":
    main()
