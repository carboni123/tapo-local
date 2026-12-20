"""Plug selection and the optional config file.

Precedence: command-line flag > environment variable (``TAPO_*``, handled by the CLI) >
plug alias from the config file > built-in defaults.

``~/.config/tapo-local/config.toml`` (or ``$XDG_CONFIG_HOME/tapo-local/config.toml``):

    default = "office"

    [plugs.office]
    host = "192.168.0.100"

    [plugs.modem]
    host = "192.168.0.101"
    port = 80
    timeout = 10
"""

from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tapo_local.errors import TapoError
from tapo_local.transport.http import DEFAULT_PORT, DEFAULT_TIMEOUT

APP_DIR = "tapo-local"
CONFIG_NAME = "config.toml"
_ALIAS_RE = re.compile(r"^[A-Za-z0-9_-]+$")


class ConfigError(TapoError):
    """The config file is malformed, or no plug could be selected."""


def default_config_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / APP_DIR / CONFIG_NAME


@dataclass(frozen=True)
class PlugTarget:
    host: str
    port: int = DEFAULT_PORT
    timeout: float = DEFAULT_TIMEOUT
    alias: str | None = None

    @property
    def label(self) -> str:
        return self.alias or self.host


@dataclass
class Config:
    path: Path
    default: str | None = None
    plugs: dict[str, PlugTarget] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path | None = None) -> Config:
        path = path or default_config_path()
        if not path.exists():
            return cls(path)
        try:
            data = tomllib.loads(path.read_text(encoding="utf-8"))
        except tomllib.TOMLDecodeError as e:
            raise ConfigError(f"{path}: {e}") from e
        plugs: dict[str, PlugTarget] = {}
        for alias, entry in (data.get("plugs") or {}).items():
            if not isinstance(entry, dict) or "host" not in entry:
                raise ConfigError(f"{path}: [plugs.{alias}] needs a 'host'")
            plugs[alias] = PlugTarget(
                host=str(entry["host"]),
                port=int(entry.get("port", DEFAULT_PORT)),
                timeout=float(entry.get("timeout", DEFAULT_TIMEOUT)),
                alias=alias,
            )
        default = data.get("default")
        if default is not None and default not in plugs:
            raise ConfigError(f"{path}: default plug {default!r} is not defined under [plugs]")
        return cls(path, default, plugs)

    def resolve(
        self,
        *,
        alias: str | None = None,
        host: str | None = None,
        port: int | None = None,
        timeout: float | None = None,
    ) -> PlugTarget:
        """Pick the plug to talk to from flags/env (``host``/``alias``) and the config."""
        if host:
            base = PlugTarget(host)
        else:
            name = alias or self.default
            if name is None:
                raise ConfigError(
                    "no plug selected: pass --host/-H (or set TAPO_HOST), or --plug/-p ALIAS "
                    f"for a plug defined in {self.path}"
                )
            if name not in self.plugs:
                known = ", ".join(sorted(self.plugs)) or "none defined"
                raise ConfigError(f"unknown plug alias {name!r} (known: {known})")
            base = self.plugs[name]
        return PlugTarget(
            host=base.host,
            port=port if port is not None else base.port,
            timeout=timeout if timeout is not None else base.timeout,
            alias=base.alias,
        )

    def add_plug(self, target: PlugTarget, make_default: bool = False) -> None:
        if target.alias is None or not _ALIAS_RE.match(target.alias):
            raise ConfigError("alias must be letters, digits, '-' or '_'")
        self.plugs[target.alias] = target
        if make_default or self.default is None:
            self.default = target.alias

    def to_toml(self) -> str:
        lines: list[str] = []
        if self.default:
            lines += [f"default = {_q(self.default)}", ""]
        for alias, p in sorted(self.plugs.items()):
            lines.append(f"[plugs.{alias}]")
            lines.append(f"host = {_q(p.host)}")
            if p.port != DEFAULT_PORT:
                lines.append(f"port = {p.port}")
            if p.timeout != DEFAULT_TIMEOUT:
                lines.append(f"timeout = {p.timeout}")
            lines.append("")
        return "\n".join(lines)

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(self.to_toml(), encoding="utf-8")

    def as_dict(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "default": self.default,
            "plugs": {
                a: {"host": p.host, "port": p.port, "timeout": p.timeout}
                for a, p in sorted(self.plugs.items())
            },
        }


def _q(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'
