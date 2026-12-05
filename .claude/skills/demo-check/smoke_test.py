"""Headless smoke test for the Streamlit demo.

Usage (from repo root):
    .venv/bin/python .claude/skills/demo-check/smoke_test.py
    .venv/bin/python .claude/skills/demo-check/smoke_test.py --url http://localhost:8501
Exit code 0 = OK, 1 = problem found.
"""
import argparse
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

REPO = Path(__file__).resolve().parents[3]
SCREENSHOT = REPO / "cache" / "demo_check.png"

# Optional extra steps: list of (action, selector, value). Actions: "click", "expect_text".
SCENARIO: list[tuple[str, str, str]] = []


def wait_for_health(base_url: str, timeout_s: int = 60) -> bool:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"{base_url}/_stcore/health", timeout=2) as r:
                if r.status == 200:
                    return True
        except OSError:
            pass
        time.sleep(1)
    return False


def run_checks(base_url: str) -> list[str]:
    problems = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1400, "height": 900})
        console_errors = []
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
        page.goto(base_url)
        page.wait_for_selector('[data-testid="stApp"]', timeout=30_000)
        # Streamlit keeps a websocket open, so wait for the script to finish running instead of networkidle
        page.wait_for_timeout(1500)
        page.wait_for_selector('[data-testid="stStatusWidget"]', state="detached", timeout=60_000)

        for action, selector, value in SCENARIO:
            if action == "click":
                page.click(selector)
                page.wait_for_timeout(1500)
            elif action == "expect_text" and value not in page.inner_text(selector):
                problems.append(f"Expected text {value!r} in {selector}")

        exceptions = page.locator('[data-testid="stException"]')
        for i in range(exceptions.count()):
            problems.append("Streamlit exception: " + exceptions.nth(i).inner_text()[:300])
        if console_errors:
            print(f"[info] {len(console_errors)} browser console error(s): {console_errors[:3]}")

        SCREENSHOT.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(SCREENSHOT), full_page=True)
        print(f"[info] title: {page.title()!r}, screenshot: {SCREENSHOT}")
        browser.close()
    return problems


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", help="Use an already running app instead of starting one")
    parser.add_argument("--port", type=int, default=8599)
    parser.add_argument("--app", default="app/main.py", help="Streamlit entry file")
    args = parser.parse_args()

    server = None
    base_url = args.url or f"http://localhost:{args.port}"
    if not args.url:
        server = subprocess.Popen(
            [sys.executable, "-m", "streamlit", "run", args.app,
             "--server.headless", "true", "--server.port", str(args.port)],
            cwd=REPO, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        )
    try:
        if not wait_for_health(base_url):
            err = server.stderr.read().decode()[-1000:] if server and server.poll() is not None else ""
            print(f"PROBLEM: app not healthy at {base_url}\n{err}")
            return 1
        problems = run_checks(base_url)
    finally:
        if server:
            server.terminate()
            server.wait(timeout=10)

    if problems:
        print("PROBLEM:\n- " + "\n- ".join(problems))
        return 1
    print("OK: demo loads without Streamlit exceptions")
    return 0


if __name__ == "__main__":
    sys.exit(main())
