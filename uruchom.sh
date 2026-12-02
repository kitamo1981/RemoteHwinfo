#!/usr/bin/env bash
set -euo pipefail

root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
manifest="$root/wymagane-pliki.txt"
if [[ ! -s "$manifest" ]]; then
    printf '%s\n' 'Brak wymagane-pliki.txt. Rozpakuj ponownie cały Stan-PC.zip.' >&2
    exit 1
fi

missing=()
while IFS= read -r file || [[ -n "$file" ]]; do
    file="${file%$'\r'}"
    [[ -z "$file" || ( -f "$root/$file" && -r "$root/$file" && -s "$root/$file" ) ]] || missing+=("$file")
done < "$manifest"
if (( ${#missing[@]} )); then
    printf '%s\n' 'Brakujące, puste lub nieczytelne pliki Stan PC. Rozpakuj ponownie cały ZIP:' "${missing[@]}" >&2
    exit 1
fi

version_check='import sys; sys.exit(sys.version_info < (3, 10))'
venv="$root/.venv-linux/bin/python"

have_python() {
    "$1" -c "$version_check" >/dev/null 2>&1
}

have_venv_support() {
    python3 -c "import venv, ensurepip; $version_check" >/dev/null 2>&1
}

install_python() {
    if ! command -v apt-get >/dev/null 2>&1; then
        printf '%s\n' 'Zainstaluj Python 3.10 lub nowszy wraz z venv i ensurepip z pakietów swojej dystrybucji.' >&2
        return 1
    fi
    local elevate=()
    if (( EUID != 0 )); then
        if ! command -v sudo >/dev/null 2>&1; then
            printf '%s\n' 'Administrator musi zainstalować pakiety python3 i python3-venv.' >&2
            return 1
        fi
        elevate=(sudo)
    fi
    printf '%s\n' 'Instaluję brakujące pakiety Pythona przez APT.'
    if ! "${elevate[@]}" apt-get update || ! "${elevate[@]}" apt-get install -y "$@"; then
        printf '%s\n' 'APT nie zainstalował pakietów. Sprawdź komunikat powyżej.' >&2
        return 1
    fi
}

python="$venv"
if [[ ! -x "$venv" ]] || ! have_python "$venv"; then
    python=python3
    if ! have_python python3; then
        install_python python3 python3-venv
    elif ! have_venv_support; then
        python_minor="$(python3 -c 'import sys; print(f"python{sys.version_info.major}.{sys.version_info.minor}-venv")')"
        install_python "$python_minor"
    fi
    if ! have_venv_support; then
        printf '%s\n' 'Wymagany jest Python 3.10 lub nowszy z działającymi modułami venv i ensurepip.' >&2
        exit 1
    fi
fi

"$python" -X utf8 "$root/instalacja.py"
if [[ "${1:-}" == --install ]]; then
    exit 0
fi
exec "$venv" -X utf8 "$root/monitor.py" "$@"
