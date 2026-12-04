#!/usr/bin/env bash
set -euo pipefail

root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
python="$root/.venv-linux/bin/python"

if "$python" -X utf8 "$root/terminal_tls.py" --check-default; then
    :
else
    status=$?
    if [[ "$status" == 2 ]]; then exit 0; fi
    exit "$status"
fi

as_admin() {
    if (( EUID == 0 )); then "$@"; else sudo "$@"; fi
}

ssh_is_listening() {
    "$python" -c 'import socket; socket.create_connection(("127.0.0.1", 22), 2).close()' 2>/dev/null
}

if ! ssh_is_listening; then
    if [[ ! -x /usr/sbin/sshd ]]; then
        if ! command -v apt-get >/dev/null; then
            printf '%s\n' 'Zainstaluj OpenSSH Server dla swojej dystrybucji i uruchom instalator ponownie.' >&2
            exit 1
        fi
        as_admin apt-get update
        as_admin apt-get install -y openssh-server
    fi
    if ! ssh_is_listening; then
        as_admin systemctl enable --now ssh.service
    fi
fi
ssh_is_listening || {
    printf '%s\n' 'OpenSSH nie nasłuchuje lokalnie na 127.0.0.1:22.' >&2
    exit 1
}
"$python" -X utf8 "$root/terminal_tls.py" "$@"
