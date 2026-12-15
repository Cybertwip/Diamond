#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
"""Local WebAuthn smoke test. Requires Chrome, Python websockets, and Go."""
import http.server
import itertools
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.request
from websockets.sync.client import connect

HERE = Path(__file__).resolve().parent
CHROME = (os.environ.get("CHROME") or shutil.which("chromium") or shutil.which("google-chrome")
          or "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")


class LocalPage(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(b"<!doctype html><title>Diamond Vault test</title>")

    def log_message(self, *_):
        pass


def run(home, origin):
    port = home / "DevToolsActivePort"
    for _ in range(150):
        if port.exists():
            break
        time.sleep(.1)
    with urllib.request.urlopen("http://127.0.0.1:" + port.read_text().splitlines()[0] + "/json/list", timeout=5) as response:
        endpoint = next(t["webSocketDebuggerUrl"] for t in json.load(response) if t["type"] == "page")
    with connect(endpoint) as ws:
        serial = itertools.count(1)

        def call(method, **params):
            idx = next(serial)
            ws.send(json.dumps(dict(id=idx, method=method, params=params)))
            while True:
                reply = json.loads(ws.recv(timeout=25))
                if reply.get("id") == idx:
                    if "error" in reply:
                        raise RuntimeError(reply["error"])
                    return reply["result"]

        def evaluate(code):
            result = call("Runtime.evaluate", expression=code, returnByValue=True, awaitPromise=True, userGesture=True)
            if "exceptionDetails" in result:
                raise RuntimeError(result["exceptionDetails"])
            return result["result"].get("value")

        call("Page.enable")
        call("Page.navigate", url=origin)
        while json.loads(ws.recv(timeout=10)).get("method") != "Page.loadEventFired":
            pass
        assert evaluate("location.origin") == origin
        call("WebAuthn.enable")
        call("WebAuthn.addVirtualAuthenticator", options=dict(
            protocol="ctap2", transport="usb", hasResidentKey=True, hasUserVerification=True,
            isUserVerified=True, automaticPresenceSimulation=True))
        hashes = evaluate((HERE / "browser.js").read_text() + "\nceremony()")
        print("PASS Chrome virtual USB WebAuthn create/get, UV, discoverable credential, wrong RP", flush=True)
        result = home / "vault-test.json"
        subprocess.run([os.environ.get("GO", "go"), "test", "-count=1", "-run", "^TestBrowser$", "."], cwd=HERE, check=True,
                       env=dict(os.environ, VAULT_BROWSER_HASHES=json.dumps(hashes), VAULT_BROWSER_RESULT=str(result)))
        assert evaluate("software(" + result.read_text() + "," + json.dumps(hashes) + ")") is True
        print("PASS Chrome WebCrypto verified Diamond CTAPHID registration data and signature, rejected changed challenge")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile, \
            http.server.HTTPServer(("127.0.0.1", 0), LocalPage) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        proc = subprocess.Popen([CHROME, "--headless=new", "--disable-background-networking", "--disable-sync",
                                 "--user-data-dir=" + profile, "--remote-debugging-port=0", "--no-first-run",
                                 "about:blank"], stderr=subprocess.DEVNULL)
        try:
            run(Path(profile), "http://localhost:" + str(server.server_port))
        finally:
            server.shutdown()
            proc.terminate()
            proc.wait(timeout=10)
