"""Collects read-only numbers from your machines and serves the three views.

  python3 server.py          uses config.json, or the demo if there isn't one
  python3 server.py --demo   always the demo

  GET /tick          the newest reading
  GET /replay?n=20   the last n readings
  WS  /ws            one reading every 2 seconds
"""
from __future__ import annotations

import asyncio
import json
import sys
import time
from collections import deque
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

import demo
import settings
import sources

STATIC = Path(__file__).resolve().parent / "static"

FAST_SECS = 2.0    # machines and byte counters
PROC_SECS = 60.0   # `ps` over ssh. Each one opens a login session on that machine, so keep it slow.
RTT_SECS = 15.0    # tailscale ping
RING = 300         # about 10 minutes of replay
MAX_CLIENTS = 32

cfg = settings.Settings()

_ring: deque = deque(maxlen=RING)
_clients: set[WebSocket] = set()
_selected: str | int | float | None = None   # the machine picked in any view, shared with all of them
_state: dict = {"tick": 0, "nodes": [], "counts": {}, "rtt": {}, "procs": {}, "prev": {}}


def _rate(prev: tuple | None, rx: int, tx: int, now: float) -> tuple[float, float]:
    if not prev or now <= prev[2]:
        return 0.0, 0.0
    dt = now - prev[2]
    return max(0.0, (rx - prev[0]) / dt), max(0.0, (tx - prev[1]) / dt)


def _rates(key: str, row: dict, now: float) -> dict:
    rx, tx = _rate(_state["prev"].get(key), row["rx_bytes"], row["tx_bytes"], now)
    _state["prev"][key] = (row["rx_bytes"], row["tx_bytes"], now)
    return {"rx_rate": round(rx, 1), "tx_rate": round(tx, 1)}


def build_tick() -> dict:
    now = time.time()
    self_id = next((n["id"] for n in _state["nodes"] if n["self"]), "self")
    nodes, edges = [], []
    for n in _state["nodes"]:
        rates = _rates(f"node/{n['id']}", n, now)
        p = _state["procs"].get(n["ip"])
        nodes.append({**n, **rates, "proc": p and {k: p[k] for k in ("ok", "total", "rows", "other")}})
        if n["self"]:
            continue
        r = _state["rtt"].get(n["ip"]) or {}
        edges.append({"source": self_id, "target": n["id"], "path": n["path"], "relay": n["relay"],
                      "online": n["online"], "rtt_ms": r.get("rtt_ms"), "rtt_via": r.get("via"), **rates})

    interfaces = {
        p["label"]: [{**i, **_rates(f"iface/{ip}/{i['iface']}", i, now)} for i in p["ifaces"]]
        for ip, p in _state["procs"].items() if p.get("ifaces")
    }
    _state["tick"] += 1
    return {"v": 1, "tick": _state["tick"], "ts": sources.now_iso(), "demo": cfg.demo,
            "counts": _state["counts"], "nodes": nodes, "edges": edges, "interfaces": interfaces}


async def _read_nodes() -> None:
    if cfg.demo:
        _state["nodes"], _state["counts"] = demo.nodes()
    else:
        nodes, counts = sources.topology(await asyncio.to_thread(sources.tailscale_status), cfg)
        if nodes:
            _state["nodes"], _state["counts"] = nodes, counts
    tick = build_tick()
    _ring.append(tick)
    await _broadcast(tick)


async def _read_procs() -> None:
    if cfg.demo:
        _state["procs"] = demo.procs()
        return

    async def one(host: settings.Host) -> None:
        sample = await asyncio.to_thread(sources.sample_remote, host, cfg)
        _state["procs"][host.ip] = {**sample, "label": host.label}

    self_ip = next((n["ip"] for n in _state["nodes"] if n["self"]), None)
    if self_ip:
        local = await asyncio.to_thread(sources.sample_local)
        _state["procs"][self_ip] = {**local, "label": cfg.self_label}
    passive = {n["ip"] for n in _state["nodes"] if n["passive"]}   # matched by name, too
    await asyncio.gather(*(one(h) for h in cfg.hosts if h.ip not in passive), return_exceptions=True)


async def _read_rtts() -> None:
    if cfg.demo:
        _state["rtt"] = demo.rtts()
        return

    async def one(n: dict) -> None:
        r = await asyncio.to_thread(sources.ping_rtt, n["host"], n["ip"], cfg)
        if r:
            _state["rtt"][n["ip"]] = r

    targets = [n for n in _state["nodes"] if n["online"] and not n["self"] and not n["passive"]]
    await asyncio.gather(*(one(n) for n in targets), return_exceptions=True)


async def _every(seconds: float, job) -> None:
    while True:
        try:
            await job()
        except Exception as e:  # noqa: BLE001 - one bad reading must not stop the rest
            print(f"[{job.__name__}] {e}", file=sys.stderr, flush=True)
        await asyncio.sleep(seconds)


async def _broadcast(message: dict) -> None:
    text = json.dumps(message)
    for ws in list(_clients):
        try:
            await ws.send_text(text)
        except Exception:  # noqa: BLE001 - that browser went away
            _clients.discard(ws)


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    try:
        await _read_nodes()   # the first ps needs to know which address is ours
    except Exception as e:  # noqa: BLE001
        print(f"[first reading] {e}", file=sys.stderr, flush=True)
    tasks = [asyncio.create_task(_every(s, j))
             for s, j in ((PROC_SECS, _read_procs), (RTT_SECS, _read_rtts), (FAST_SECS, _read_nodes))]
    yield
    for t in tasks:
        t.cancel()


app = FastAPI(title="Network City", lifespan=_lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


def _page(name: str):
    async def page() -> FileResponse:
        return FileResponse(STATIC / f"{name}.html")
    return page


for _path, _name in (("/", "index"), ("/topology", "topology"), ("/sonifier", "sonifier"), ("/city", "city")):
    app.get(_path)(_page(_name))


@app.get("/health")
async def health() -> dict:
    return {"ok": True, "demo": cfg.demo, "tick": _state["tick"], "nodes": len(_state["nodes"])}


@app.get("/tick")
async def tick() -> JSONResponse:
    return JSONResponse(_ring[-1] if _ring else {"error": "no reading yet"})


@app.get("/replay")
async def replay(n: int = 20) -> JSONResponse:
    return JSONResponse(list(_ring)[-max(1, min(n, RING)):])


def origin_ok(origin: str | None, host: str | None) -> bool:
    """Browsers let any site open a websocket to your machine, so only accept our own pages."""
    if origin is None:   # not a browser
        return True
    return origin in cfg.allowed_origins or (bool(host) and urlsplit(origin).netloc == host)


@app.websocket("/ws")
async def ws(sock: WebSocket) -> None:
    global _selected
    if len(_clients) >= MAX_CLIENTS or not origin_ok(sock.headers.get("origin"), sock.headers.get("host")):
        await sock.close(code=1008)
        return
    await sock.accept()
    try:
        if _ring:
            await sock.send_text(json.dumps(_ring[-1]))
        await sock.send_text(json.dumps({"type": "select", "selected": _selected}))
        _clients.add(sock)
        while True:
            # The only thing a page may send is which machine is selected.
            try:
                message = json.loads(await sock.receive_text())
            except json.JSONDecodeError:
                continue
            if isinstance(message, dict) and "select" in message:
                pick = message["select"]
                known = {n["id"] for n in _state["nodes"]}
                _selected = pick if isinstance(pick, (str, int, float)) and pick in known else None
                await _broadcast({"type": "select", "selected": _selected})
    except WebSocketDisconnect:
        pass
    finally:
        _clients.discard(sock)


def main() -> None:
    global cfg
    import uvicorn
    try:
        cfg = settings.load(demo="--demo" in sys.argv[1:])
    except settings.ConfigError as e:
        sys.exit(f"config problem: {e}")
    where = f"http://{'localhost' if cfg.bind in ('127.0.0.1', '0.0.0.0') else cfg.bind}:{cfg.port}"
    print(f"Network City is at {where}" + ("  (demo, made-up data)" if cfg.demo else ""), flush=True)
    uvicorn.run(app, host=cfg.bind, port=cfg.port, log_level="warning")


if __name__ == "__main__":
    main()
