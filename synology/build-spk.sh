#!/usr/bin/env bash
# Build Synology DSM 7 SPK package on Linux/macOS.
set -euo pipefail

VERSION="${1:-2.3.0-0001}"
SYNO_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd -- "$SYNO_DIR/.." && pwd -P)"
OUTPUT="${2:-$REPO_ROOT/../Stan-PC-Synology-DSM7.spk}"

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

PKG_STAGE="$WORK/pkg"
SPK_STAGE="$WORK/spk"
mkdir -p "$PKG_STAGE/app/vendor/xterm" "$PKG_STAGE/port_conf" "$PKG_STAGE/ui/images" \
         "$SPK_STAGE/conf" "$SPK_STAGE/scripts"

while IFS= read -r rel || [[ -n "$rel" ]]; do
    rel="${rel%$'\r'}"
    [[ -z "$rel" ]] && continue
    case "$rel" in
        windows_tray.py|windows_update.py|zadanie-admin.ps1|instaluj-host-ssh.ps1) continue ;;
    esac
    mkdir -p "$PKG_STAGE/app/$(dirname -- "$rel")"
    cp "$REPO_ROOT/$rel" "$PKG_STAGE/app/$rel"
done < "$REPO_ROOT/wymagane-pliki.txt"

cp "$SYNO_DIR/port_conf/stan-pc.sc" "$PKG_STAGE/port_conf/stan-pc.sc"
cp "$SYNO_DIR/ui/config" "$PKG_STAGE/ui/config"
cp "$SYNO_DIR/icons/PACKAGE_ICON.PNG" "$PKG_STAGE/ui/images/icon_64.png"
cp "$SYNO_DIR/icons/icon_72.png" "$PKG_STAGE/ui/images/icon_72.png"
cp "$SYNO_DIR/icons/PACKAGE_ICON_256.PNG" "$PKG_STAGE/ui/images/icon_256.png"

(cd "$PKG_STAGE" && tar --format=ustar --owner=0 --group=0 -czf "$SPK_STAGE/package.tgz" app port_conf ui)

EXTRACTSIZE=$(( $(du -sk "$PKG_STAGE" | awk '{print $1}') + 512 ))
if command -v md5sum >/dev/null 2>&1; then
    CHECKSUM="$(md5sum "$SPK_STAGE/package.tgz" | awk '{print $1}')"
else
    CHECKSUM="$(md5 -q "$SPK_STAGE/package.tgz")"
fi

sed -e "s/@VERSION@/$VERSION/g" \
    -e "s/@EXTRACTSIZE@/$EXTRACTSIZE/g" \
    -e "s/@CHECKSUM@/$CHECKSUM/g" \
    "$SYNO_DIR/INFO.template" | tr -d '\r' > "$SPK_STAGE/INFO"

tr -d '\r' < "$SYNO_DIR/LICENSE" > "$SPK_STAGE/LICENSE"
cp "$SYNO_DIR/icons/PACKAGE_ICON.PNG" "$SPK_STAGE/PACKAGE_ICON.PNG"
cp "$SYNO_DIR/icons/PACKAGE_ICON_256.PNG" "$SPK_STAGE/PACKAGE_ICON_256.PNG"
tr -d '\r' < "$SYNO_DIR/conf/privilege" > "$SPK_STAGE/conf/privilege"
tr -d '\r' < "$SYNO_DIR/conf/resource" > "$SPK_STAGE/conf/resource"

for s in preinst postinst preuninst postuninst preupgrade postupgrade start-stop-status; do
    tr -d '\r' < "$SYNO_DIR/scripts/$s" > "$SPK_STAGE/scripts/$s"
    chmod 0755 "$SPK_STAGE/scripts/$s"
done

(cd "$SPK_STAGE" && tar --format=ustar --owner=0 --group=0 -cf "$OUTPUT" \
    INFO LICENSE PACKAGE_ICON.PNG PACKAGE_ICON_256.PNG package.tgz conf scripts)

printf 'Zbudowano pakiet: %s (wersja %s, extractsize=%s KB, md5=%s)\n' "$OUTPUT" "$VERSION" "$EXTRACTSIZE" "$CHECKSUM"
