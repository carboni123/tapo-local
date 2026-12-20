# Deploying tapo-local (systemd + Grafana)

Run the Prometheus exporter and/or the grid-outage monitor as always-on Linux services, and
visualize the plug in Grafana. Both units read **one env file**. Every `TAPO_*` / hook variable
in it maps directly onto a `tapo` CLI option, so the units themselves have no arguments to edit.

## 1. Install

```bash
sudo python3 -m venv /opt/tapo-local/.venv
sudo /opt/tapo-local/.venv/bin/pip install 'tapo-local[cli,exporter] @ git+https://github.com/james-geiger/tapo-local'
/opt/tapo-local/.venv/bin/tapo --version
```

The units expect `tapo` at `/opt/tapo-local/.venv/bin/tapo`. If you install elsewhere, adjust
`ExecStart=`.

## 2. Configure

```bash
sudo mkdir -p /etc/tapo-local
sudo cp deploy/systemd/tapo.env.example /etc/tapo-local/tapo.env
sudoedit /etc/tapo-local/tapo.env        # set TAPO_HOST and any hooks
```

Check that the settings work before enabling anything:

```bash
sudo env $(grep -v '^#' /etc/tapo-local/tapo.env | xargs) /opt/tapo-local/.venv/bin/tapo status
```

## 3a. Prometheus exporter

```bash
sudo cp deploy/systemd/tapo-exporter.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now tapo-exporter
curl -s localhost:9110/metrics | grep tapo_   # verify
```

By default it listens on `127.0.0.1:9110`. If Prometheus runs on another host, set
`TAPO_EXPORTER_LISTEN=0.0.0.0:9110` and firewall the port appropriately. Then add a scrape job:

```yaml
scrape_configs:
  - job_name: tapo
    static_configs:
      - targets: ['THIS_HOST:9110']
```

To export several plugs from one process, define aliases (`tapo config add-plug …`) and change
`ExecStart=` to `tapo exporter serve -p office -p modem`.

## 3b. Grid-outage monitor (optional)

This unit runs `tapo monitor grid` and fires your `ON_OUTAGE` / `ON_RESTORE` /
`ON_NETWORK_LOSS` hooks. It runs as `User=tapo`, so create that user (or change `User=` to the
account that owns your cloud credentials):

```bash
sudo useradd -r -s /usr/sbin/nologin tapo
sudo cp deploy/systemd/tapo-power-monitor.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now tapo-power-monitor
journalctl -u tapo-power-monitor -f
```

Test the hooks without unplugging anything. Run the monitor in the foreground with a fake plug
address that will never answer:

```bash
tapo -H 192.0.2.1 monitor grid --interval 1s --fail-threshold 2 --on-outage 'echo OUTAGE'
```

Remember the wiring rule from the main README: the **plug on raw mains**, the **router and this
server on the UPS**.

## 4. Grafana dashboard

`grafana/tapo-dashboard.json` shows power, energy today/month, relay state, Wi-Fi RSSI and
online/overheat status. It has a **Plug** variable (from the `plug` label), so it handles
several plugs at once.

Go to Grafana → **Dashboards → New → Import → Upload JSON file**, pick
`deploy/grafana/tapo-dashboard.json`, and select your Prometheus datasource when prompted.

Metrics (all labelled `plug`): `tapo_up`, `tapo_power_watts`, `tapo_relay_on`,
`tapo_energy_today_wh`, `tapo_energy_month_wh`, `tapo_wifi_rssi_dbm`, `tapo_overheated`.

## Managing the services

```bash
systemctl status tapo-exporter tapo-power-monitor
sudo systemctl restart tapo-exporter        # after editing tapo.env
```

> These units assume Linux with systemd. On macOS, wrap the same `tapo …` command in a
> `launchd` plist. On Windows, use Task Scheduler with "At startup" and "Restart on failure".
