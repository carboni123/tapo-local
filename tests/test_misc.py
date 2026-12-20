from __future__ import annotations

import asyncio
import sys

import pytest

from tapo_local.errors import MissingExtraError
from tapo_local.hooks import run_hook
from tapo_local.provisioning import Network, SelectionError, select_network, select_plug
from tapo_local.transport import ble
from tapo_local.transport.ble import FoundPlug, is_tapo_advertisement


def test_select_plug_and_network() -> None:
    plugs = [FoundPlug("P110_A", "AA:AA", -40, None), FoundPlug("P110_B", "BB:BB", -70, None)]
    assert select_plug(plugs, None) is None
    assert select_plug(plugs, "bb:bb") is plugs[1]
    with pytest.raises(SelectionError):
        select_plug(plugs, "CC:CC")
    nets = [Network("home", "wpa2_psk", 4), Network("guest", "none", 2)]
    assert select_network(nets, None) is None
    assert select_network(nets, "home") is nets[0]
    assert select_network(nets, "hidden") is None
    assert nets[1].is_open and not nets[0].is_open


def test_advertisement_filter() -> None:
    assert is_tapo_advertisement("P110_1234", [], "P110_")
    assert is_tapo_advertisement("", ["00008641-0000-1000-8000-00805f9b34fb"], "P110_")
    assert not is_tapo_advertisement("Headphones", [], "P110_")


def test_ble_missing_extra(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "bleak", None)  # makes `import bleak` raise ImportError
    with pytest.raises(MissingExtraError, match=r"tapo-local\[ble\]"):
        ble._bleak()


def test_run_hook() -> None:
    r = asyncio.run(run_hook("echo hello; echo oops >&2; exit 3", "t"))
    assert r is not None and (r.returncode, r.stdout, r.stderr) == (3, "hello", "oops")
    assert asyncio.run(run_hook("", "t")) is None
    slow = asyncio.run(run_hook("sleep 5", "t", timeout=0.2))
    assert slow is not None and slow.returncode is None


def test_exporter_metrics(fake_plug) -> None:  # type: ignore[no-untyped-def]
    from prometheus_client import CollectorRegistry, generate_latest

    from tapo_local import TapoPlug
    from tapo_local.exporter import Listen, Metrics

    reg = CollectorRegistry()
    m = Metrics(reg)
    plug = TapoPlug("h")
    assert asyncio.run(m.poll_once(plug, "office"))
    text = generate_latest(reg).decode()
    assert "# HELP tapo_power_watts" in text
    assert 'tapo_power_watts{plug="office"} 12.5' in text
    fake_plug.unreachable = True
    fake_plug.fail_next = [OSError("x"), OSError("y")]
    plug._transport = None
    assert not asyncio.run(m.poll_once(plug, "office"))
    text = generate_latest(reg).decode()
    assert 'tapo_up{plug="office"} 0.0' in text
    assert 'tapo_power_watts{plug="office"}' not in text
    assert Listen.parse("9110") == Listen("127.0.0.1", 9110)
    assert Listen.parse("0.0.0.0:9200") == Listen("0.0.0.0", 9200)


def test_library_imports_without_cli_extra() -> None:
    import subprocess

    code = (
        "import sys; sys.modules['typer'] = None; sys.modules['rich'] = None\n"
        "import tapo_local, tapo_local.client, tapo_local.exporter, tapo_local.provisioning\n"
        "import tapo_local.monitors.grid, tapo_local.monitors.appliance, tapo_local.config\n"
        "from tapo_local.__main__ import main\n"
        "main()\n"
    )
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
    assert r.returncode == 1
    assert "tapo-local[cli]" in r.stderr
    assert "Traceback" not in r.stderr
