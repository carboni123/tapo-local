from __future__ import annotations

from pathlib import Path

import pytest

from tapo_local.config import Config, ConfigError, PlugTarget
from tapo_local.probes import Endpoint


def test_missing_file_is_empty(tmp_path: Path) -> None:
    cfg = Config.load(tmp_path / "nope.toml")
    assert cfg.plugs == {} and cfg.default is None
    with pytest.raises(ConfigError, match="no plug selected"):
        cfg.resolve()
    assert cfg.resolve(host="10.0.0.5").host == "10.0.0.5"


def test_roundtrip_and_precedence(tmp_path: Path) -> None:
    path = tmp_path / "c.toml"
    cfg = Config.load(path)
    cfg.add_plug(PlugTarget("192.168.0.100", alias="office"))
    cfg.add_plug(PlugTarget("192.168.0.101", port=8080, timeout=5, alias="modem"))
    cfg.save()

    cfg = Config.load(path)
    assert cfg.default == "office"
    assert cfg.resolve().host == "192.168.0.100"
    modem = cfg.resolve(alias="modem")
    assert (modem.host, modem.port, modem.timeout, modem.label) == (
        "192.168.0.101",
        8080,
        5,
        "modem",
    )
    # flag/env values override the alias
    assert cfg.resolve(alias="modem", port=81).port == 81
    # an explicit host wins over the alias entirely
    assert cfg.resolve(alias="modem", host="1.2.3.4").port == 80
    with pytest.raises(ConfigError, match="unknown plug alias"):
        cfg.resolve(alias="garage")


def test_bad_files(tmp_path: Path) -> None:
    p = tmp_path / "c.toml"
    p.write_text("[plugs.x]\nport = 1\n")
    with pytest.raises(ConfigError, match="needs a 'host'"):
        Config.load(p)
    p.write_text('default = "y"\n[plugs.x]\nhost = "h"\n')
    with pytest.raises(ConfigError, match="not defined"):
        Config.load(p)
    p.write_text("not = toml = at all")
    with pytest.raises(ConfigError):
        Config.load(p)


def test_endpoint_parse() -> None:
    assert Endpoint.parse("1.1.1.1:443") == Endpoint("1.1.1.1", 443)
    assert Endpoint.parse("[2606:4700::1111]:53") == Endpoint("2606:4700::1111", 53)
    assert str(Endpoint("::1", 53)) == "[::1]:53"
    with pytest.raises(ValueError):
        Endpoint.parse("nohost")
