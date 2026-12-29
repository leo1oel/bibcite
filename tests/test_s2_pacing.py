import os
import sqlite3
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def _run_server(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def _record_slots(path):
    """Have the pacing database keep every slot it gives out, not only the last."""
    path.parent.mkdir(parents=True)
    connection = sqlite3.connect(path)
    connection.executescript(
        "CREATE TABLE s2_pacing (key TEXT PRIMARY KEY, last_dispatch INTEGER NOT NULL);"
        "CREATE TABLE slots (at INTEGER NOT NULL);"
        "CREATE TRIGGER first AFTER INSERT ON s2_pacing"
        " BEGIN INSERT INTO slots VALUES (new.last_dispatch); END;"
        "CREATE TRIGGER later AFTER UPDATE ON s2_pacing"
        " BEGIN INSERT INTO slots VALUES (new.last_dispatch); END;"
    )
    connection.close()


def test_independent_provider_processes_share_s2_dispatch_gate(tmp_path):
    # Intent: processes that share a Semantic Scholar key coordinate their
    # requests, 1.1 seconds apart. The gate spaces the slots it gives out; how
    # long a request then takes to arrive is up to the machine, so the time
    # between two arrivals can be shorter.
    arrivals = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            arrivals.append(time.time() * 1000)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, format, *args):
            pass

    pacing = tmp_path / "bibcite" / "requests.sqlite3"
    _record_slots(pacing)
    server, thread = _run_server(Handler)
    url = f"http://127.0.0.1:{server.server_port}/paper"
    script = (
        "import httpx; from bibcite.sources import _s2_get; "
        f"c=httpx.Client(); _s2_get(c, {url!r}, {{}}); c.close()"
    )
    env = {
        **os.environ,
        "XDG_CACHE_HOME": str(tmp_path),
        "S2_API_KEY": "shared-test-key",
    }
    command = ["uv", "run", sys.executable, "-c", script]
    processes = [
        subprocess.Popen(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        for _ in range(2)
    ]
    try:
        results = [process.communicate(timeout=10) for process in processes]
    finally:
        server.shutdown()
        thread.join()

    assert [process.returncode for process in processes] == [0, 0], results
    connection = sqlite3.connect(pacing)
    slots = [at for (at,) in connection.execute("SELECT at FROM slots ORDER BY at")]
    connection.close()
    assert len(slots) == len(arrivals) == 2
    assert slots[1] - slots[0] >= 1100
    # Neither request left before its slot.
    assert all(arrival >= slot for slot, arrival in zip(slots, sorted(arrivals)))


def test_provider_process_does_not_retry_real_429(tmp_path):
    calls = 0

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            nonlocal calls
            calls += 1
            self.send_response(429)
            self.send_header("Retry-After", "1")
            self.end_headers()

        def log_message(self, format, *args):
            pass

    server, thread = _run_server(Handler)
    url = f"http://127.0.0.1:{server.server_port}/paper"
    script = (
        "import httpx; from bibcite.sources import _s2_get; "
        f"c=httpx.Client(); _s2_get(c, {url!r}, {{}})"
    )
    env = {**os.environ, "XDG_CACHE_HOME": str(tmp_path), "S2_API_KEY": "test-key"}
    try:
        result = subprocess.run(
            ["uv", "run", sys.executable, "-c", script],
            env=env,
            capture_output=True,
            timeout=10,
            check=False,
        )
    finally:
        server.shutdown()
        thread.join()

    assert result.returncode != 0
    assert calls == 1
