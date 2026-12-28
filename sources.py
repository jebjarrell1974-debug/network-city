"""Read-only data sources.

Every function here only reads: `tailscale status`, `tailscale ping`, `ps` and
/proc/net/dev. Nothing writes, restarts or changes a machine, and there is no
packet capture. Traffic numbers come from counters the system already keeps.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import time

from settings import Host, Settings

TIMEOUT_STATUS = 10
TIMEOUT_PING = 6
TIMEOUT_SSH = 12

# Only processes above these get a building. The rest are counted together, which
# keeps a machine to about 10 buildings instead of 500.
CPU_MIN = 0.5
MEM_MIN = 1.0

# Docker, bridge and loopback noise.
IFACE_DROP_PREFIXES = ("veth", "docker", "br-", "lo", "virbr", "tap", "wg")


def _run(cmd: list[str], timeout: int) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except subprocess.TimeoutExpired:
        return 124, "timeout"
    except OSError as e:
        return 1, f"error: {e}"


# ── machines ──────────────────────────────────────────────────────────────
def tailscale_status() -> dict:
    """Local read of `tailscale status --json`. Touches no other machine."""
    rc, out = _run(["tailscale", "status", "--json"], TIMEOUT_STATUS)
    if rc != 0:
        return {}
    try:
        return json.loads(out)
    except json.JSONDecodeError:
        return {}


def _node_from(raw: dict, cfg: Settings, *, is_self: bool) -> dict:
    ips = raw.get("TailscaleIPs") or []
    ip = ips[0] if ips else ""
    # Tailscale names can repeat ("raspberrypi" three times), so a label from
    # the config, matched by address, wins over the name.
    labels = {h.ip: h.label for h in cfg.hosts}
    raw_name = raw.get("HostName") or "?"
    host = cfg.self_label if is_self else labels.get(ip, raw_name)
    direct = raw.get("CurAddr") or ""
    return {
        "id": raw.get("NodeID") or raw.get("ID") or ip or raw_name,
        "host": host,
        "os": raw.get("OS") or "",
        "ip": ip,
        "online": bool(raw.get("Online")) or is_self,
        "self": is_self,
        "exit_node": bool(raw.get("ExitNode")),
        "path": "direct" if direct else "derp",
        "relay": raw.get("Relay") or "",
        "rx_bytes": int(raw.get("RxBytes") or 0),
        "tx_bytes": int(raw.get("TxBytes") or 0),
        "last_handshake": raw.get("LastHandshake") or "",
        # Drawn as a dot. Never sampled, never pinged.
        "passive": not is_self and cfg.is_passive(raw_name, ip),
    }


def topology(status: dict, cfg: Settings) -> tuple[list[dict], dict]:
    """Turn Tailscale's peer list into nodes.

    Leaves out machines other people shared with you, and any you marked hidden.
    """
    if not status:
        return [], {"shared_dropped": 0, "hidden_dropped": 0, "kept": 0}

    nodes = []
    if status.get("Self"):
        nodes.append(_node_from(status["Self"], cfg, is_self=True))

    shared = hidden = 0
    for raw in (status.get("Peer") or {}).values():
        ips = raw.get("TailscaleIPs") or [""]
        if cfg.is_hidden(raw.get("HostName") or "", ips[0]):
            hidden += 1
        elif raw.get("ShareeNode"):
            shared += 1
        else:
            nodes.append(_node_from(raw, cfg, is_self=False))

    nodes.sort(key=lambda n: (not n["self"], not n["online"], n["host"].lower()))
    return nodes, {"shared_dropped": shared, "hidden_dropped": hidden, "kept": len(nodes)}


# ── round-trip time ───────────────────────────────────────────────────────
_PING_RE = re.compile(r"in (\d+(?:\.\d+)?)ms")


def ping_rtt(host: str, ip: str, cfg: Settings) -> dict | None:
    """One `tailscale ping`, by address. Refuses passive machines outright."""
    if not ip or cfg.is_passive(host, ip):
        return None
    _, out = _run(["tailscale", "ping", "-c", "1", "--timeout", "3s", ip], TIMEOUT_PING)
    m = _PING_RE.search(out)
    if not m:
        return {"rtt_ms": None, "via": "unreachable"}
    return {"rtt_ms": float(m.group(1)), "via": "derp" if "DERP" in out else "direct"}


# ── processes ─────────────────────────────────────────────────────────────
_PS_CMD = "ps -eo pid,pcpu,pmem,rss,comm --no-headers"
_MARK = "---NETDEV---"


def parse_ps(text: str) -> dict:
    rows, other_cpu, other_mem, total = [], 0.0, 0.0, 0
    for line in text.splitlines():
        parts = line.split(None, 4)
        if len(parts) < 5:
            continue
        try:
            pid, cpu, mem, rss = int(parts[0]), float(parts[1]), float(parts[2]), int(parts[3])
        except ValueError:
            continue
        total += 1
        if cpu > CPU_MIN or mem > MEM_MIN:
            rows.append({"pid": pid, "cpu": cpu, "mem": mem, "rss_kb": rss, "comm": parts[4].strip()})
        else:
            other_cpu += cpu
            other_mem += mem
    rows.sort(key=lambda r: r["cpu"], reverse=True)
    return {
        "rows": rows,
        "other": {"count": total - len(rows), "cpu": round(other_cpu, 1), "mem": round(other_mem, 1)},
        "total": total,
    }


def keep_iface(name: str) -> bool:
    name = (name or "").strip()
    return bool(name) and not name.startswith(IFACE_DROP_PREFIXES)


def parse_netdev(text: str) -> list[dict]:
    out = []
    for line in text.splitlines():
        if ":" not in line:
            continue
        name, rest = line.split(":", 1)
        fields = rest.split()
        if not keep_iface(name) or len(fields) < 9:
            continue
        try:
            out.append({"iface": name.strip(), "rx_bytes": int(fields[0]), "tx_bytes": int(fields[8])})
        except ValueError:
            continue
    return out


def _failed(why: str) -> dict:
    return {"ok": False, "error": why, "rows": [], "total": 0, "ifaces": [],
            "other": {"count": 0, "cpu": 0, "mem": 0}}


def sample_local() -> dict:
    rc, ps_out = _run(_PS_CMD.split(), TIMEOUT_SSH)
    if rc != 0:
        return _failed("ps didn't run")
    try:
        with open("/proc/net/dev", encoding="utf-8") as f:
            netdev = f.read()
    except OSError:
        netdev = ""
    return {**parse_ps(ps_out), "ifaces": parse_netdev(netdev), "ok": True}


def ssh_command(host: Host, cfg: Settings) -> list[str]:
    """One read-only command. ssh's normal host key check stays on, so connect to
    each machine once by hand before you add it."""
    cmd = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5"]
    if cfg.ssh_key:
        cmd += ["-i", os.path.expanduser(cfg.ssh_key)]
    return [*cmd, "--", host.ssh, f"{_PS_CMD}; echo {_MARK}; cat /proc/net/dev"]


def sample_remote(host: Host, cfg: Settings) -> dict:
    if cfg.is_passive(host.label, host.ip) or cfg.is_passive(host.ssh, host.ip):
        return _failed("passive machine, never contacted")
    rc, out = _run(ssh_command(host, cfg), TIMEOUT_SSH)
    if rc != 0:
        return _failed(out.strip()[:120])
    ps_text, _, net_text = out.partition(_MARK)
    return {**parse_ps(ps_text), "ifaces": parse_netdev(net_text), "ok": True}


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")
