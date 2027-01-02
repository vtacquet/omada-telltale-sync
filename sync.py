#!/usr/bin/env python3
"""Sync Omada client names into hosts files and tell TelltaleDNS to reload.

Author: Vincent Tacquet <vincent.tacquet@gmail.com>
"""
import ipaddress
import json
import os
import re
import signal
import sys
import time

import requests
import urllib3

MAC = re.compile(r"([0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}")
REQUIRED = ("OMADA_HOST", "OMADA_SITE", "OMADA_CID", "CLIENT_ID", "CLIENT_SECRET")
SCOPE_ALL = 0  # 1 = online, 2 = offline, 3 = blocked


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
    """Every client the controller remembers, online and offline."""
    cid = env("OMADA_CID")
    with requests.Session() as session:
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
                         json={"page": page, "pageSize": 200, "scope": SCOPE_ALL,
                               "filters": {}})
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
        ip, name = ip.strip(), clean(name.strip())
        if not ip or not name:
            continue
        try:
            hosts[str(ipaddress.ip_address(ip))] = name
        except ValueError:
            log(f"Ignoring invalid IP in STATIC_HOSTS: {ip}")
    return hosts


def remember(clients, memory, now):
    """Merge the Omada rows into what we saw before, keyed by MAC."""
    merged = dict(memory)
    for row in clients:
        mac = row.get("mac")
        if not mac:
            continue
        old = memory.get(mac, {})
        online = bool(row.get("active"))
        seen = now if online else max((row.get("lastSeen") or 0) / 1000, old.get("seen", 0))
        ip = row.get("ip") or old.get("ip")
        name = hostname(row) or old.get("name")
        if ip and name:
            merged[mac] = {"ip": ip, "name": name, "seen": seen, "online": online}
    # a client that Omada no longer returns is not online anymore
    returned = {row.get("mac") for row in clients}
    for mac in merged.keys() - returned:
        merged[mac] = {**merged[mac], "online": False}
    return merged


def client_hosts(memory, static, now, max_age):
    """Build {ip: name} from the remembered clients. max_age 0 = never expire."""
    recent = [c for c in memory.values()
              if c["online"] or not max_age or now - c["seen"] <= max_age]
    # one owner per IP: online wins, then the most recently seen
    by_ip = {c["ip"]: c for c in sorted(recent, key=lambda c: (c["online"], c["seen"]))}
    # a recreated container gets a new MAC: drop the stale twin of an online name
    online = {c["name"] for c in by_ip.values() if c["online"]}
    found = {ip: c["name"] for ip, c in by_ip.items()
             if ip not in static and (c["online"] or c["name"] not in online)}
    names = list(found.values())
    return {ip: f"{n}-{ip.split('.')[-1]}" if names.count(n) > 1 else n
            for ip, n in found.items()}


def render(hosts):
    return "".join(f"{ip} {name}\n" for ip, name in sorted(hosts.items()))


def load_memory(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return {}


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
    if env("VERIFY_SSL", "true").lower() == "false":
        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
    directory = env("OUTPUT_DIR", "/hosts")
    clients_file = os.path.join(directory, env("CLIENTS_FILE", "omada.clients"))
    devices_file = os.path.join(directory, env("DEVICES_FILE", "omada.devices"))
    memory_file = os.path.join(directory, ".omada.state.json")
    interval = int(env("SYNC_INTERVAL", "300"))
    max_age = float(env("CLIENT_MAX_AGE_HOURS", "24")) * 3600
    memory = load_memory(memory_file)
    pending = True  # always reload once after start
    while True:
        static = static_hosts()
        if write_if_changed(devices_file, render(static)):
            pending = True
        try:
            clients = fetch_clients()
            if not clients:
                raise RuntimeError("no clients returned")
            now = time.time()
            memory = remember(clients, memory, now)
            if max_age:  # forget expired entries
                memory = {m: c for m, c in memory.items()
                          if c["online"] or now - c["seen"] <= max_age}
            write_if_changed(memory_file, json.dumps(memory, sort_keys=True))
            hosts = client_hosts(memory, static, now, max_age)
            if not hosts and not static:
                raise RuntimeError("no usable clients returned")
            if write_if_changed(clients_file, render(hosts)):
                online = sum(bool(c.get("active")) for c in clients)
                log(f"Wrote {len(hosts)} client names ({online} online in Omada)")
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
