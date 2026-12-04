#!/usr/bin/env bash
set -euo pipefail

address="$1"
stage="$2"
replace="$3"
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
cd -- "$root"

umask 077
mkdir -p -- tls
exec 9>tls/.setup.lock
if ! flock -n 9; then
    printf '%s\n' 'Trwa już inna instalacja terminala SSH.' >&2
    exit 1
fi
cert=tls/panel.pem
key=tls/panel-key.pem
if [[ "$replace" != yes && ( -e "$cert" || -e "$key" ) ]]; then
    printf '%s\n' 'Certyfikat już istnieje. Użyj -ReplaceCertificate tylko jeśli chcesz go wymienić.' >&2
    exit 1
fi

bash uruchom.sh --install
backup="$(mktemp -d -- tls/.setup.XXXXXXXX)"
success=false
restart_attempted=false
was_running=false
if systemctl is-active --quiet stan-pc.service; then
    was_running=true
fi
for name in panel.pem panel-key.pem; do
    if [[ -e "tls/$name" ]]; then
        cp -p -- "tls/$name" "$backup/$name"
    fi
    install -m 600 -- "$stage/$name" "$backup/new-$name"
done

rollback() {
    if [[ "$success" == false ]]; then
        for name in panel.pem panel-key.pem; do
            if [[ -e "$backup/$name" ]]; then
                mv -f -- "$backup/$name" "tls/$name"
            else
                rm -f -- "tls/$name"
            fi
        done
        if [[ "$restart_attempted" == true && "$was_running" == true ]]; then
            sudo -n systemctl restart stan-pc.service || true
        fi
    fi
    rm -rf -- "$backup"
}
trap rollback EXIT

mv -f -- "$backup/new-panel-key.pem" "$key"
mv -f -- "$backup/new-panel.pem" "$cert"
.venv-linux/bin/python -X utf8 - <<'PY'
from monitor import CONFIG, load_config
if not load_config(CONFIG)[2]:
    raise SystemExit("Terminal SSH jest niedostępny. Sprawdź ustawienia i klucz hosta OpenSSH.")
PY
restart_attempted=true
bash instaluj-usluge.sh "$address"
success=true
printf '%s\n' "Otwórz https://$address:8780/ i zaloguj się na konto SSH."
