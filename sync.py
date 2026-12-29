#!/usr/bin/env python3
"""Sync Omada client names into hosts files and tell TelltaleDNS to reload.

Author: Vincent Tacquet <vincent.tacquet@gmail.com>
"""
import os
import re
import signal
import sys
import time

import requests

MAC = re.compile(r"([0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}")
REQUIRED = ("OMADA_HOST", "OMADA_SITE", "OMADA_CID", "CLIENT_ID", "CLIENT_SECRET")


def env(name, default=""):
    return os.getenv(name, "").strip().strip("\"'") or default


def log(message):
    print(message, flush=True)


def api(session, method, path, **kwargs):
    resp = session.request(method, env("OMADA_HOST").rstrip("/") + path, timeout=30,
                           verify=env("VERIFY_SSL", "true").lower() != "false", **kwargs)
    resp.raise_for_status()
    data = resp.json()
    if data.get("errorCode") != 0:
        raise RuntimeError(f"Omada API error {data.get('errorCode')}: {data.get('msg')}")
    return data["result"]


def fetch_clients():
    session, cid = requests.Session(), env("OMADA_CID")
    token = api(session, "POST", "/openapi/authorize/token?grant_type=client_credentials",
                json={"omadacId": cid, "client_id": env("CLIENT_ID"),
                      "client_secret": env("CLIENT_SECRET")})["accessToken"]
    session.headers["Authorization"] = f"AccessToken={token}"
    sites = api(session, "GET", f"/openapi/v1/{cid}/sites?pageSize=100&page=1")["data"]
    site = next((s["siteId"] for s in sites if s.get("name") == env("OMADA_SITE")), None)
    if site is None:
        raise ValueError(f"Site '{env('OMADA_SITE')}' not found")
    clients, page = [], 1
    while True:
        result = api(session, "POST", f"/openapi/v2/{cid}/sites/{site}/clients",
                     json={"page": page, "pageSize": 200})
        rows = result.get("data") or []
        clients += rows
        total = result.get("totalRows")
        if len(rows) < 200 or (total is not None and len(clients) >= int(total)):
            return clients
        page += 1


def clean(raw):
    return re.sub(r"[^A-Za-z0-9.-]+", "-", raw).strip("-.").lower()


def hostname(row):
    for key in ("name", "hostName", "hostname"):
        raw = str(row.get(key) or "").strip()
        # Omada shows the MAC as name for unknown devices: skip those
        if raw and not MAC.fullmatch(raw) and clean(raw):
            return clean(raw)
    return ""


def static_hosts():
    """Parse STATIC_HOSTS, formatted as 'ip=name,ip=name'."""
    hosts = {}
    for item in env("STATIC_HOSTS").split(","):
        ip, _, name = item.partition("=")
        if ip.strip() and clean(name.strip()):
            hosts[ip.strip()] = clean(name.strip())
    return hosts


def render(hosts):
    return "".join(f"{ip} {name}\n" for ip, name in sorted(hosts.items()))


def client_hosts(clients, static):
    found = {c["ip"]: hostname(c) for c in clients if c.get("ip") and hostname(c)}
    if not found:
        raise RuntimeError("no usable clients returned")
    names = list(found.values())
    return {ip: f"{n}-{ip.split('.')[-1]}" if names.count(n) > 1 else n
            for ip, n in found.items() if ip not in static}


def write_if_changed(path, content):
    try:
        with open(path, encoding="utf-8") as f:
            if f.read() == content:
                return False
    except FileNotFoundError:
        pass
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        f.write(content)
    os.chmod(path + ".tmp", 0o644)
    os.replace(path + ".tmp", path)  # atomic: never half written
    return True


def reload_telltale():
    name = env("TELLTALE_CONTAINER", "telltale")
    with open("/proc/1/comm", encoding="utf-8") as f:
        process = f.read().strip()
    if process != env("TELLTALE_PROCESS", "telltale"):
        log(f"Cannot see TelltaleDNS (PID 1 is '{process}'): check pid: container:{name}")
        return False
    os.kill(1, signal.SIGHUP)
    log(f"Reload sent to {name}")
    return True


def main():
    missing = [name for name in REQUIRED if not env(name)]
    if missing:
        sys.exit(f"Not set: {', '.join(missing)}")
    directory = env("OUTPUT_DIR", "/hosts")
    clients_file = os.path.join(directory, env("CLIENTS_FILE", "omada.clients"))
    devices_file = os.path.join(directory, env("DEVICES_FILE", "omada.devices"))
    interval = int(env("SYNC_INTERVAL", "300"))
    pending = True  # always reload once after start
    while True:
        static = static_hosts()
        if write_if_changed(devices_file, render(static)):
            pending = True
        try:
            hosts = client_hosts(fetch_clients(), static)
            if write_if_changed(clients_file, render(hosts)):
                log(f"Wrote {len(hosts)} client names")
                pending = True
        except Exception as exc:  # keep the last good file
            log(f"Error: {exc}")
        if not os.path.exists(clients_file):
            write_if_changed(clients_file, "")  # TelltaleDNS needs the file to exist
        if pending:
            pending = not reload_telltale()
        time.sleep(interval)


if __name__ == "__main__":
    main()
