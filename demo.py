"""A made-up network, so you can see the views without connecting anything.

Every name, address, process and number here is invented. The addresses are from
192.0.2.0/24, a range reserved for documentation.
"""
from __future__ import annotations

import math
import random
import time

MACHINES = [
    # name, os, online, passive, direct path, base bytes per second
    ("atlas", "linux", True, False, True, 0),
    ("beacon", "linux", True, False, True, 180_000),
    ("comet", "linux", True, False, True, 42_000),
    ("drift", "linux", True, False, False, 9_000),
    ("ember", "linux", True, False, True, 1_400_000),
    ("fern", "windows", True, False, True, 25_000),
    ("glacier", "macOS", True, False, False, 6_000),
    ("harbor", "android", True, True, True, 1_200),
    ("iris", "iOS", False, False, False, 0),
    ("juniper", "linux", False, False, False, 0),
]
SAMPLED = {
    "atlas": ["python3", "postgres", "node", "redis-server", "nginx", "dockerd", "containerd"],
    "beacon": ["mediaserver", "ffmpeg", "smbd", "python3", "dockerd"],
    "comet": ["firefox", "code", "Xwayland", "pipewire", "bash"],
    "drift": ["python3", "mosquitto", "node"],
    "ember": ["python3", "blender", "ffmpeg", "Xorg", "node", "steam", "pipewire", "dockerd", "code"],
}

_rng = random.Random(7)
_bytes: dict[str, list[float]] = {}
_last = [time.time()]


def nodes() -> tuple[list[dict], dict]:
    now = time.time()
    dt, _last[0] = now - _last[0], now
    out = []
    for i, (name, os_name, online, passive, direct, base) in enumerate(MACHINES):
        total = _bytes.setdefault(name, [1e6 * (i + 1), 4e5 * (i + 1)])
        if online:
            wave = 1 + 0.7 * math.sin(now / (5 + i)) + _rng.uniform(-0.2, 0.2)
            total[0] += max(0.0, base * wave) * dt
            total[1] += max(0.0, base * 0.3 * wave) * dt
        out.append({
            "id": f"demo-{i}", "host": name, "os": os_name, "ip": f"192.0.2.{i + 10}",
            "online": online, "self": i == 0, "exit_node": False,
            "path": "direct" if direct else "derp", "relay": "" if direct else "demo",
            "rx_bytes": int(total[0]), "tx_bytes": int(total[1]),
            "last_handshake": str(int(now // (40 + 7 * i))) if online else "",
            "passive": passive,
        })
    return out, {"shared_dropped": 1, "hidden_dropped": 1, "kept": len(out)}


def procs() -> dict[str, dict]:
    out = {}
    for i, (name, *_rest) in enumerate(MACHINES):
        if name not in SAMPLED:
            continue
        rows = [{
            "pid": 1000 + n, "cpu": round(max(0.6, _rng.gammavariate(1.4, 6)), 1),
            "mem": round(_rng.uniform(0.6, 9), 1), "rss_kb": _rng.randint(20_000, 900_000), "comm": comm,
        } for n, comm in enumerate(SAMPLED[name])]
        rows.sort(key=lambda r: r["cpu"], reverse=True)
        idle = _rng.randint(90, 320)
        out[f"192.0.2.{i + 10}"] = {
            "ok": True, "label": name, "rows": rows, "total": idle + len(rows), "ifaces": [],
            "other": {"count": idle, "cpu": 2.1, "mem": 6.4},
        }
    return out


def rtts() -> dict[str, dict]:
    return {
        f"192.0.2.{i + 10}": {"rtt_ms": round((4 if direct else 38) + _rng.uniform(0, 9), 1),
                              "via": "direct" if direct else "derp"}
        for i, (_name, _os, online, passive, direct, _base) in enumerate(MACHINES)
        if i and online and not passive
    }
