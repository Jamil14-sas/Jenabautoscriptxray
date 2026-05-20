#!/bin/bash
# Change DNS resolver - by znand-dev

CYAN='\e[1;36m'
GREEN='\e[1;32m'
YELLOW='\e[1;33m'
RED='\e[1;31m'
NC='\e[0m'

RESOLVED_CONF="/etc/systemd/resolved.conf"
BACKUP_DIR="/root/backup-autoscript"

pause_back() {
  echo -e "${CYAN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
  read -n1 -r -p "Tekan enter untuk kembali ke menu tools..."
  tools-menu
  exit 0
}

valid_dns() {
  local dns="$1"

  [[ "$dns" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]] || return 1

  IFS='.' read -r o1 o2 o3 o4 <<< "$dns"
  for octet in "$o1" "$o2" "$o3" "$o4"; do
    [[ "$octet" =~ ^[0-9]+$ ]] || return 1
    ((10#$octet >= 0 && 10#$octet <= 255)) || return 1
  done
}

set_resolved_dns() {
  local primary="$1"
  local secondary="$2"
  local dns_line="$primary"

  [[ -n "$secondary" ]] && dns_line="$dns_line $secondary"

  mkdir -p "$BACKUP_DIR"
  [[ -f "$RESOLVED_CONF" ]] && cp -f "$RESOLVED_CONF" "$BACKUP_DIR/resolved.conf.bak"

  if grep -q '^#\?DNS=' "$RESOLVED_CONF" 2>/dev/null; then
    sed -i "s|^#\?DNS=.*|DNS=$dns_line|" "$RESOLVED_CONF"
  else
    printf '\nDNS=%s\n' "$dns_line" >> "$RESOLVED_CONF"
  fi

  if grep -q '^#\?FallbackDNS=' "$RESOLVED_CONF" 2>/dev/null; then
    sed -i "s|^#\?FallbackDNS=.*|FallbackDNS=$dns_line|" "$RESOLVED_CONF"
  else
    printf 'FallbackDNS=%s\n' "$dns_line" >> "$RESOLVED_CONF"
  fi

  systemctl restart systemd-resolved 2>/dev/null || systemctl restart systemd-resolved.service 2>/dev/null

  if [[ -L /etc/resolv.conf ]]; then
    ln -sf /run/systemd/resolve/stub-resolv.conf /etc/resolv.conf 2>/dev/null || true
  fi
}

set_resolv_conf_dns() {
  local primary="$1"
  local secondary="$2"

  mkdir -p "$BACKUP_DIR"
  [[ -f /etc/resolv.conf ]] && cp -f /etc/resolv.conf "$BACKUP_DIR/resolv.conf.bak"

  {
    echo "nameserver $primary"
    [[ -n "$secondary" ]] && echo "nameserver $secondary"
  } > /etc/resolv.conf
}

clear
echo -e "${CYAN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo -e "${YELLOW}              GANTI DNS SERVER              ${NC}"
echo -e "${CYAN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo -e "${GREEN}[1]${NC} Cloudflare    1.1.1.1 / 1.0.0.1"
echo -e "${GREEN}[2]${NC} Google        8.8.8.8 / 8.8.4.4"
echo -e "${GREEN}[3]${NC} Quad9         9.9.9.9 / 149.112.112.112"
echo -e "${GREEN}[4]${NC} Custom DNS"
echo -e "${GREEN}[x]${NC} Kembali ke menu tools"
echo -e "${CYAN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
read -rp "Pilih opsi: " opt

case "$opt" in
1)
  primary="1.1.1.1"
  secondary="1.0.0.1"
  ;;
2)
  primary="8.8.8.8"
  secondary="8.8.4.4"
  ;;
3)
  primary="9.9.9.9"
  secondary="149.112.112.112"
  ;;
4)
  read -rp "Masukkan DNS utama: " primary
  read -rp "Masukkan DNS kedua (optional): " secondary
  ;;
x)
  tools-menu
  exit 0
  ;;
*)
  echo -e "${RED}Pilihan salah!${NC}"
  sleep 1
  bash "$0"
  ;;
esac

if ! valid_dns "$primary"; then
  echo -e "${RED}DNS utama tidak valid!${NC}"
  pause_back
fi

if [[ -n "$secondary" ]] && ! valid_dns "$secondary"; then
  echo -e "${RED}DNS kedua tidak valid!${NC}"
  pause_back
fi

echo -e "${CYAN}Mengubah DNS...${NC}"

if command -v systemctl >/dev/null 2>&1 && systemctl list-unit-files systemd-resolved.service >/dev/null 2>&1; then
  set_resolved_dns "$primary" "$secondary"
else
  set_resolv_conf_dns "$primary" "$secondary"
fi

echo -e "${GREEN}DNS berhasil diganti!${NC}"
echo -e "DNS utama : ${CYAN}$primary${NC}"
[[ -n "$secondary" ]] && echo -e "DNS kedua : ${CYAN}$secondary${NC}"

pause_back
