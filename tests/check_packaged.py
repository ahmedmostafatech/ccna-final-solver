"""Optional Windows acceptance test using private disposable Chrome on a free port.

No requests are sent to NetAcad. Every document is fulfilled in memory. If the
port does not point at this specific test tab, no solver is run. Existing Chrome
sessions and the GUI's usual port 9222 are left untouched.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import urllib.request
import uuid

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from test_browser import LAUNCH, RESOURCE, block, document
from adapt_fixtures import expected_pairs, matching_block
from solver import AnswerBank


def check(app):
    nonce = uuid.uuid4().hex
    launch = LAUNCH.replace("fixture-73", nonce)
    questions = {q["number"]: q for q in AnswerBank().questions}
    choice = questions[76]  # two answers, including a label with a trailing plus
    choices = list(reversed(choice["choices"]))
    expected = sorted(choices.index(a) for a in choice["answers"])
    exhibit = {**questions[1], "prompt": "Refer to the exhibit."}
    exhibit_indices = sorted(list(reversed(exhibit["choices"])).index(a) for a in exhibit["answers"])
    body = document([block(choice), block(exhibit, extra='<canvas height="30"></canvas>'),
                     matching_block(questions[10], distractor=True),
                     matching_block(questions[108], mode="drag"),
                     block({"prompt": "Open the PT Activity. Follow the instructions."})])
    parent = f'<title>{nonce}</title><iframe width="950" height="610" src="{RESOURCE}"></iframe>'

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]

    with tempfile.TemporaryDirectory(prefix="CCNA test runtime ") as temp, sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True,
                                     args=["--remote-debugging-address=127.0.0.1",
                                           f"--remote-debugging-port={port}"])
        try:
            context = browser.new_context(service_workers="block")

            def intercept(route):
                if route.request.url == launch:
                    route.fulfill(content_type="text/html; charset=utf-8", body=parent)
                elif route.request.url == RESOURCE:
                    route.fulfill(content_type="text/html; charset=utf-8", body=body)
                else:
                    route.abort()

            context.route("**/*", intercept)
            page = context.new_page()
            page.goto(launch)
            frame = page.frame(url=RESOURCE)
            frame.wait_for_selector(".current")
            identity = context.new_cdp_session(page).send("Target.getTargetInfo")["targetInfo"]["targetId"]
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=3) as response:
                tabs = [t for t in json.load(response) if t["type"] == "page"]
            if (len(tabs) != 1 or tabs[0]["id"] != identity or tabs[0]["url"] != launch
                    or tabs[0]["title"] != nonce):
                raise RuntimeError("The endpoint does not belong exclusively to the test fixture")
            env = os.environ.copy()
            env.pop("CCNA_SOLVER_STOP_FILE", None)
            env["CCNA_SOLVER_RUNTIME"] = temp
            completed = subprocess.run([app / "solver" / "solve_now.exe", "--cdp-port", str(port)], env=env, cwd=temp,
                                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=180,
                                       text=True, encoding="utf-8", creationflags=subprocess.CREATE_NO_WINDOW)
            print(completed.stdout, end="")
            if completed.returncode:
                raise RuntimeError(f"Frozen solver failed with exit code {completed.returncode}")
            events = frame.evaluate("actions")
            wanted = ([[1, "answer", i] for i in expected] + [[1, "submit"]]
                      + [[2, "answer", i] for i in exhibit_indices] + [[2, "submit"]]
                      + [[3, "match", a, b] for a, b in reversed(expected_pairs(questions[10]))]
                      + [[3, "submit"]]
                      + [[4, "match", a, b] for a, b in reversed(expected_pairs(questions[108]))]
                      + [[4, "submit"], [5, "skip"], [5, "submit"]])
            if events != wanted:
                raise RuntimeError(f"Unexpected action sequence {events}")
            if frame.locator(".submit-page input").is_checked() or not frame.locator(".submit-page").is_visible():
                raise RuntimeError("The final page was not left untouched")
            rows = json.loads((Path(temp) / "unmatched.json").read_text(encoding="utf-8"))
            if len(rows) != 1 or rows[0]["q_index"] != 5 or rows[0]["reason"] != "pt_activity":
                raise RuntimeError("Incorrect manual review log")
            print("PASS - isolated frozen CDP run: multi-select, generic exhibit tie-break, "
                  "shadow dropdown categories, drag/drop, unsupported skip and final-page stop.")
        finally:
            browser.close()


if __name__ == "__main__":
    check(Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else ROOT / "dist" / "CCNA Final Exam Solver")
