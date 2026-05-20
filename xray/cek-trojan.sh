#!/bin/bash

clear

BLUE='\033[0;34m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m'

LOG="/var/log/xray/access.log"
CONFIG="/etc/xray/config.json"
TAG_PREFIX="trojan-"
TITLE="CEK LOGIN TROJAN USER"
MENU_CMD="m-trojan"

echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo -e "\E[44;1;39m            ${TITLE}            \E[0m"
echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo ""

if [[ ! -f "$CONFIG" ]]; then
    echo -e "${RED}Config Xray tidak ditemukan: $CONFIG${NC}"
    echo ""
    read -n 1 -s -r -p "Tekan apa saja untuk kembali ke menu..."
    $MENU_CMD
fi

if [[ ! -f "$LOG" ]]; then
    echo -e "${RED}Log Xray tidak ditemukan: $LOG${NC}"
    echo ""
    read -n 1 -s -r -p "Tekan apa saja untuk kembali ke menu..."
    $MENU_CMD
fi

users=$(jq -r --arg prefix "$TAG_PREFIX" '
  .inbounds[]
  | select((.tag // "") | startswith($prefix))
  | .settings.clients[]?.email
' "$CONFIG" | sort -u)

if [[ -z "$users" ]]; then
    echo -e "${YELLOW}Tidak ada user Trojan di config.${NC}"
    echo ""
    read -n 1 -s -r -p "Tekan apa saja untuk kembali ke menu..."
    $MENU_CMD
fi

pairs=$(tail -n 1000 "$LOG" | awk -v prefix="$TAG_PREFIX" '
  $5 == "accepted" && $7 ~ "^\\[" prefix {
    ip = ""
    user = ""

    if ($3 == "from") {
      ip = $4
      sub(/^tcp:/, "", ip)
      sub(/:[0-9]+$/, "", ip)
    }

    for (i = 1; i < NF; i++) {
      if ($i == "email:") {
        user = $(i + 1)
      }
    }

    if (ip != "" && user != "" && ip != "127.0.0.1") {
      print user, ip
    }
  }
' | sort -u)

printf "%-15s %-18s\n" "USERNAME" "IP CLIENT"
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"

found=0
while IFS= read -r user; do
    [[ -z "$user" ]] && continue

    while IFS= read -r ip; do
        [[ -z "$ip" ]] && continue
        printf "${GREEN}%-15s${NC} %-18s\n" "$user" "$ip"
        found=1
    done < <(printf '%s\n' "$pairs" | awk -v user="$user" '$1 == user {print $2}' | sort -u)
done <<< "$users"

if [[ "$found" -eq 0 ]]; then
    echo -e "${YELLOW}Tidak ada user Trojan yang terdeteksi login di 1000 log terakhir.${NC}"
fi

echo ""
echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"

read -n 1 -s -r -p "Tekan apa saja untuk kembali ke menu..."

$MENU_CMD
