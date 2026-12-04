#!/usr/bin/env bash
set -euo pipefail
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
if [[ ! -f "$root/uruchom.sh" ]]; then
    printf '%s\n' 'Brak uruchom.sh. Rozpakuj ponownie cały Stan-PC.zip.' >&2
    exit 1
fi
bash "$root/uruchom.sh" --install
exec bash "$root/instaluj-host-ssh.sh" "$@"
