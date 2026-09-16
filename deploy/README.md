# Deploying tapo-local (systemd + Grafana)

Run the exporter and/or the outage monitor as always-on Linux services, and visualize the
plug in Grafana.

## 1. Install the code

```bash
sudo git clone https://github.com/carboni123/tapo-local /opt/tapo-local
cd /opt/tapo-local
sudo python3 -m venv .venv
sudo .venv/bin/pip install -r requirements.txt
```

## 2. Configure

```bash
sudo mkdir -p /etc/tapo-local
sudo cp deploy/systemd/tapo.env.example /etc/tapo-local/tapo.env
sudo nano /etc/tapo-local/tapo.env        # set PLUG_IP and any hooks
```

## 3a. Prometheus exporter service

```bash
sudo cp deploy/systemd/tapo-exporter.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now tapo-exporter
curl localhost:9110/metrics               # verify
```

Point Prometheus at it (`prometheus.yml`):

```yaml
scrape_configs:
  - job_name: tapo
    static_configs:
      - targets: ['THIS_HOST:9110']
```

## 3b. Grid-outage monitor service (optional)

Runs `power_monitor.py` and fires your failover hooks. It runs as `User=tapo`, so create
that user (or change `User=` in the unit) and put the cloud credentials/hook scripts where
that user can reach them.

```bash
sudo useradd -r -s /usr/sbin/nologin tapo   # or reuse an existing user in the unit
sudo cp deploy/systemd/tapo-power-monitor.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now tapo-power-monitor
journalctl -u tapo-power-monitor -f         # watch it
```

Set `ON_OUTAGE` / `ON_RESTORE` in `tapo.env` to your spin-up / tear-down commands. Remember
the wiring rule from the main README: the **plug on raw mains**, the **router + this server on
the UPS**.

## 4. Grafana dashboard

`grafana/tapo-dashboard.json` visualizes the exporter's metrics (power, energy today/month,
relay state, Wi-Fi RSSI, online/overheat status).

Grafana → **Dashboards → New → Import → Upload JSON file** → pick `deploy/grafana/tapo-dashboard.json`
→ select your **Prometheus** datasource when prompted.

Metrics used: `tapo_up`, `tapo_power_watts`, `tapo_relay_on`, `tapo_energy_today_wh`,
`tapo_energy_month_wh`, `tapo_wifi_rssi_dbm`, `tapo_overheated`.

## Managing the services

```bash
systemctl status tapo-exporter tapo-power-monitor
journalctl -u tapo-exporter -f
sudo systemctl restart tapo-exporter        # after editing tapo.env
```

> Runs on Linux with systemd. On Windows, run the same scripts under Task Scheduler
> ("At startup", "Restart on failure"); on macOS, use a `launchd` plist.
