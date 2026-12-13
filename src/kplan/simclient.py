"""HTTP client for the factory simulator, with timeouts and retries."""
import json
import threading
import time

import httpx


class SimClient:
    def __init__(self, base_url="http://127.0.0.1:8090", timeout_s=10.0, retries=2):
        # Windows tries IPv6 (::1) first for "localhost"; the simulator only listens on IPv4,
        # so every new connection waited about 2 s. 127.0.0.1 goes straight to IPv4.
        self.base = base_url.rstrip("/").replace("://localhost", "://127.0.0.1")
        self.http = httpx.Client(timeout=timeout_s)
        self.retries = retries

    def _call(self, method, path, body=None):
        last = None
        for i in range(self.retries + 1):
            try:
                r = self.http.request(method, self.base + path, json=body)
                if r.status_code >= 500:
                    raise httpx.HTTPStatusError(f"{r.status_code}", request=r.request, response=r)
                data = r.json()
                if r.status_code >= 400:
                    raise RuntimeError(data.get("error") or f"HTTP {r.status_code}")
                return data
            except (httpx.TransportError, httpx.HTTPStatusError) as err:
                last = err
                time.sleep(0.3 * 2 ** i)
        raise RuntimeError(f"simulator not reachable: {last}")

    def master(self):
        return self._call("GET", "/master")

    def briefing(self):
        return self._call("GET", "/briefing")

    def report(self):
        return self._call("GET", "/report")

    def clock(self):
        return self._call("GET", "/clock")

    def set_clock(self, **kw):
        return self._call("POST", "/clock", kw)

    def skip(self):
        return self._call("POST", "/clock/skip", {})

    def plan(self, plan, dry_run=False):
        return self._call("POST", "/plan" + ("?dry_run=1" if dry_run else ""), plan)

    def inject(self, event):
        return self._call("POST", "/inject", event)

    def reset(self, scenario=None):
        return self._call("POST", "/reset", {"scenario": scenario} if scenario else {})

    def listen(self, on_event, stop: threading.Event):
        """Follow GET /events/stream (server-sent events) and call on_event(name, data). Reconnects on errors."""
        while not stop.is_set():
            try:
                with httpx.stream("GET", self.base + "/events/stream", timeout=httpx.Timeout(10.0, read=40.0)) as r:
                    name = None
                    for line in r.iter_lines():
                        if stop.is_set():
                            return
                        if line.startswith("event:"):
                            name = line[6:].strip()
                        elif line.startswith("data:") and name:
                            try:
                                data = json.loads(line[5:].strip() or "{}")
                            except ValueError:
                                data = {}
                            on_event(name, data)
                            name = None
            except Exception:
                time.sleep(2)
