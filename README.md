# AutoscriptXRAY

AutoscriptXRAY is an interactive VPN installer for Debian/Ubuntu VPS servers. It installs and manages XRAY accounts, WireGuard, UDP ZIVPN, command-line menus, and an optional HTTPS web panel.

## Features

- XRAY VMess, VLESS, Trojan, and Shadowsocks over WebSocket/gRPC
- WireGuard account management
- UDP ZIVPN account management
- HTTPS web panel at `/panel/`
- Interactive terminal menu with user, service, and bandwidth status
- Backup, domain, DNS, speedtest, and runtime tools

## Requirements

- Fresh VPS with root access
- Debian 12 recommended, Debian 11 supported
- Ubuntu 22.04 supported, Ubuntu 20.04 limited support
- KVM/VMWare virtualization recommended
- A domain already pointed to the VPS public IPv4 address
- Ports `80` and `443` open and unused before install

OpenVZ is not supported.

## Quick Install

```bash
apt update -y && apt upgrade -y
apt install -y git curl screen sudo

git clone https://github.com/Jamil14-sas/Jenabautoscriptxray.git
cd AutoscriptXRAY

chmod +x setup.sh uninstall.sh
screen -S autoscript ./setup.sh
```

The installer asks for your domain, installs the services, and adds the `menu` command.

After installation, open the menu:

```bash
menu
```

## Web Panel

The web panel installer is available from the terminal menu:

```bash
menu
```

Choose `SETUP WEBPANEL`, or run it directly:

```bash
bash /etc/autoscriptvpn/webpanel/install-webpanel.sh
```

The installer prints the panel URL and temporary admin password. The default URL is:

```text
https://your-domain.example/panel/
```

Change the temporary password on first login.

## Common Checks

If clients cannot connect, check the listeners and ports:

```bash
ss -tulpn | grep -E ':80|:443|127.0.0.1'
lsof -i :80,443
systemctl status xray nginx --no-pager
```

Check the saved domain:

```bash
cat /etc/xray/domain
```

## Directory Layout

```text
AutoscriptXRAY/
├── setup.sh
├── menu.sh
├── uninstall.sh
├── install/
│   ├── xray.sh
│   ├── wg.sh
│   └── zivpn.sh
├── xray/
│   ├── m-vmess
│   ├── m-vless
│   ├── m-trojan
│   ├── m-ssws
│   └── add-, del-, cek-, renew- scripts
├── wg/
│   ├── m-wg
│   ├── wg-add.sh
│   ├── wg-del.sh
│   └── wg-show.sh
├── udp/
│   ├── m-zivpn
│   ├── add-zivpn.sh
│   ├── trial-zivpn.sh
│   ├── del-zivpn.sh
│   ├── renew-zivpn.sh
│   └── monitor/rebuild/check scripts
├── tools/
│   ├── tools-menu
│   ├── backup.sh
│   ├── domain.sh
│   ├── dns.sh
│   ├── running.sh
│   └── speedtest.sh
└── webpanel/
    ├── app.py
    ├── install-webpanel.sh
    ├── autoscript-webpanel.service
    └── static/
```

## Compatibility

| OS | Status |
| --- | --- |
| Debian 12 | Recommended |
| Debian 11 | Supported |
| Debian 10 | Deprecated |
| Ubuntu 22.04 | Supported |
| Ubuntu 20.04 | Limited support |
| OpenVZ | Not supported |
| KVM/VMWare | Recommended |

## Security Notes

- Publish only source files, not `/etc/xray`, `/etc/autoscriptvpn`, certificates, database files, or generated backups.
- Keep `.env`, `*.db`, `*.key`, `*.crt`, and backup archives out of git.
- The web panel creates a random temporary password and secret during install.
- Review scripts before running them on a production VPS.

## License

MIT License. See [LICENSE](LICENSE).
