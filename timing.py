import time, requests
for host in ("localhost", "127.0.0.1"):
    t = time.monotonic()
    for _ in range(5):
        requests.get(f"http://{host}:7788/api/stats", timeout=10)
    print(host, round((time.monotonic() - t) / 5 * 1000), "ms per call")