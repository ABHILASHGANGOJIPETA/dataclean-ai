"""Capture real localhost workflow screenshots from the installed Chrome browser."""
import argparse
import base64
import json
from pathlib import Path
import subprocess
import tempfile
from time import monotonic, sleep
from urllib.parse import urlsplit

import httpx
from websockets.sync.client import connect

from data_cleaning_agent.cleaning.cli import _path


def wait(check, timeout=100):
    end = monotonic() + timeout
    while monotonic() < end:
        if result := check():
            return result
        sleep(.25)
    raise RuntimeError("The expected UI state did not render.")


def capture(socket, url, output, fixture, coverage_only=False):
    sequence = 0

    def send(method, **params):
        nonlocal sequence
        sequence += 1
        socket.send(json.dumps({"id": sequence, "method": method, "params": params}))
        while True:
            reply = json.loads(socket.recv(timeout=30))
            if reply.get("id") == sequence:
                if "error" in reply:
                    raise RuntimeError(f"Browser command failed: {method}")
                return reply.get("result", {})

    def evaluate(expression):
        return send("Runtime.evaluate", expression=expression, returnByValue=True)["result"].get("value")

    def contains(text, *, scoped=True):
        region = "document.querySelector('[data-testid=stMain]')" if scoped else "document.body"
        return evaluate(f"{region}?.innerText.includes({json.dumps(text)})")

    def click(selector, label):
        return evaluate(f"""(() => {{
            const element = Array.from(document.querySelectorAll({json.dumps(selector)}))
                .find(node => node.innerText.trim().includes({json.dumps(label)}));
            if (!element || element.disabled) return false;
            element.click(); return true;
        }})()""")

    def page(title):
        wait(lambda: click("[data-testid=stSidebar] label", title))
        wait(lambda: evaluate(f"document.querySelector('h1')?.textContent === {json.dumps(title)}"))

    def screenshot(filename):
        sleep(1)
        result = send("Page.captureScreenshot", format="png", captureBeyondViewport=False)
        (output / filename).write_bytes(base64.b64decode(result["data"]))

    send("Emulation.setDeviceMetricsOverride", width=1440, height=1050, deviceScaleFactor=1, mobile=False)
    send("Page.navigate", url=url)
    wait(lambda: contains("Profiled records"))
    assert not evaluate("Array.from(document.querySelectorAll('input')).some(node => node.type === 'password')")
    active = "[data-testid=stSidebar] [data-testid=stSelectbox]"
    if evaluate(f"document.querySelector('{active} [role=combobox]')?.value") != "employees.csv":
        evaluate(f"document.querySelector('{active} button[aria-haspopup=listbox]')?.click()")
        wait(lambda: click("[role=option]", "employees.csv"))
        wait(lambda: contains("employees.csv"))
    for title, marker, name in (
        ("AI Recommendations", "Proceed to Cleaning Workspace", "ai-recommendations.png"),
        ("Cleaning Workspace", "Proposed operations", "cleaning-workspace.png"),
        ("Explainable AI", "Operation explanations", "explainable-ai.png"),
        ("Reports and Downloads", "Download cleaned CSV", "reports-and-downloads.png"),
    ):
        page(title)
        wait(lambda: contains(marker))
        screenshot(name)
    if coverage_only:
        page("Cleaning Workspace")
        wait(lambda: click("summary", "Operation coverage"))
        wait(lambda: contains("Operation coverage"))
        evaluate("Array.from(document.querySelectorAll('summary')).find(node => "
                 "node.innerText.includes('Operation coverage'))?.scrollIntoView({block:'start'})")
        screenshot("operation-coverage.png")
        wait(lambda: evaluate("""(() => {
            const target = [...document.querySelectorAll('summary')]
                .find(node => node.innerText.includes('Remaining and newly detected findings'));
            if (!target) return false;
            target.scrollIntoView({block:'start'});
            return target.getBoundingClientRect().top >= 0 && target.getBoundingClientRect().top < 350;
        })()"""))
        screenshot("remaining-findings.png")
        return
    page("Dataset Upload")
    wait(lambda: evaluate("document.querySelector('input[type=file]') !== null"))
    document = send("DOM.getDocument")["root"]["nodeId"]
    upload = send("DOM.querySelector", nodeId=document, selector="input[type=file]")["nodeId"]
    send("DOM.setFileInputFiles", files=[str(fixture)], nodeId=upload)
    wait(lambda: contains(fixture.name))
    wait(lambda: click("button", "Upload dataset"))
    wait(lambda: contains("50,000 records") and contains("Start Analysis"))
    wait(lambda: click("button", "Start Analysis"))
    wait(lambda: contains("seconds elapsed") or contains("Overall quality"))
    captured_progress = contains("seconds elapsed")
    if captured_progress:
        screenshot("processing-progress.png")
    wait(lambda: contains("Overall quality"), timeout=180)
    print("Five live screenshots captured." if captured_progress else
          "Four live screenshots captured. The profiling job completed before a progress capture.")
    print("The profiling page updated automatically.")
    try:
        send("Browser.close")
    except Exception:
        pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--coverage-only", action="store_true")
    args = parser.parse_args()
    host = urlsplit(args.url)
    if host.scheme != "http" or host.hostname != "127.0.0.1" or host.username or host.password:
        raise ValueError("The capture target must be a loopback application.")
    fixture = _path("data/stage3-verified/performance.csv")
    output = _path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    browser = Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")
    with tempfile.TemporaryDirectory(dir=output, ignore_cleanup_errors=True) as profile:
        command = [str(browser), "--headless=new", "--disable-background-networking", "--disable-sync",
                   "--no-first-run", "--no-default-browser-check", "--disable-component-update",
                   "--remote-debugging-port=0", f"--user-data-dir={profile}", "about:blank"]
        process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            port_file = Path(profile) / "DevToolsActivePort"
            wait(port_file.is_file)
            port = port_file.read_text().splitlines()[0]
            with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False) as client:
                tab = wait(lambda: next((item for item in client.get("/json/list").json() if item["type"] == "page"), None))
            with connect(tab["webSocketDebuggerUrl"], max_size=32_000_000) as socket:
                capture(socket, args.url, output, fixture, args.coverage_only)
        finally:
            try:
                process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                process.terminate()
                process.wait(timeout=8)


if __name__ == "__main__":
    main()
