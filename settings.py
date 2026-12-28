"""Reads config.json. Nothing about your network lives in the code.

With no config file (or with --demo) the server runs on made-up data and
contacts nothing.
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_PATH = HERE / "config.json"

# user@host, or a host alias from your ssh config. Never starts with "-", so a
# typo in the config can't turn into an ssh option.
_SSH_TARGET = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.@:-]*$")


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Host:
    ip: str
    label: str
    ssh: str


@dataclass(frozen=True)
class Settings:
    demo: bool = True
    bind: str = "127.0.0.1"
    port: int = 7835
    self_label: str = "this machine"
    ssh_key: str = ""
    hosts: tuple[Host, ...] = ()
    passive: tuple[str, ...] = ()
    hidden: tuple[str, ...] = ()
    allowed_origins: tuple[str, ...] = field(default=())

    def matches(self, names: tuple[str, ...], host: str, ip: str) -> bool:
        """A rule is an exact address, or part of a machine's name."""
        host = (host or "").lower()
        return any(rule == ip or (not _is_ip(rule) and rule in host) for rule in names)

    def is_hidden(self, host: str, ip: str = "") -> bool:
        return self.matches(self.hidden, host, ip)

    def is_passive(self, host: str, ip: str = "") -> bool:
        """True if this machine may be drawn but must never be contacted."""
        return self.is_hidden(host, ip) or self.matches(self.passive, host, ip)


def _is_ip(text: str) -> bool:
    try:
        ipaddress.ip_address(text)
        return True
    except ValueError:
        return False


def _names(raw: dict, key: str) -> tuple[str, ...]:
    value = raw.get(key, [])
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        raise ConfigError(f'"{key}" must be a list of names or addresses')
    return tuple(v.strip().lower() for v in value)


def parse(raw: dict) -> Settings:
    hosts = []
    for h in raw.get("hosts", []):
        ip, label, ssh = h.get("ip", ""), h.get("label", ""), h.get("ssh", "")
        if not _is_ip(ip):
            raise ConfigError(f"not an IP address: {ip!r}")
        if not label:
            raise ConfigError(f"the host at {ip} needs a label")
        if not _SSH_TARGET.match(ssh):
            raise ConfigError(f"not an ssh target: {ssh!r} (use user@host)")
        hosts.append(Host(ip, label, ssh))
    return Settings(
        demo=False,
        bind=str(raw.get("bind", "127.0.0.1")),
        port=int(raw.get("port", 7835)),
        self_label=str(raw.get("self_label", "this machine")),
        ssh_key=str(raw.get("ssh_key", "")),
        hosts=tuple(hosts),
        passive=_names(raw, "passive"),
        hidden=_names(raw, "hidden"),
        allowed_origins=tuple(raw.get("allowed_origins", [])),
    )


def load(demo: bool = False) -> Settings:
    path = Path(os.environ.get("NETWORK_CITY_CONFIG", DEFAULT_PATH))
    if demo or not path.exists():
        return Settings()
    try:
        return parse(json.loads(path.read_text(encoding="utf-8")))
    except (json.JSONDecodeError, TypeError, AttributeError) as e:
        raise ConfigError(f"{path.name} isn't valid: {e}") from e
