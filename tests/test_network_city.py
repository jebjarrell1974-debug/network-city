import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402
from starlette.websockets import WebSocketDisconnect  # noqa: E402

import demo  # noqa: E402
import server  # noqa: E402
import settings  # noqa: E402
import sources  # noqa: E402

CFG = settings.parse({
    "self_label": "home", "hosts": [{"ip": "192.0.2.10", "label": "nas", "ssh": "me@nas"}],
    "passive": ["phone", "192.0.2.5"], "hidden": ["secret"],
})
STATUS = {
    "Self": {"HostName": "h", "NodeID": "1", "OS": "linux", "TailscaleIPs": ["192.0.2.1"]},
    "Peer": {
        "a": {"HostName": "raspberrypi", "NodeID": "2", "OS": "linux", "Online": True, "TailscaleIPs": ["192.0.2.10"], "CurAddr": "x"},
        "b": {"HostName": "My-Phone", "NodeID": "3", "OS": "iOS", "Online": True, "TailscaleIPs": ["192.0.2.11"]},
        "c": {"HostName": "secret-box", "NodeID": "4", "TailscaleIPs": ["192.0.2.12"]},
        "d": {"HostName": "friend", "NodeID": "5", "ShareeNode": True, "TailscaleIPs": ["192.0.2.13"]},
    },
}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(server, "cfg", settings.Settings())
    with TestClient(server.app) as c:
        yield c


def test_example_config_is_valid_and_private_by_default():
    cfg = settings.parse(json.loads((ROOT / "config.example.json").read_text()))
    assert cfg.bind == "127.0.0.1" and not cfg.demo


@pytest.mark.parametrize("ssh", ["-oProxyCommand=evil", "me@nas; rm x", ""])
def test_bad_ssh_targets_are_refused(ssh):
    with pytest.raises(settings.ConfigError):
        settings.parse({"hosts": [{"ip": "192.0.2.10", "label": "nas", "ssh": ssh}]})


def test_topology_labels_hides_and_marks():
    nodes, counts = sources.topology(STATUS, CFG)
    by = {n["host"]: n for n in nodes}
    assert set(by) == {"home", "nas", "My-Phone"}
    assert by["My-Phone"]["passive"] and not by["nas"]["passive"] and by["home"]["self"]
    assert counts == {"shared_dropped": 1, "hidden_dropped": 1, "kept": 3}


def test_passive_and_hidden_machines_are_never_contacted(monkeypatch):
    monkeypatch.setattr(sources, "_run", lambda *a: pytest.fail("contacted a machine"))
    assert sources.ping_rtt("My-Phone", "192.0.2.11", CFG) is None
    assert sources.ping_rtt("renamed", "192.0.2.5", CFG) is None
    assert sources.ping_rtt("secret-box", "192.0.2.12", CFG) is None
    assert not sources.sample_remote(settings.Host("192.0.2.5", "x", "me@x"), CFG)["ok"]


def test_address_rules_match_the_whole_address():
    assert CFG.is_passive("x", "192.0.2.5") and not CFG.is_passive("x", "192.0.2.50")


def test_ps_and_netdev_parsing():
    p = sources.parse_ps("  1  9.0  0.1 100 busy one\n  2 0.0 5.0 200 big\n  3 0.1 0.1 10 idle\njunk\n")
    assert [r["comm"] for r in p["rows"]] == ["busy one", "big"]
    assert p["total"] == 3 and p["other"]["count"] == 1
    n = sources.parse_netdev("h\nh\n eth0: 100 0 0 0 0 0 0 0 50 0\n lo: 1 0 0 0 0 0 0 0 1 0\nveth1: 1 0 0 0 0 0 0 0 1 0\n")
    assert n == [{"iface": "eth0", "rx_bytes": 100, "tx_bytes": 50}]


def test_ssh_only_runs_the_read_only_command():
    cmd = sources.ssh_command(CFG.hosts[0], CFG)
    assert cmd[-3:-1] == ["--", "me@nas"]
    assert cmd[-1] == "ps -eo pid,pcpu,pmem,rss,comm --no-headers; echo ---NETDEV---; cat /proc/net/dev"


def test_demo_runs_and_contacts_nothing(monkeypatch, client):
    monkeypatch.setattr(sources, "_run", lambda *a: pytest.fail("the demo ran a command"))
    for page in ("/", "/city", "/topology", "/sonifier", "/static/lib/feed.js"):
        assert client.get(page).status_code == 200
    assert client.get("/health").json()["demo"]
    t = client.get("/tick").json()
    assert len(t["nodes"]) == len(demo.MACHINES) and len(t["edges"]) == len(t["nodes"]) - 1
    assert all(n["ip"].startswith("192.0.2.") for n in t["nodes"])


def test_live_feed_and_shared_selection(client):
    with client.websocket_connect("/ws") as a:
        first = a.receive_json()
        assert first["nodes"]
        assert a.receive_json()["type"] == "select"
        for sent, expected in ((first["nodes"][1]["id"], first["nodes"][1]["id"]), ("nope", None), ([1], None)):
            a.send_json({"select": sent})
            while (m := a.receive_json()).get("type") != "select":
                pass
            assert m["selected"] == expected


def test_other_websites_cannot_open_the_feed(client):
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws", headers={"origin": "https://example.com"}) as s:
            s.receive_json()
    with client.websocket_connect("/ws", headers={"origin": "http://testserver"}) as s:
        assert s.receive_json()["nodes"]


def test_pages_load_nothing_from_the_internet():
    for page in (ROOT / "static").glob("*.html"):
        assert not re.search(r'(src|href)="(https?:)?//', page.read_text()), page.name
