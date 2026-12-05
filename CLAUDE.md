# Werkafspraken voor dit project

De eigenaar (Gert, PD3PAM) wil zelf niets aan de code of de build doen. Alle wijzigingen lopen via Claude;
de eigenaar geeft alleen nog akkoord (een "ja" in het gesprek), waarna Claude de pull request merget.

## Regels voor Claude

- Nooit rechtstreeks naar `main` pushen. Altijd een aparte branch (bijv. `claude/<korte-omschrijving>`) en een pull request openen.
- Zet in de PR-beschrijving, in gewoon Nederlands: wat er verandert, waarom, en hoe het getest is.
- Claude merget een PR pas nadat de eigenaar daar uitdrukkelijk "ja" voor heeft gezegd, en alleen als de controles groen zijn
  (via de REST API: `gh api -X PUT repos/ieddev/adif-exporter/pulls/<n>/merge -f merge_method=squash`). Zonder akkoord nooit mergen.
- Verandert het gedrag van het programma (nieuwe versie)? Verhoog dan op **alle** plekken tegelijk:
  `APP_VERSION` in `ddac_exporter.py`, `MyAppVersion` in `DDAC_Exporter_Installer.iss`, de versiegeschiedenis in
  `website/versies.html`, en de handleiding/introductie in `docs/`.
  Voeg een regel toe aan de versiegeschiedenis.
- `website/` bevat de pagina's als WordPress-blokken (plakken in de Code-editor), in de je-vorm. Dit is de enige website-versie.
- Alleen website- of documentatiewijzigingen: versie niet verhogen (dan volgt geen release).
- Test vóór de PR: draai het programma onder `xvfb-run`, controleer de logica met eigen testscripts en doe een lokale `.deb`-build (`bash build_deb.sh` in een tijdelijke map).

## Wat er automatisch gebeurt (`.github/workflows/release.yml`)

- Op elke PR: syntaxiscontrole en controle dat de versies in `.py` en `.iss` gelijk zijn.
- Na merge naar `main` met een **nieuwe** versie: Windows-installer en `.deb` worden gebouwd en als release
  `v<versie>` gepubliceerd. Zonder nieuwe versie gebeurt er na de merge niets.

## Privacy

- Geen persoonlijke gegevens of sleutels in de repo. Contactadres is `ieddev@gmail.com`, website `https://ddac-exporter.ied.nl`.
- De oude QRZ-scripts (met API-sleutel) horen niet in deze repo.
