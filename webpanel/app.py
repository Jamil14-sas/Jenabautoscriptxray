#!/usr/bin/env python3
import base64
import datetime as dt
import hashlib
import hmac
import ipaddress
import struct
import http.cookies
import json
import os
import re
import secrets
import shutil
import subprocess
import tarfile
import tempfile
import time
import shlex
import uuid
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse


BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"

CONFIG_PATH = Path(os.environ.get("WEBPANEL_XRAY_CONFIG", "/etc/xray/config.json"))
DOMAIN_PATH = Path(os.environ.get("WEBPANEL_DOMAIN_FILE", "/etc/xray/domain"))
DB_DIR = Path(os.environ.get("WEBPANEL_DB_DIR", "/etc/xray"))
XRAY_BIN = os.environ.get("WEBPANEL_XRAY_BIN", "/usr/local/bin/xray")
LISTEN_HOST = os.environ.get("WEBPANEL_HOST", "127.0.0.1")
LISTEN_PORT = int(os.environ.get("WEBPANEL_PORT", "2053"))
USERNAME = os.environ.get("WEBPANEL_USERNAME", "admin")
PASSWORD = os.environ.get("WEBPANEL_PASSWORD", "")
PASSWORD_HASH = os.environ.get("WEBPANEL_PASSWORD_HASH", "")
ENV_FILE = Path(os.environ.get("WEBPANEL_ENV_FILE", "/etc/autoscriptvpn/webpanel.env"))
FORCE_PASSWORD_CHANGE = os.environ.get("WEBPANEL_FORCE_PASSWORD_CHANGE", "0") == "1"
SECRET = os.environ.get("WEBPANEL_SECRET", PASSWORD or PASSWORD_HASH)
COOKIE_NAME = "autoscript_panel_session"
COOKIE_PATH = os.environ.get("WEBPANEL_COOKIE_PATH", "/panel")
COOKIE_SECURE = os.environ.get("WEBPANEL_COOKIE_SECURE", "0") == "1"
SESSION_TTL_SECONDS = int(os.environ.get("WEBPANEL_SESSION_TTL_SECONDS", "43200"))
LOGIN_RATE_LIMIT_WINDOW = int(os.environ.get("WEBPANEL_LOGIN_RATE_WINDOW", "600"))
LOGIN_RATE_LIMIT_MAX = int(os.environ.get("WEBPANEL_LOGIN_RATE_MAX", "6"))
ACTIVITY_LOG_PATH = Path(os.environ.get("WEBPANEL_ACTIVITY_LOG", str(DB_DIR / "webpanel-actions.log")))
BACKUP_DIR = Path(os.environ.get("WEBPANEL_BACKUP_DIR", str(DB_DIR / "webpanel-backups")))
BACKUP_KEEP = int(os.environ.get("WEBPANEL_BACKUP_KEEP", "20"))
TOTP_SECRET = os.environ.get("WEBPANEL_TOTP_SECRET", "").strip()
DEFAULT_XRAY_ACCESS_LOG = Path(os.environ.get("WEBPANEL_XRAY_ACCESS_LOG", "/var/log/xray/access.log"))
ONLINE_WINDOW_SECONDS = int(os.environ.get("WEBPANEL_ONLINE_WINDOW_SECONDS", "300"))
ONLINE_LOG_LINES = int(os.environ.get("WEBPANEL_ONLINE_LOG_LINES", "5000"))

USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{1,32}$")
SAFE_BACKUP_RE = re.compile(r"^webpanel-[A-Za-z0-9_.-]+\.tar\.gz$")
ACCESS_TIME_RE = re.compile(r"^(\d{4}/\d{2}/\d{2} \d{2}:\d{2}:\d{2})\b")
LOGIN_FAILURES = {}
CPU_SAMPLE = None
NETWORK_SAMPLE = None


class PanelError(Exception):
    def __init__(self, message, status=HTTPStatus.BAD_REQUEST):
        super().__init__(message)
        self.message = message
        self.status = status


PROTOCOLS = {
    "vmess": {
        "label": "VMess",
        "db": "vmess.db",
        "tags": ["vmess-ws-tls", "vmess-ws-nontls", "vmess-grpc"],
        "secret_key": "id",
    },
    "vless": {
        "label": "VLESS",
        "db": "vless.db",
        "tags": ["vless-ws-tls", "vless-ws-nontls", "vless-grpc"],
        "secret_key": "id",
    },
    "trojan": {
        "label": "Trojan",
        "db": "trojan.db",
        "tags": ["trojan-ws-tls", "trojan-grpc"],
        "secret_key": "password",
    },
    "ssws": {
        "label": "Shadowsocks",
        "db": "ssws.db",
        "tags": ["ssws-ws-tls", "ssws-ws-nontls", "ssws-grpc"],
        "secret_key": "password",
    },
}


def now_utc():
    return int(time.time())


def today():
    return dt.date.today()


def date_from_days(days):
    return today() + dt.timedelta(days=days)


def parse_expiry(value):
    try:
        return dt.date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def run_checked(command):
    result = subprocess.run(command, text=True, capture_output=True)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "command failed").strip()
        raise PanelError(detail, HTTPStatus.INTERNAL_SERVER_ERROR)
    return result.stdout.strip()


def read_text(path, default=""):
    try:
        return Path(path).read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return default


def valid_remote_addr(value):
    value = str(value or "").strip()
    if not value:
        return ""
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        return ""


def read_domain():
    if DOMAIN_PATH.exists():
        domain = DOMAIN_PATH.read_text(encoding="utf-8").strip()
        if domain:
            return domain
    return "localhost"


def load_config(path=CONFIG_PATH):
    try:
        with Path(path).open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError:
        raise PanelError(f"Missing Xray config: {path}", HTTPStatus.INTERNAL_SERVER_ERROR)
    except json.JSONDecodeError as exc:
        raise PanelError(f"Invalid Xray config JSON: {exc}", HTTPStatus.INTERNAL_SERVER_ERROR)


def atomic_write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except FileNotFoundError:
            pass
        raise


def backup_config():
    backup = CONFIG_PATH.with_name(f"{CONFIG_PATH.name}.webpanel-{int(time.time())}.bak")
    shutil.copy2(CONFIG_PATH, backup)
    shutil.copy2(CONFIG_PATH, CONFIG_PATH.with_suffix(CONFIG_PATH.suffix + ".bak"))
    return backup


def inbound_clients(config, tag):
    for inbound in config.get("inbounds", []):
        if inbound.get("tag") == tag:
            settings = inbound.setdefault("settings", {})
            return settings.setdefault("clients", [])
    raise PanelError(f"Missing Xray inbound tag: {tag}", HTTPStatus.INTERNAL_SERVER_ERROR)


def all_emails(config):
    emails = set()
    for inbound in config.get("inbounds", []):
        for client in inbound.get("settings", {}).get("clients", []) or []:
            email = client.get("email")
            if email:
                emails.add(email)
    return emails


def protocol_for_tag(tag):
    for protocol, meta in PROTOCOLS.items():
        if tag in meta["tags"]:
            return protocol
    return None


def get_client_from_config(config, protocol, username):
    for tag in PROTOCOLS[protocol]["tags"]:
        for client in inbound_clients(config, tag):
            if client.get("email") == username:
                return client
    return None


def validate_protocol(protocol):
    if protocol not in PROTOCOLS:
        raise PanelError("Unsupported protocol")
    return protocol


def validate_username(username):
    username = str(username or "").strip()
    if not USERNAME_RE.fullmatch(username):
        raise PanelError("Username must use 1-32 letters, numbers, or underscores")
    return username


def validate_days(days):
    try:
        days = int(days)
    except (TypeError, ValueError):
        raise PanelError("Expired days must be a number")
    if days < 1 or days > 3650:
        raise PanelError("Expired days must be between 1 and 3650")
    return days


def db_path(protocol):
    return DB_DIR / PROTOCOLS[protocol]["db"]


def read_db(protocol):
    records = {}
    path = db_path(protocol)
    if not path.exists():
        return records
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        parts = line.split()
        if len(parts) >= 3:
            records[parts[0]] = {"expires": parts[1], "secret": parts[2]}
    return records


def write_db(protocol, records):
    path = db_path(protocol)
    lines = []
    for username in sorted(records):
        record = records[username]
        lines.append(f"{username} {record['expires']} {record['secret']}")
    path.write_text(("\n".join(lines) + "\n") if lines else "", encoding="utf-8")


def append_db(protocol, username, expires, secret):
    records = read_db(protocol)
    records[username] = {"expires": expires, "secret": secret}
    write_db(protocol, records)


def delete_db_user(protocol, username):
    records = read_db(protocol)
    records.pop(username, None)
    write_db(protocol, records)


def renew_db_user(protocol, username, expires, secret):
    records = read_db(protocol)
    records[username] = {"expires": expires, "secret": secret}
    write_db(protocol, records)


def b64_json(data):
    raw = json.dumps(data, separators=(",", ":")).encode("utf-8")
    return base64.b64encode(raw).decode("ascii")


def b64_text(value):
    return base64.b64encode(value.encode("utf-8")).decode("ascii")


def make_links(protocol, username, secret, domain):
    if protocol == "vmess":
        tls = {
            "v": "2",
            "ps": username,
            "add": domain,
            "port": "443",
            "id": secret,
            "aid": "0",
            "net": "ws",
            "type": "none",
            "host": domain,
            "path": "/vmess",
            "tls": "tls",
            "sni": domain,
        }
        none = dict(tls, port="80", tls="none")
        none.pop("sni", None)
        grpc = dict(tls, net="grpc", type="gun", path="vmess-grpc", tls="tls", port="443")
        return [
            {"name": "TLS WS", "value": f"vmess://{b64_json(tls)}"},
            {"name": "None TLS WS", "value": f"vmess://{b64_json(none)}"},
            {"name": "TLS gRPC", "value": f"vmess://{b64_json(grpc)}"},
        ]
    if protocol == "vless":
        return [
            {
                "name": "TLS WS",
                "value": f"vless://{secret}@{domain}:443?encryption=none&security=tls&sni={domain}&type=ws&host={domain}&path=%2Fvless#{username}",
            },
            {
                "name": "None TLS WS",
                "value": f"vless://{secret}@{domain}:80?encryption=none&type=ws&host={domain}&path=%2Fvless#{username}",
            },
            {
                "name": "TLS gRPC",
                "value": f"vless://{secret}@{domain}:443?mode=gun&security=tls&encryption=none&type=grpc&serviceName=vless-grpc&sni={domain}#{username}",
            },
        ]
    if protocol == "trojan":
        return [
            {
                "name": "TLS WS",
                "value": f"trojan://{secret}@{domain}:443?path=%2Ftrojan-ws&security=tls&type=ws&host={domain}&sni={domain}#{username}",
            },
            {
                "name": "TLS gRPC",
                "value": f"trojan://{secret}@{domain}:443?mode=gun&security=tls&type=grpc&serviceName=trojan-grpc&sni={domain}#{username}",
            },
        ]
    if protocol == "ssws":
        encoded = b64_text(f"aes-128-gcm:{secret}")
        return [
            {
                "name": "TLS WS",
                "value": f"ss://{encoded}@{domain}:443?plugin=xray-plugin%3Bpath%3D%2Fss-ws%3Bhost%3D{domain}%3Btls#{username}",
            },
            {
                "name": "None TLS WS",
                "value": f"ss://{encoded}@{domain}:80?plugin=xray-plugin%3Bpath%3D%2Fss-ws%3Bhost%3D{domain}#{username}",
            },
            {
                "name": "TLS gRPC",
                "value": f"ss://{encoded}@{domain}:443?plugin=xray-plugin%3Bmode%3Dgun%3BserviceName%3Dss-grpc%3Bhost%3D{domain}%3Btls#{username}",
            },
        ]
    return []


def client_payload(protocol, username, secret):
    if protocol == "vmess":
        return {"id": secret, "alterId": 0, "email": username}
    if protocol == "vless":
        return {"id": secret, "email": username}
    if protocol == "trojan":
        return {"password": secret, "email": username}
    if protocol == "ssws":
        return {"password": secret, "method": "aes-128-gcm", "email": username}
    raise PanelError("Unsupported protocol")


def commit_config(config):
    backup = backup_config()
    try:
        atomic_write_json(CONFIG_PATH, config)
        run_checked([XRAY_BIN, "-test", "-config", str(CONFIG_PATH)])
        run_checked(["systemctl", "restart", "xray"])
        run_checked(["systemctl", "is-active", "--quiet", "xray"])
    except Exception:
        shutil.copy2(backup, CONFIG_PATH)
        subprocess.run(["systemctl", "restart", "xray"], capture_output=True)
        raise


def create_account(protocol, username, days):
    protocol = validate_protocol(protocol)
    username = validate_username(username)
    days = validate_days(days)
    config = load_config()
    if username in all_emails(config):
        raise PanelError("User already exists", HTTPStatus.CONFLICT)

    secret = str(uuid.uuid4())
    payload = client_payload(protocol, username, secret)
    for tag in PROTOCOLS[protocol]["tags"]:
        inbound_clients(config, tag).append(dict(payload))

    expires = date_from_days(days).isoformat()
    commit_config(config)
    append_db(protocol, username, expires, secret)

    domain = read_domain()
    log_event("account_create", f"Created {PROTOCOLS[protocol]['label']} user {username}", protocol=protocol, username=username, days=days)
    return {
        "protocol": protocol,
        "protocolLabel": PROTOCOLS[protocol]["label"],
        "username": username,
        "expires": expires,
        "secret": secret,
        "links": make_links(protocol, username, secret, domain),
    }


def delete_account(protocol, username):
    protocol = validate_protocol(protocol)
    username = validate_username(username)
    config = load_config()
    found = False
    for tag in PROTOCOLS[protocol]["tags"]:
        clients = inbound_clients(config, tag)
        before = len(clients)
        clients[:] = [client for client in clients if client.get("email") != username]
        found = found or len(clients) != before
    if not found:
        raise PanelError("User not found", HTTPStatus.NOT_FOUND)
    commit_config(config)
    delete_db_user(protocol, username)
    log_event("account_delete", f"Deleted {PROTOCOLS[protocol]['label']} user {username}", protocol=protocol, username=username)
    return {"deleted": True}


def renew_account(protocol, username, days):
    protocol = validate_protocol(protocol)
    username = validate_username(username)
    days = validate_days(days)
    config = load_config()
    client = get_client_from_config(config, protocol, username)
    if not client:
        raise PanelError("User not found", HTTPStatus.NOT_FOUND)

    records = read_db(protocol)
    current = parse_expiry(records.get(username, {}).get("expires"))
    base = current if current and current > today() else today()
    expires = (base + dt.timedelta(days=days)).isoformat()
    secret_key = PROTOCOLS[protocol]["secret_key"]
    secret = client.get(secret_key) or records.get(username, {}).get("secret", "")
    renew_db_user(protocol, username, expires, secret)
    log_event("account_renew", f"Renewed {PROTOCOLS[protocol]['label']} user {username} for {days} days", protocol=protocol, username=username, days=days)
    return {
        "protocol": protocol,
        "username": username,
        "expires": expires,
        "links": make_links(protocol, username, secret, read_domain()),
    }


def account_expiry_payload(expires):
    expiry = parse_expiry(expires)
    if not expiry:
        return {"daysLeft": None, "expired": False, "expiresSoon": False}
    days_left = (expiry - today()).days
    return {"daysLeft": days_left, "expired": days_left < 0, "expiresSoon": 0 <= days_left <= 3}


def list_accounts(config=None):
    config = config or load_config()
    domain = read_domain()
    by_key = {}
    dbs = {protocol: read_db(protocol) for protocol in PROTOCOLS}

    for inbound in config.get("inbounds", []):
        protocol = protocol_for_tag(inbound.get("tag"))
        if not protocol:
            continue
        secret_key = PROTOCOLS[protocol]["secret_key"]
        for client in inbound.get("settings", {}).get("clients", []) or []:
            username = client.get("email")
            secret = client.get(secret_key)
            if not username or not secret:
                continue
            key = (protocol, username)
            record = dbs[protocol].get(username, {})
            expires = record.get("expires", "")
            expiry_payload = account_expiry_payload(expires)
            by_key[key] = {
                "protocol": protocol,
                "protocolLabel": PROTOCOLS[protocol]["label"],
                "username": username,
                "expires": expires,
                "expired": expiry_payload["expired"],
                "expiresSoon": expiry_payload["expiresSoon"],
                "daysLeft": expiry_payload["daysLeft"],
                "secret": secret,
                "links": make_links(protocol, username, secret, domain),
            }

    return sorted(by_key.values(), key=lambda item: (item["protocol"], item["username"]))


def service_status(name):
    result = subprocess.run(["systemctl", "is-active", name], text=True, capture_output=True)
    return (result.stdout or "unknown").strip()


def count_by_protocol(accounts):
    counts = {protocol: 0 for protocol in PROTOCOLS}
    for account in accounts:
        counts[account["protocol"]] += 1
    return counts


def read_cpu_times():
    parts = read_text("/proc/stat").splitlines()[0].split()
    values = [int(value) for value in parts[1:]]
    idle = values[3] + (values[4] if len(values) > 4 else 0)
    total = sum(values)
    return idle, total


def cpu_usage():
    global CPU_SAMPLE
    try:
        idle, total = read_cpu_times()
    except Exception:
        return 0.0
    previous = CPU_SAMPLE
    CPU_SAMPLE = (idle, total)
    if not previous:
        return 0.0
    idle_delta = idle - previous[0]
    total_delta = total - previous[1]
    if total_delta <= 0:
        return 0.0
    return round(max(0.0, min(100.0, 100.0 * (1.0 - idle_delta / total_delta))), 1)


def memory_usage():
    values = {}
    for line in read_text("/proc/meminfo").splitlines():
        if ":" not in line:
            continue
        key, raw = line.split(":", 1)
        values[key] = int(raw.strip().split()[0]) * 1024
    total = values.get("MemTotal", 0)
    available = values.get("MemAvailable", 0)
    used = max(0, total - available)
    pct = round((used / total) * 100, 1) if total else 0.0
    return {"used": used, "total": total, "percent": pct}


def disk_usage():
    usage = shutil.disk_usage("/")
    pct = round((usage.used / usage.total) * 100, 1) if usage.total else 0.0
    return {"used": usage.used, "total": usage.total, "percent": pct}


def network_totals():
    rx = 0
    tx = 0
    for line in read_text("/proc/net/dev").splitlines()[2:]:
        if ":" not in line:
            continue
        name, raw = line.split(":", 1)
        if name.strip() == "lo":
            continue
        parts = raw.split()
        if len(parts) >= 16:
            rx += int(parts[0])
            tx += int(parts[8])
    return rx, tx


def network_usage():
    global NETWORK_SAMPLE
    try:
        rx, tx = network_totals()
    except Exception:
        return {"rx": 0, "tx": 0, "rxRate": 0, "txRate": 0}
    now = time.time()
    previous = NETWORK_SAMPLE
    NETWORK_SAMPLE = (now, rx, tx)
    rx_rate = tx_rate = 0
    if previous:
        elapsed = max(0.001, now - previous[0])
        rx_rate = max(0, int((rx - previous[1]) / elapsed))
        tx_rate = max(0, int((tx - previous[2]) / elapsed))
    return {"rx": rx, "tx": tx, "rxRate": rx_rate, "txRate": tx_rate}


def uptime_seconds():
    try:
        return int(float(read_text("/proc/uptime").split()[0]))
    except Exception:
        return 0


def os_pretty_name():
    data = {}
    for line in read_text("/etc/os-release").splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            data[key] = value.strip().strip('"')
    return data.get("PRETTY_NAME") or data.get("NAME") or "Linux"


def xray_access_log_path(config):
    configured = ((config or {}).get("log") or {}).get("access")
    return Path(os.environ.get("WEBPANEL_XRAY_ACCESS_LOG") or configured or DEFAULT_XRAY_ACCESS_LOG)


def tail_lines(path, limit):
    if limit <= 0:
        return []
    try:
        with Path(path).open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            position = handle.tell()
            blocks = []
            line_count = 0
            while position > 0 and line_count <= limit:
                read_size = min(8192, position)
                position -= read_size
                handle.seek(position)
                block = handle.read(read_size)
                blocks.append(block)
                line_count += block.count(b"\n")
    except OSError:
        return []
    data = b"".join(reversed(blocks))
    return data.decode("utf-8", errors="ignore").splitlines()[-limit:]


def access_log_time(line):
    match = ACCESS_TIME_RE.match(line)
    if not match:
        return None
    try:
        return dt.datetime.strptime(match.group(1), "%Y/%m/%d %H:%M:%S")
    except ValueError:
        return None


def client_host_from_token(token):
    if not token.startswith("tcp:"):
        return ""
    value = token[4:]
    if value.startswith("["):
        end = value.find("]")
        return value[1:end] if end > 0 else ""
    host, sep, port = value.rpartition(":")
    return host if sep and port.isdigit() else value


def is_loopback_host(host):
    if not host:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host in {"localhost", "::1"} or host.startswith("127.")


def parse_accepted_access_line(line):
    logged_at = access_log_time(line)
    if not logged_at:
        return None

    parts = line.split()
    if "accepted" not in parts:
        return None

    source = ""
    username = ""
    for index, part in enumerate(parts[:-1]):
        if part == "from":
            source = client_host_from_token(parts[index + 1])
        elif part == "email:":
            username = parts[index + 1]

    if not source or not username or is_loopback_host(source):
        return None
    return logged_at, username, source


def active_connections(accounts, config):
    known_users = {account["username"] for account in accounts if account.get("username")}
    if not known_users:
        return 0

    cutoff = dt.datetime.now() - dt.timedelta(seconds=max(1, ONLINE_WINDOW_SECONDS))
    connections = set()
    for line in tail_lines(xray_access_log_path(config), max(1, ONLINE_LOG_LINES)):
        parsed = parse_accepted_access_line(line)
        if not parsed:
            continue
        logged_at, username, source = parsed
        if logged_at >= cutoff and username in known_users:
            connections.add((username, source))
    return len(connections)


def server_metrics(accounts, config):
    return {
        "hostname": os.uname().nodename,
        "os": os_pretty_name(),
        "kernel": os.uname().release,
        "uptime": uptime_seconds(),
        "cpu": {"percent": cpu_usage()},
        "memory": memory_usage(),
        "disk": disk_usage(),
        "network": network_usage(),
        "activeConnections": active_connections(accounts, config),
    }


def status_payload():
    config = load_config()
    accounts = list_accounts(config)
    expired = sum(1 for account in accounts if account.get("expired"))
    soon = sum(1 for account in accounts if account.get("expiresSoon"))
    return {
        "domain": read_domain(),
        "services": {
            "xray": service_status("xray"),
            "nginx": service_status("nginx"),
            "webpanel": "active",
        },
        "counts": count_by_protocol(accounts),
        "totalUsers": len(accounts),
        "activeUsers": len(accounts) - expired,
        "expiredUsers": expired,
        "soonExpiring": soon,
        "serverTime": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "metrics": server_metrics(accounts, config),
        "backups": list_backups(limit=5),
    }


def log_event(kind, message, **details):
    entry = {
        "time": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "kind": kind,
        "message": message,
        "details": details,
    }
    try:
        ACTIVITY_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with ACTIVITY_LOG_PATH.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, separators=(",", ":")) + "\n")
    except OSError:
        pass


def read_activity(limit=80):
    try:
        limit = max(1, min(int(limit), 500))
    except (TypeError, ValueError):
        limit = 80
    if not ACTIVITY_LOG_PATH.exists():
        return []
    lines = ACTIVITY_LOG_PATH.read_text(encoding="utf-8", errors="ignore").splitlines()[-limit:]
    entries = []
    for line in reversed(lines):
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return entries


def verify_password(supplied):
    supplied = str(supplied or "")
    if PASSWORD_HASH:
        try:
            scheme, iterations, salt, expected = PASSWORD_HASH.split("$", 3)
            if scheme != "pbkdf2_sha256":
                return False
            digest = hashlib.pbkdf2_hmac("sha256", supplied.encode("utf-8"), salt.encode("utf-8"), int(iterations))
            return hmac.compare_digest(base64.b64encode(digest).decode("ascii"), expected)
        except Exception:
            return False
    return hmac.compare_digest(supplied, PASSWORD)


def hotp(secret, counter):
    normalized = re.sub(r"\s+", "", secret or "").upper()
    padding = "=" * ((8 - len(normalized) % 8) % 8)
    key = base64.b32decode((normalized + padding).encode("ascii"), casefold=True)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return f"{code % 1000000:06d}"


def verify_totp(code):
    if not TOTP_SECRET:
        return True
    supplied = re.sub(r"\s+", "", str(code or ""))
    if not re.fullmatch(r"\d{6}", supplied):
        return False
    counter = int(time.time() // 30)
    try:
        return any(hmac.compare_digest(supplied, hotp(TOTP_SECRET, counter + offset)) for offset in (-1, 0, 1))
    except Exception:
        return False


def password_hash(password):
    salt = secrets.token_urlsafe(18)
    iterations = 260000
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), iterations)
    return f"pbkdf2_sha256${iterations}${salt}${base64.b64encode(digest).decode('ascii')}"


def validate_new_password(password):
    password = str(password or "")
    if len(password) < 12:
        raise PanelError("New password must be at least 12 characters")
    if not re.search(r"[A-Z]", password) or not re.search(r"[a-z]", password) or not re.search(r"[0-9]", password):
        raise PanelError("New password must include uppercase, lowercase, and a number")
    if password == PASSWORD:
        raise PanelError("New password must be different from the temporary password")
    return password


def parse_env_file():
    values = {}
    if not ENV_FILE.exists():
        return values
    for line in ENV_FILE.read_text(encoding="utf-8", errors="ignore").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        values[key] = value.strip().strip('"').strip("'")
    return values


def write_env_values(values):
    ordered = [
        "WEBPANEL_USERNAME",
        "WEBPANEL_PASSWORD_HASH",
        "WEBPANEL_PASSWORD",
        "WEBPANEL_FORCE_PASSWORD_CHANGE",
        "WEBPANEL_SECRET",
        "WEBPANEL_HOST",
        "WEBPANEL_PORT",
        "WEBPANEL_COOKIE_PATH",
        "WEBPANEL_COOKIE_SECURE",
        "WEBPANEL_TOTP_SECRET",
    ]
    lines = []
    emitted = set()
    for key in ordered:
        if key in values and values[key] != "":
            lines.append(f"{key}={shlex.quote(str(values[key]))}")
            emitted.add(key)
    for key in sorted(values):
        if key not in emitted and values[key] != "":
            lines.append(f"{key}={shlex.quote(str(values[key]))}")
    ENV_FILE.parent.mkdir(parents=True, exist_ok=True)
    ENV_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    ENV_FILE.chmod(0o600)


def change_panel_password(current_password, new_password):
    if not verify_password(current_password):
        raise PanelError("Current password is incorrect", HTTPStatus.UNAUTHORIZED)
    new_password = validate_new_password(new_password)
    previous_env = ENV_FILE.read_text(encoding="utf-8", errors="ignore") if ENV_FILE.exists() else None
    values = parse_env_file()
    values["WEBPANEL_USERNAME"] = values.get("WEBPANEL_USERNAME", USERNAME)
    values["WEBPANEL_PASSWORD_HASH"] = password_hash(new_password)
    values.pop("WEBPANEL_PASSWORD", None)
    values["WEBPANEL_FORCE_PASSWORD_CHANGE"] = "0"
    values["WEBPANEL_SECRET"] = values.get("WEBPANEL_SECRET") or secrets.token_hex(24)
    write_env_values(values)
    log_event("password_change", "Admin password changed")
    try:
        run_checked(["systemctl", "restart", "autoscript-webpanel"])
    except Exception:
        if previous_env is None:
            try:
                ENV_FILE.unlink()
            except FileNotFoundError:
                pass
        else:
            ENV_FILE.write_text(previous_env, encoding="utf-8")
            ENV_FILE.chmod(0o600)
        raise
    return {"changed": True, "restart": True}


def login_blocked(ip):
    failures = [ts for ts in LOGIN_FAILURES.get(ip, []) if now_utc() - ts < LOGIN_RATE_LIMIT_WINDOW]
    LOGIN_FAILURES[ip] = failures
    return len(failures) >= LOGIN_RATE_LIMIT_MAX


def record_login_failure(ip):
    failures = [ts for ts in LOGIN_FAILURES.get(ip, []) if now_utc() - ts < LOGIN_RATE_LIMIT_WINDOW]
    failures.append(now_utc())
    LOGIN_FAILURES[ip] = failures


def clear_login_failures(ip):
    LOGIN_FAILURES.pop(ip, None)


def sign_session(username, expires, nonce):
    message = f"{username}|{expires}|{nonce}".encode("utf-8")
    return hmac.new(SECRET.encode("utf-8"), message, hashlib.sha256).hexdigest()


def make_session(username):
    expires = now_utc() + SESSION_TTL_SECONDS
    nonce = secrets.token_urlsafe(12)
    signature = sign_session(username, expires, nonce)
    raw = f"{username}|{expires}|{nonce}|{signature}".encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii")


def decode_session(value):
    if not value:
        return None
    try:
        raw = base64.urlsafe_b64decode(value.encode("ascii")).decode("utf-8")
        username, expires_text, nonce, signature = raw.split("|", 3)
        expires = int(expires_text)
    except Exception:
        return None
    if username != USERNAME or expires < now_utc():
        return None
    expected = sign_session(username, expires, nonce)
    if not hmac.compare_digest(signature, expected):
        return None
    return {"username": username, "expires": expires, "nonce": nonce, "raw": value}


def verify_session(value):
    return decode_session(value) is not None


def csrf_token(session_value):
    return hmac.new(SECRET.encode("utf-8"), f"csrf|{session_value}".encode("utf-8"), hashlib.sha256).hexdigest()


def qr_svg(value):
    value = str(value or "")
    if not value or len(value) > 4096:
        raise PanelError("QR value must be between 1 and 4096 characters")
    result = subprocess.run(["qrencode", "-t", "SVG", "-o", "-", value], text=True, capture_output=True)
    if result.returncode != 0:
        raise PanelError((result.stderr or "QR generation failed").strip(), HTTPStatus.INTERNAL_SERVER_ERROR)
    return result.stdout


def backup_files():
    paths = [(CONFIG_PATH, "config.json")]
    for protocol, meta in PROTOCOLS.items():
        path = db_path(protocol)
        if path.exists():
            paths.append((path, meta["db"]))
    return paths


def prune_backups():
    backups = sorted(BACKUP_DIR.glob("webpanel-*.tar.gz"), key=lambda path: path.stat().st_mtime, reverse=True)
    for backup in backups[BACKUP_KEEP:]:
        try:
            backup.unlink()
        except OSError:
            pass


def create_panel_backup(reason="manual"):
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    path = BACKUP_DIR / f"webpanel-{stamp}.tar.gz"
    tmp_path = path.with_suffix(".tmp")
    metadata = {
        "createdAt": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "reason": reason,
        "domain": read_domain(),
        "config": str(CONFIG_PATH),
    }
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=False) as handle:
        json.dump(metadata, handle, indent=2)
        handle.write("\n")
        metadata_path = handle.name
    try:
        with tarfile.open(tmp_path, "w:gz") as archive:
            for src, name in backup_files():
                archive.add(src, arcname=name)
            archive.add(metadata_path, arcname="metadata.json")
        os.replace(tmp_path, path)
    finally:
        try:
            os.unlink(metadata_path)
        except OSError:
            pass
        try:
            tmp_path.unlink()
        except OSError:
            pass
    prune_backups()
    log_event("backup_create", f"Created backup {path.name}", backup=path.name, reason=reason)
    return backup_info(path)


def managed_restore_files():
    files = [(CONFIG_PATH, "config.json")]
    for protocol, meta in PROTOCOLS.items():
        files.append((db_path(protocol), meta["db"]))
    return files


def snapshot_managed_files(target):
    target.mkdir(parents=True, exist_ok=True)
    manifest = {}
    for source, name in managed_restore_files():
        exists = source.exists()
        manifest[name] = exists
        if exists:
            shutil.copy2(source, target / name)
    return manifest


def restore_managed_snapshot(source_dir, manifest):
    for destination, name in managed_restore_files():
        snapshot = source_dir / name
        if manifest.get(name):
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(snapshot, destination)
        else:
            try:
                destination.unlink()
            except FileNotFoundError:
                pass


def backup_info(path):
    stat = path.stat()
    return {
        "name": path.name,
        "size": stat.st_size,
        "createdAt": dt.datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
    }


def list_backups(limit=20):
    if not BACKUP_DIR.exists():
        return []
    backups = sorted(BACKUP_DIR.glob("webpanel-*.tar.gz"), key=lambda path: path.stat().st_mtime, reverse=True)
    return [backup_info(path) for path in backups[:limit]]


def safe_backup_path(name):
    name = Path(str(name or "")).name
    if not SAFE_BACKUP_RE.fullmatch(name):
        raise PanelError("Invalid backup name")
    path = BACKUP_DIR / name
    if not path.exists():
        raise PanelError("Backup not found", HTTPStatus.NOT_FOUND)
    return path


def safe_extract_backup(path, target):
    allowed = {"config.json", "metadata.json", *(meta["db"] for meta in PROTOCOLS.values())}
    with tarfile.open(path, "r:gz") as archive:
        for member in archive.getmembers():
            member_name = Path(member.name).name
            if member.name.startswith("/") or ".." in Path(member.name).parts or member_name not in allowed:
                raise PanelError("Backup archive contains unsafe paths")
            if member.isfile():
                member.name = member_name
                archive.extract(member, target)


def restore_panel_backup(name):
    path = safe_backup_path(name)
    create_panel_backup("pre-restore")
    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir)
        snapshot_dir = tmp_path / "current"
        snapshot = snapshot_managed_files(snapshot_dir)
        safe_extract_backup(path, tmp_path)
        restored_config = tmp_path / "config.json"
        if not restored_config.exists():
            raise PanelError("Backup is missing config.json")
        load_config(restored_config)
        run_checked([XRAY_BIN, "-test", "-config", str(restored_config)])
        try:
            shutil.copy2(restored_config, CONFIG_PATH)
            for protocol, meta in PROTOCOLS.items():
                restored_db = tmp_path / meta["db"]
                if restored_db.exists():
                    shutil.copy2(restored_db, db_path(protocol))
            run_checked(["systemctl", "restart", "xray"])
            run_checked(["systemctl", "is-active", "--quiet", "xray"])
        except Exception:
            restore_managed_snapshot(snapshot_dir, snapshot)
            subprocess.run(["systemctl", "restart", "xray"], capture_output=True)
            raise
    log_event("backup_restore", f"Restored backup {path.name}", backup=path.name)
    return {"restored": True, "backup": path.name}


class PanelHandler(SimpleHTTPRequestHandler):
    server_version = "AutoscriptWebPanel/1.1"

    def translate_path(self, path):
        request_path = unquote(urlparse(path).path)
        if request_path == "/":
            return str(STATIC_DIR / "index.html")
        static_root = STATIC_DIR.resolve()
        candidate = (static_root / request_path.lstrip("/")).resolve()
        try:
            candidate.relative_to(static_root)
        except ValueError:
            return str(static_root / ".not-found")
        return str(candidate)

    def log_message(self, fmt, *args):
        print("%s - - [%s] %s" % (self.client_address[0], self.log_date_time_string(), fmt % args))

    def client_ip(self):
        real_ip = valid_remote_addr(self.headers.get("X-Real-IP", ""))
        if real_ip:
            return real_ip
        forwarded = self.headers.get("X-Forwarded-For", "").split(",")[0]
        forwarded_ip = valid_remote_addr(forwarded)
        return forwarded_ip or self.client_address[0]

    def session_cookie_value(self):
        cookie = http.cookies.SimpleCookie(self.headers.get("Cookie", ""))
        morsel = cookie.get(COOKIE_NAME)
        return morsel.value if morsel else ""

    def session(self):
        return decode_session(self.session_cookie_value())

    def is_authenticated(self):
        return self.session() is not None

    def read_json(self):
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except json.JSONDecodeError:
            raise PanelError("Invalid JSON body")

    def send_json(self, payload, status=HTTPStatus.OK, cookies=None):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for cookie in cookies or []:
            self.send_header("Set-Cookie", cookie.OutputString())
        self.end_headers()
        self.wfile.write(body)

    def send_error_json(self, error):
        if isinstance(error, PanelError):
            self.send_json({"error": error.message}, error.status)
        else:
            self.send_json({"error": "Internal server error"}, HTTPStatus.INTERNAL_SERVER_ERROR)
            log_event("server_error", "Internal server error", error=str(error))
            raise error

    def require_auth(self):
        session = self.session()
        if not session:
            raise PanelError("Authentication required", HTTPStatus.UNAUTHORIZED)
        return session

    def require_csrf(self, session):
        supplied = self.headers.get("X-CSRF-Token", "")
        expected = csrf_token(session["raw"])
        if not hmac.compare_digest(supplied, expected):
            raise PanelError("Invalid CSRF token", HTTPStatus.FORBIDDEN)

    def session_payload(self):
        session = self.session()
        payload = {"authenticated": bool(session), "username": USERNAME, "totpEnabled": bool(TOTP_SECRET), "mustChangePassword": bool(session and FORCE_PASSWORD_CHANGE)}
        if session:
            payload["csrfToken"] = csrf_token(session["raw"])
            payload["expiresAt"] = session["expires"]
        return payload

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/api/session":
            return self.send_json(self.session_payload())
        if parsed.path.startswith("/api/"):
            try:
                self.require_auth()
                if parsed.path == "/api/status":
                    return self.send_json(status_payload())
                if FORCE_PASSWORD_CHANGE:
                    raise PanelError("Password change required", HTTPStatus.FORBIDDEN)
                if parsed.path == "/api/accounts":
                    return self.send_json({"accounts": list_accounts()})
                if parsed.path == "/api/activity":
                    params = parse_qs(parsed.query)
                    return self.send_json({"activity": read_activity(params.get("limit", [80])[0])})
                if parsed.path == "/api/backups":
                    return self.send_json({"backups": list_backups()})
                raise PanelError("Not found", HTTPStatus.NOT_FOUND)
            except Exception as exc:
                return self.send_error_json(exc)
        return super().do_GET()

    def do_POST(self):
        parsed = urlparse(self.path)
        try:
            if parsed.path == "/api/login":
                ip = self.client_ip()
                if login_blocked(ip):
                    log_event("login_blocked", f"Blocked login attempt from {ip}", ip=ip)
                    raise PanelError("Too many failed logins. Try again later.", HTTPStatus.TOO_MANY_REQUESTS)
                body = self.read_json()
                supplied_user = str(body.get("username", ""))
                supplied_password = str(body.get("password", ""))
                supplied_totp = str(body.get("totp", ""))
                if not hmac.compare_digest(supplied_user, USERNAME) or not verify_password(supplied_password) or not verify_totp(supplied_totp):
                    record_login_failure(ip)
                    log_event("login_failed", f"Failed login from {ip}", ip=ip, username=supplied_user)
                    raise PanelError("Invalid login", HTTPStatus.UNAUTHORIZED)
                clear_login_failures(ip)
                session_value = make_session(USERNAME)
                cookie = http.cookies.SimpleCookie()
                cookie[COOKIE_NAME] = session_value
                cookie[COOKIE_NAME]["httponly"] = True
                cookie[COOKIE_NAME]["samesite"] = "Lax"
                cookie[COOKIE_NAME]["path"] = COOKIE_PATH
                cookie[COOKIE_NAME]["max-age"] = str(SESSION_TTL_SECONDS)
                if COOKIE_SECURE:
                    cookie[COOKIE_NAME]["secure"] = True
                log_event("login_success", f"Login from {ip}", ip=ip, username=USERNAME)
                return self.send_json({"authenticated": True, "csrfToken": csrf_token(session_value), "mustChangePassword": FORCE_PASSWORD_CHANGE}, cookies=[cookie[COOKIE_NAME]])

            if parsed.path == "/api/logout":
                cookie = http.cookies.SimpleCookie()
                cookie[COOKIE_NAME] = ""
                cookie[COOKIE_NAME]["path"] = COOKIE_PATH
                cookie[COOKIE_NAME]["max-age"] = "0"
                log_event("logout", "Panel logout", ip=self.client_ip())
                return self.send_json({"authenticated": False}, cookies=[cookie[COOKIE_NAME]])

            session = self.require_auth()
            self.require_csrf(session)
            body = self.read_json()
            if parsed.path == "/api/password":
                return self.send_json(change_panel_password(body.get("currentPassword"), body.get("newPassword")))
            if FORCE_PASSWORD_CHANGE:
                raise PanelError("Password change required", HTTPStatus.FORBIDDEN)
            if parsed.path == "/api/accounts":
                account = create_account(body.get("protocol"), body.get("username"), body.get("days"))
                return self.send_json({"account": account}, HTTPStatus.CREATED)
            if parsed.path == "/api/accounts/renew":
                account = renew_account(body.get("protocol"), body.get("username"), body.get("days"))
                return self.send_json({"account": account})
            if parsed.path == "/api/qr":
                return self.send_json({"svg": qr_svg(body.get("value", ""))})
            if parsed.path == "/api/backups":
                action = str(body.get("action", "create"))
                if action == "create":
                    return self.send_json({"backup": create_panel_backup("manual")}, HTTPStatus.CREATED)
                if action == "restore":
                    return self.send_json(restore_panel_backup(body.get("name")))
                raise PanelError("Unsupported backup action")
            raise PanelError("Not found", HTTPStatus.NOT_FOUND)
        except Exception as exc:
            return self.send_error_json(exc)

    def do_DELETE(self):
        parsed = urlparse(self.path)
        try:
            session = self.require_auth()
            self.require_csrf(session)
            if FORCE_PASSWORD_CHANGE:
                raise PanelError("Password change required", HTTPStatus.FORBIDDEN)
            if parsed.path != "/api/accounts":
                raise PanelError("Not found", HTTPStatus.NOT_FOUND)
            params = parse_qs(parsed.query)
            result = delete_account(params.get("protocol", [""])[0], params.get("username", [""])[0])
            return self.send_json(result)
        except Exception as exc:
            return self.send_error_json(exc)


def main():
    if not (PASSWORD or PASSWORD_HASH):
        raise SystemExit("WEBPANEL_PASSWORD or WEBPANEL_PASSWORD_HASH must be set before starting the panel")
    if not SECRET:
        raise SystemExit("WEBPANEL_SECRET must be set before starting the panel")
    server = ThreadingHTTPServer((LISTEN_HOST, LISTEN_PORT), PanelHandler)
    print(f"AutoscriptXRAY WebPanel listening on http://{LISTEN_HOST}:{LISTEN_PORT}")
    server.serve_forever()


if __name__ == "__main__":
    main()
