#!/bin/bash
# ============================================================
# build_deb.sh
#
# Bouwt een installeerbaar .deb-pakket van DDAC Exporter voor
# Linux Mint, Ubuntu, Zorin, Debian en andere Debian-gebaseerde
# distributies. Wine is NIET nodig.
#
# GEBRUIK (op een Linux-pc, bijv. je Zorin):
#   1. Zet in dezelfde map:
#        - ddac_exporter.py
#        - build_deb.sh (dit bestand)
#        - DDAC_Exporter.png   (optioneel, icoon van bij voorkeur 256x256)
#        - ddac_icon.py        (optioneel, icoon in het programmavenster)
#        - LICENSE.txt         (optioneel, MIT-licentie)
#   2. Maak het script uitvoerbaar en start het:
#        chmod +x build_deb.sh
#        ./build_deb.sh
#   3. Je krijgt:  ddac-exporter_<versie>_all.deb
#
# INSTALLEREN (op welke Debian-gebaseerde pc dan ook):
#   Dubbelklik het .deb-bestand (Software-beheer / GDebi), of:
#        sudo apt install ./ddac-exporter_<versie>_all.deb
#   apt haalt zelf python3-tk erbij als dat nog niet aanwezig is.
#
# STARTEN:  via het programmamenu ("DDAC Exporter") of met het
#           commando  ddac-exporter
# VERWIJDEREN:  sudo apt remove ddac-exporter
#           (je instellingen en exports in Documenten/DDAC Exporter
#            blijven bewust staan)
#
# Het pakket is architectuuronafhankelijk (Architecture: all): het
# programma is pure Python, dus dezelfde .deb werkt op x86_64, ARM
# (Raspberry Pi) enzovoort.
# ============================================================
set -euo pipefail

cd "$(dirname "$0")"

PY_FILE="ddac_exporter.py"
ICON_FILE="DDAC_Exporter.png"
PKG="ddac-exporter"
APP_TITLE="DDAC Exporter"
MAINTAINER="Gert de Haan <ieddev@gmail.com>"

if [ ! -f "$PY_FILE" ]; then
    echo "FOUT: $PY_FILE staat niet in deze map." >&2
    exit 1
fi
if ! command -v dpkg-deb >/dev/null 2>&1; then
    echo "FOUT: dpkg-deb niet gevonden. Dit script werkt op Debian/Ubuntu/Mint/Zorin." >&2
    exit 1
fi

# Versie rechtstreeks uit de code halen, zodat die altijd klopt
VERSION=$(sed -n 's/^APP_VERSION *= *"\(.*\)".*/\1/p' "$PY_FILE" | head -n1)
if [ -z "$VERSION" ]; then
    echo "FOUT: APP_VERSION niet gevonden in $PY_FILE." >&2
    exit 1
fi

# Eerst controleren dat de code geldig Python is
python3 -m py_compile "$PY_FILE"
rm -rf __pycache__

STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT
ROOT="$STAGE/${PKG}_${VERSION}_all"

install -d -m 755 "$ROOT/DEBIAN" \
                  "$ROOT/usr/lib/$PKG" \
                  "$ROOT/usr/bin" \
                  "$ROOT/usr/share/applications"

# Programma
install -m 644 "$PY_FILE" "$ROOT/usr/lib/$PKG/$PY_FILE"
# Ingebouwd programma-icoon (venster/Over-scherm); optioneel
if [ -f "ddac_icon.py" ]; then
    install -m 644 "ddac_icon.py" "$ROOT/usr/lib/$PKG/ddac_icon.py"
else
    echo "LET OP: ddac_icon.py niet gevonden; het programma gebruikt het standaard Tk-icoon."
fi

# Licentie (Debian-formaat copyright-bestand, gegenereerd uit LICENSE.txt)
if [ -f "LICENSE.txt" ]; then
    install -d -m 755 "$ROOT/usr/share/doc/$PKG"
    {
        echo "Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/"
        echo "Upstream-Name: $APP_TITLE"
        echo "Upstream-Contact: $MAINTAINER"
        echo
        echo "Files: *"
        echo "Copyright: 2026 Gert de Haan"
        echo "License: Expat"
        # DEP-5: licentietekst met 1 spatie ingesprongen, lege regels als " ."
        sed -e '1,/^$/d' -e 's/^$/ ./' -e 's/^/ /' -e 's/^  \.$/ ./' LICENSE.txt
    } > "$ROOT/usr/share/doc/$PKG/copyright"
    chmod 644 "$ROOT/usr/share/doc/$PKG/copyright"
else
    echo "LET OP: LICENSE.txt niet gevonden; het pakket bevat geen licentietekst."
fi

# Startcommando
cat > "$ROOT/usr/bin/$PKG" << 'EOF'
#!/bin/sh
exec python3 /usr/lib/ddac-exporter/ddac_exporter.py "$@"
EOF
chmod 755 "$ROOT/usr/bin/$PKG"

# Icoon (optioneel)
if [ -f "$ICON_FILE" ]; then
    install -d -m 755 "$ROOT/usr/share/icons/hicolor/256x256/apps"
    install -m 644 "$ICON_FILE" "$ROOT/usr/share/icons/hicolor/256x256/apps/$PKG.png"
    ICON_NAME="$PKG"
else
    echo "LET OP: $ICON_FILE niet gevonden; het menu gebruikt een standaard icoon."
    ICON_NAME="applications-other"
fi

# Menu-item
cat > "$ROOT/usr/share/applications/$PKG.desktop" << EOF
[Desktop Entry]
Type=Application
Name=$APP_TITLE
GenericName=DDAC-logexport
Comment=Exporteert QSO's uit een ADIF-logbestand voor de Dutch Digital Activity Contest
Exec=$PKG
Icon=$ICON_NAME
Terminal=false
Categories=HamRadio;Utility;
Keywords=ADIF;DDAC;QSO;contest;amateurradio;
EOF
chmod 644 "$ROOT/usr/share/applications/$PKG.desktop"

# Pakketinformatie
INSTALLED_KB=$(du -sk "$ROOT" | cut -f1)
cat > "$ROOT/DEBIAN/control" << EOF
Package: $PKG
Version: $VERSION
Section: hamradio
Priority: optional
Architecture: all
Depends: python3 (>= 3.8), python3-tk
Installed-Size: $INSTALLED_KB
Maintainer: $MAINTAINER
Description: Export van ADIF-logs voor de Dutch Digital Activity Contest (DDAC)
 DDAC Exporter leest een lokaal ADIF-logbestand, filtert op band en
 UTC-tijdvenster, controleert de verplichte velden en gridlocators en
 schrijft een DDAC-exportbestand (DDAC_EXP_<band>_<DDMMJJJJ>.adi).
EOF

# Bytecode vooraf compileren (sneller starten), opruimen bij verwijderen
cat > "$ROOT/DEBIAN/postinst" << 'EOF'
#!/bin/sh
set -e
if [ "$1" = "configure" ] && command -v python3 >/dev/null 2>&1; then
    python3 -m compileall -q /usr/lib/ddac-exporter >/dev/null 2>&1 || true
fi
exit 0
EOF
cat > "$ROOT/DEBIAN/postrm" << 'EOF'
#!/bin/sh
set -e
if [ "$1" = "remove" ] || [ "$1" = "purge" ]; then
    rm -rf /usr/lib/ddac-exporter/__pycache__
fi
exit 0
EOF
chmod 755 "$ROOT/DEBIAN/postinst" "$ROOT/DEBIAN/postrm"

OUT="${PKG}_${VERSION}_all.deb"
dpkg-deb --root-owner-group --build "$ROOT" "$OUT" >/dev/null

echo
echo "Klaar: $OUT"
echo "Installeren met:  sudo apt install ./$OUT"
