# omada-telltale-sync

Show TP-Link Omada client names in [TelltaleDNS](https://github.com/paimonsoror/telltaledns).

A small sidecar reads the client list from the Omada Open API, writes it as hosts files and sends TelltaleDNS a `SIGHUP`, which reloads without a restart. No Docker socket needed.

## Docker

https://hub.docker.com/repository/docker/vtacquet/omada-telltale-sync

check compose.allin or compose.yaml with .env.example

Add the extra volume to TelltaleDNS
```
  telltale:
  ...
    volumes:
     - /opt/docker/telltale/hosts:/etc/telltale/hosts:ro      # hosts folder
  ...
```

Add this to telltale.toml and restart TelltaleDNS
```
[local]
hosts_files = ["/etc/telltale/hosts/omada.clients", "/etc/telltale/hosts/omada.devices"]

# Optional: show names in the dashboard. Use your own subnet.
[reverse_dns]
networks = ["192.168.0.0/16"]
```


## Setup

1. In Omada, create an Open API application in client credentials mode.
2. Configure:

   ```sh
   cp .env.example .env && chmod 600 .env
   mkdir -p hosts
   ```

3. Give the TelltaleDNS container the same folder, read-only:

   ```yaml
   volumes:
     - /path/to/omada-telltale-sync/hosts:/etc/telltale/hosts:ro
   ```

4. Start the sync: `docker compose up -d --build`
5. Add to `telltale.toml`, then restart TelltaleDNS:

   ```toml
   [local]
   hosts_files = ["/etc/telltale/hosts/omada.clients", "/etc/telltale/hosts/omada.devices"]

   # Optional: label clients in the dashboard. Use your own subnet.
   [reverse_dns]
   enabled = true
   networks = ["192.168.0.0/16"]
   ```
6. Don't forget to go into TelltaleDNS "Settings" - "Query Handling" - "Device names from reverse DNS" and enable "Name devices from reverse DNS"

In a cluster, run one sync next to each node.

## Settings

All settings are environment variables, documented in [`.env.example`](.env.example).

## Good to know

- If you **recreate** the TelltaleDNS container, recreate the sync too: `docker compose up -d --force-recreate`
- The sync runs as root so it can signal the non-root TelltaleDNS process.
- If Omada is unreachable, the last good client list is kept.
- Duplicate names get the last part of the IP address as a suffix.

## Author

Vincent Tacquet <vincent.tacquet@gmail.com>. MIT license.
