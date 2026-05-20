#!/bin/bash
# ==========================================
# JENABVPN XRAY PANEL
# ==========================================

# ================= COLOR =================

RED='\033[1;31m'
GREEN='\033[1;32m'
YELLOW='\033[1;33m'
BLUE='\033[1;34m'
CYAN='\033[1;36m'
WHITE='\033[1;37m'
NC='\033[0m'

CONFIG="/etc/xray/config.json"
LOG="/var/log/xray/access.log"

# ================= ANIMATION =================

loading() {
    local text="$1"

    echo -ne "${CYAN}➜ ${text}${NC}"

    for i in {1..3}; do
        echo -ne "."
        sleep 0.35
    done

    echo ""
}

setup_webpanel() {
    local installer="/etc/autoscriptvpn/webpanel/install-webpanel.sh"

    if [[ ! -f "$installer" ]]; then
        echo -e "${RED}❌ Installer webpanel tidak ditemukan: ${installer}${NC}"
        echo -e "${YELLOW}Jalankan setup ulang atau salin folder webpanel ke /etc/autoscriptvpn/webpanel.${NC}"
        read -n 1 -s -r -p "Tekan apa saja untuk kembali ke menu..."
        exec "$0"
    fi

    bash "$installer"
    echo ""
    read -n 1 -s -r -p "Tekan apa saja untuk kembali ke menu..."
    exec "$0"
}

online_xray_users() {
    local cutoff
    local window_minutes="${ONLINE_WINDOW_MINUTES:-5}"

    if [[ ! -f "$LOG" || ! -f "$CONFIG" ]]; then
        echo 0
        return
    fi

    cutoff=$(date -d "${window_minutes} minutes ago" "+%Y/%m/%d %H:%M:%S" 2>/dev/null) || {
        echo 0
        return
    }

    awk -v cutoff="$cutoff" '
      NR == FNR {
        if ($0 != "") known[$0] = 1
        next
      }

      substr($0, 1, 19) < cutoff { next }
      $3 != "from" || $5 != "accepted" { next }
      $4 ~ /^tcp:127[.]/ || $4 ~ /^tcp:\[?::1\]?:/ { next }

      {
        for (i = 1; i < NF; i++) {
          if ($i == "email:" && ((i + 1) <= NF) && ($(i + 1) in known)) {
            users[$(i + 1)] = 1
          }
        }
      }

      END {
        for (user in users) total++
        print total + 0
      }
    ' <(jq -r '.inbounds[]?.settings.clients[]?.email // empty' "$CONFIG" 2>/dev/null) \
      <(tail -n 5000 "$LOG" 2>/dev/null)
}

type_text() {
    local text="$1"
    local delay="${2:-0.02}"

    while IFS= read -r -n1 char; do
        printf "%b" "$char"
        sleep "$delay"
    done <<< "$text"

    echo ""
}

# ================= SYSTEM INFO =================

IP=$(curl -s ipv4.icanhazip.com)
DOMAIN=$(cat /etc/xray/domain 2>/dev/null || echo "N/A")

ISP=$(curl -s ipinfo.io/org | cut -d " " -f2-)

UPTIME=$(uptime -p | sed 's/up //')
TIME=$(date "+%d-%m-%Y %H:%M:%S")

OS=$(grep PRETTY_NAME /etc/os-release | cut -d= -f2 | tr -d '"')

CPU=$(top -bn1 | grep "Cpu(s)" | awk '{print $2+$4"%"}')

RAM=$(free -m | awk 'NR==2{printf "%sMB / %sMB",$3,$2}')

DISK=$(df -h / | awk 'NR==2{print $3 "/" $2}')

# ================= NETWORK ===============
IFACE=$(ip route get 1.1.1.1 2>/dev/null | awk '{print $5; exit}')

MONTH_NAME=$(date +"%Y-%m")

TODAY="0 B"
YESTERDAY="0 B"
MONTH="0 B"
TOTAL_BW="0 B"

if command -v vnstat >/dev/null 2>&1 && [[ -n "$IFACE" ]]; then
    TODAY=$(vnstat -i "$IFACE" | awk '/today/ {print $8" "$9}')

    YESTERDAY=$(vnstat -i "$IFACE" | awk '/yesterday/ {print $8" "$9}')

    MONTH=$(vnstat -i "$IFACE" | awk -v m="$MONTH_NAME" '
    $1 ~ m {print $8" "$9}
    ')

    TOTAL_BW=$(vnstat --oneline | cut -d\; -f15)
fi

[[ -z "$TODAY" ]] && TODAY="0 B"
[[ -z "$YESTERDAY" ]] && YESTERDAY="0 B"
[[ -z "$MONTH" ]] && MONTH="0 B"
[[ -z "$TOTAL_BW" ]] && TOTAL_BW="0 B"
# ================= STATUS =================

XRAY=$(systemctl is-active xray)

if [[ $XRAY == "active" ]]; then
    XRAY="${GREEN}🟢 ONLINE${NC}"
else
    XRAY="${RED}🔴 OFFLINE${NC}"
fi

NGINX=$(systemctl is-active nginx)

if [[ $NGINX == "active" ]]; then
    NGINX="${GREEN}🟢 ONLINE${NC}"
else
    NGINX="${RED}🔴 OFFLINE${NC}"
fi

WG=$(systemctl is-active wg-quick@wg0)

if [[ $WG == "active" ]]; then
    WG="${GREEN}🟢 ONLINE${NC}"
else
    WG="${RED}🔴 OFFLINE${NC}"
fi

ZIVPN=$(systemctl is-active zivpn)

if [[ $ZIVPN == "active" ]]; then
    ZIVPN="${GREEN}🟢 ONLINE${NC}"
else
    ZIVPN="${RED}🔴 OFFLINE${NC}"
fi

# ================= USER COUNT =================

VMESS=$(jq '[.inbounds[] | select(.tag=="vmess-ws-tls").settings.clients[]] | length' $CONFIG 2>/dev/null)

VLESS=$(jq '[.inbounds[] | select(.tag=="vless-ws-tls").settings.clients[]] | length' $CONFIG 2>/dev/null)

TROJAN=$(jq '[.inbounds[] | select(.tag=="trojan-ws-tls").settings.clients[]] | length' $CONFIG 2>/dev/null)

SSWS=$(jq '[.inbounds[] | select(.tag=="ssws-ws-tls").settings.clients[]] | length' $CONFIG 2>/dev/null)

ZIVPN_USER=$(grep -vc '^$' /etc/zivpn/users.db 2>/dev/null)

TOTAL=$((VMESS + VLESS + TROJAN + SSWS + ZIVPN_USER))

ONLINE=$(online_xray_users)

# ===== INIT =====

clear

echo ""
type_text $'\033[1;31m⚡ Loading JENABVPN XRAY PANEL ⚡\033[0m' 0.03
sleep 0.5

loading "Loading System Modules"
loading "Checking NGINX Service"
loading "Checking XRAY Service"
loading "Checking WireGuard Service"
loading "Checking UDP Tunnel"
loading "Reading Traffic Database"

echo ""
echo -e "${GREEN}✔ System Ready!${NC}"

sleep 1
clear

# ================= HEADER =================

echo -e "${CYAN}┏━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓${NC}"
echo -e "${CYAN}┃${WHITE}          ⚡ JENABVPN XRAY PANEL ⚡          ${CYAN}┃${NC}"
echo -e "${CYAN}┗━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┛${NC}"

# ================= SYSTEM INFO =================

echo -e "${YELLOW}┌──────────────── SYSTEM INFO ────────────────┐${NC}"

printf " ${WHITE}IP VPS      ${NC}: %-25s\n" "$IP"
printf " ${WHITE}DOMAIN      ${NC}: %-25s\n" "$DOMAIN"
printf " ${WHITE}ISP         ${NC}: %-25s\n" "$ISP"
printf " ${WHITE}OS          ${NC}: %-25s\n" "$OS"
printf " ${WHITE}UPTIME      ${NC}: %-25s\n" "$UPTIME"
printf " ${WHITE}CPU USAGE   ${NC}: %-25s\n" "$CPU"
printf " ${WHITE}RAM USAGE   ${NC}: %-25s\n" "$RAM"
printf " ${WHITE}DISK USAGE  ${NC}: %-25s\n" "$DISK"
printf " ${WHITE}SERVER TIME ${NC}: %-25s\n" "$TIME"

echo -e "${YELLOW}└─────────────────────────────────────────────┘${NC}"

# ================= BANDWIDTH =================

echo -e "${CYAN}┌──────────────── BANDWIDTH ──────────────────┐${NC}"

printf " ${WHITE}TODAY${NC} : %-10s" "$TODAY"
printf " ${WHITE}YESTERDAY${NC} : %-10s\n" "$YESTERDAY"

printf " ${WHITE}MONTH${NC} : %-10s" "$MONTH"
printf " ${WHITE}TOTAL${NC} : %-10s\n" "$TOTAL_BW"

echo -e "${CYAN}└─────────────────────────────────────────────┘${NC}"

# ====================== USER ==================

echo -e "${CYAN}┌──────────────── USER STATS ─────────────────┐${NC}"

echo -e " ${WHITE}VMESS${NC} : $VMESS     ${WHITE}VLESS${NC} : $VLESS     ${WHITE}TROJAN${NC} : $TROJAN"

echo -e " ${WHITE}SSWS${NC}  : $SSWS     ${WHITE}ZIVPN${NC} : $ZIVPN_USER     ${WHITE}TOTAL${NC}  : $TOTAL"

echo -e "                 ${WHITE}ONLINE${NC} : $ONLINE"

echo -e "${CYAN}└─────────────────────────────────────────────┘${NC}"

# ================= SERVICE =================

echo -e "${BLUE}┌──────────────── SERVICE ────────────────────┐${NC}"

printf " ${WHITE}XRAY${NC}      : %-18b" "$XRAY"
printf " ${WHITE}NGINX${NC} : %-18b\n" "$NGINX"

printf " ${WHITE}WIREGUARD${NC} : %-18b" "$WG"
printf " ${WHITE}ZIVPN${NC} : %-18b\n" "$ZIVPN"

echo -e "${BLUE}└─────────────────────────────────────────────┘${NC}"

echo -e "${RED}┌──────────────── MAIN MENU ──────────────────┐${NC}"

echo -e " [1] ${WHITE}VMESS${NC}        [7] ${WHITE}TOOLS${NC}"
echo -e " [2] ${WHITE}VLESS${NC}        [8] ${WHITE}STATUS${NC}"
echo -e " [3] ${WHITE}TROJAN${NC}       [9] ${WHITE}CLEAR RAM${NC}"
echo -e " [4] ${WHITE}SSWS${NC}         [10] ${WHITE}REBOOT VPS${NC}"
echo -e " [5] ${WHITE}WIREGUARD${NC}    [11] ${WHITE}UNINSTALL${NC}"
echo -e " [6] ${WHITE}UDP ZIVPN${NC}    [12] ${WHITE}SETUP WEBPANEL${NC}"
echo -e " [x] ${WHITE}EXIT${NC}"

echo -e "${RED}└─────────────────────────────────────────────┘${NC}"

echo -e "${RED}┌──────────────── LICENSE ────────────────────┐${NC}"
echo -e " ${WHITE}License${NC} : MIT"
echo -e " ${WHITE}Type${NC}    : Open Source"
echo -e "${RED}└─────────────────────────────────────────────┘${NC}"

read -rp "Select Menu : " menu

case $menu in
    1) m-vmess ;;
    2) m-vless ;;
    3) m-trojan ;;
    4) m-ssws ;;
    5) m-wg ;;
    6) m-zivpn ;;
    7) tools-menu ;;
    8) running.sh ;;
    9) clearcache ;;
    10) reboot ;;
    11) bash /root/uninstall.sh ;;
    12) setup_webpanel ;;
    x) exit ;;
    *)
        echo -e "${RED}❌ Invalid menu!${NC}"
        sleep 1
        exec "$0"
    ;;
esac
