# AutoscriptXRAY WebPanel

Browser panel for creating and managing XRAY accounts from AutoscriptXRAY.

## Install

Run as root after the main AutoscriptXRAY installer has finished:

```bash
bash webpanel/install-webpanel.sh
```

The installer creates:

- `/opt/autoscript-webpanel`
- `/etc/autoscriptvpn/webpanel.env`
- `autoscript-webpanel.service`
- `/panel/` nginx reverse proxy on HTTPS

Credentials are printed after install and stored in `/etc/autoscriptvpn/webpanel.env`.

## Supported Accounts

- VMess
- VLESS
- Trojan
- Shadowsocks WS

The panel writes to `/etc/xray/config.json` and the matching `/etc/xray/*.db` files, then tests and restarts Xray.
