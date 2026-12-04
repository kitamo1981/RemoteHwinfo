#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 1 ]]; then
    printf 'Użycie: bash %s ADRES_IP_MONITOROWANEGO_KOMPUTERA\n' "${0##*/}" >&2
    exit 2
fi
if (( EUID == 0 )); then
    printf '%s\n' 'Uruchom instalator jako zwykły użytkownik. Skrypt sam wywoła sudo przy rejestracji usługi.' >&2
    exit 1
fi
if [[ ! -d /run/systemd/system ]] || ! command -v systemctl >/dev/null || ! command -v sudo >/dev/null; then
    printf '%s\n' 'Do instalacji potrzebny jest działający systemd i polecenie sudo.' >&2
    exit 1
fi

root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
cd -- "$root"
bash "$root/uruchom.sh" --install

unit_dir="$(mktemp -d)"
trap 'rm -rf -- "$unit_dir"' EXIT
unit="$unit_dir/stan-pc.service"
"$root/.venv-linux/bin/python" -X utf8 - "$root" "$EUID" "$1" >"$unit" <<'PY'
import ipaddress
from pathlib import Path
import sys

from monitor import LAN_RANGES, local_networks

root = Path(sys.argv[1])
uid = int(sys.argv[2])
try:
    address = ipaddress.IPv4Address(sys.argv[3])
except ValueError:
    sys.exit("Podaj poprawny adres IPv4 monitorowanego komputera.")
if address != ipaddress.IPv4Address("127.0.0.1") and (
    not any(address in network for network in LAN_RANGES) or address not in local_networks()
):
    sys.exit(f"Adres {address} nie należy do aktywnej karty sieci lokalnej na tym komputerze.")


def quote(value):
    text = str(value)
    if any(ord(char) < 32 or ord(char) == 127 for char in text):
        sys.exit("Ścieżka instalacji zawiera znak sterujący.")
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%") + '"'


print(f"""[Unit]
Description=Stan PC — monitor wydajności w sieci lokalnej
Wants=network-online.target
After=network-online.target

[Service]
Type=exec
User={uid}
ExecStart=:{quote(root / ".venv-linux/bin/python")} -X utf8 {quote(root / "monitor.py")} --bind {address}
Restart=on-failure
RestartSec=10s

[Install]
WantedBy=multi-user.target
""")
PY

bash "$root/instaluj-host-ssh.sh" --bind "$1"

sudo install -o root -g root -m 0644 "$unit" /etc/systemd/system/stan-pc.service
sudo systemctl daemon-reload
sudo systemctl enable stan-pc.service
sudo systemctl restart stan-pc.service
sudo systemctl --no-pager status stan-pc.service
