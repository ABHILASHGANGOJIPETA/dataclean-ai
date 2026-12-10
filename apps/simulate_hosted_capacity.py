"""Run loopback API benchmarks under a Windows 0.1-logical-CPU simulation."""
import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic, sleep

import httpx
import psutil

from apps.verify_hosted_resources import benchmark

MIB = 1024 * 1024
STOP_MEMORY = 440 * MIB


@contextmanager
def simulated_server():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    origin = f"http://127.0.0.1:{port}"
    with TemporaryDirectory(prefix="dataclean-capacity-") as temporary:
        env = {**os.environ, "DATACLEAN_DEMO_HOST": "127.0.0.1", "DATACLEAN_DEMO_ORIGIN": origin,
               "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1", "TEMP": temporary, "TMP": temporary}
        with (Path(temporary) / "server.log").open("w+", encoding="utf-8") as log:
            process = subprocess.Popen([sys.executable, "-m", "uvicorn", "apps.hosted:application", "--factory",
                                        "--host", "127.0.0.1", "--port", str(port), "--workers", "1",
                                        "--limit-concurrency", "24", "--no-access-log", "--no-proxy-headers"],
                                       env=env, stdout=log, stderr=log)
            stop = Event()
            # A Windows venv interpreter can launch a second interpreter process.
            processes = [psutil.Process(process.pid)]
            metrics = {"baseline_mib": None, "peak_mib": 0.0, "memory_guard_hit": False}

            def sample():
                infos = [item.memory_info() for item in processes if item.is_running()]
                return max(sum(info.rss for info in infos), sum(info.private for info in infos))

            def throttle():
                try:
                    cores = processes[-1].cpu_affinity()
                    core = cores[0]
                    processes[-1].cpu_affinity([core])
                    api = processes[-1]
                    while not stop.is_set():
                        measured = sample()
                        metrics["peak_mib"] = round(max(measured / MIB, metrics["peak_mib"]), 2)
                        if measured >= STOP_MEMORY:
                            metrics["memory_guard_hit"] = True
                            api.kill()
                            return
                        stop.wait(0.020)
                        api.suspend()
                        try:
                            stop.wait(0.180)
                        finally:
                            api.resume()
                except psutil.NoSuchProcess:
                    pass

            monitor = None
            try:
                deadline = monotonic() + 30
                with httpx.Client(trust_env=False, timeout=2) as client:
                    while monotonic() < deadline and process.poll() is None:
                        try:
                            if client.get(origin + "/health").is_success:
                                break
                        except httpx.TransportError:
                            pass
                        sleep(0.25)
                    else:
                        log.seek(0)
                        raise RuntimeError(f"Loopback API did not start: {log.read()[-1200:]}")
                processes.extend(processes[0].children(recursive=True))
                metrics["baseline_mib"] = round(sample() / MIB, 2)
                monitor = Thread(target=throttle, daemon=True)
                monitor.start()
                yield origin, metrics
            finally:
                stop.set()
                if monitor:
                    monitor.join(3)
                for child in reversed(processes[1:]):
                    if child.is_running():
                        child.kill()
                        child.wait(10)
                if process.poll() is None:
                    process.terminate()
                    process.wait(10)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", action="append", nargs=3, type=int, metavar=("ROWS", "COLUMNS", "XLSX_SHEETS"), required=True)
    parser.add_argument("--text-width", type=int, default=0)
    args = parser.parse_args()
    for start in range(0, len(args.case), 3):
        with simulated_server() as (origin, memory):
            for case in args.case[start:start + 3]:
                try:
                    result = benchmark(origin, *case, text_width=args.text_width)
                except (httpx.HTTPError, RuntimeError, TimeoutError) as exc:
                    result = {"case": case, "error": str(exc)}
                print(json.dumps({**result, "memory": memory}), flush=True)
