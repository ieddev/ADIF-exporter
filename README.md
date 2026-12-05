# DDAC Exporter

Maakt van uw eigen ADIF-log (WSJT-X, WSJT-Z, JTDX, …) een kant-en-klaar exportbestand voor de DDAC-contesten van de VERON in de [ContestRobot](https://vhf-uhf.veron.nl/contesten/contestrobot/).

*Creates a ready-to-upload DDAC contest ADIF from your own local ADIF log(s).*

## Functies

- Contestkalender van het lopende jaar (klik vult datum, band en tijdvenster in)
- Zomer-/wintertijdvenster 19:00–22:00 NL, automatisch naar UTC
- Meerdere logbestanden samenvoegen, met dubbelencontrole
- Validatie vooraf, band óf frequentie voldoende
- Score: unieke stations × unieke 4-tekens locators
- *Mijn resultaten* uit eerdere contesten, actieve banden instelbaar, Verbindingstest

## Installeren

- **Windows:** installer via `build_ddac_exe.bat` + `DDAC_Exporter_Installer.iss` (Inno Setup), of download de installer onder *Releases*.
- **Linux (Debian/Ubuntu/Mint):** `bash build_deb.sh`, daarna `sudo apt install ./ddac-exporter_*_all.deb`
- **Zonder installatie:** `python3 ddac_exporter.py` (Python 3.8+ met Tkinter, geen andere afhankelijkheden)

## Documentatie

- Handleiding: `docs/DDAC_Exporter_Manual.odt`
- Introductietekst: `docs/DDAC_Exporter_Introductie.docx`
- Website-pagina's: `website/` (gewone HTML) en `website/wordpress/` (WordPress-blokken)

## Contact

Website: https://ddac-exporter.ied.nl\
Gert de Haan, PD3PAM – ieddev@gmail.com

## Licentie

MIT – zie [LICENSE.txt](LICENSE.txt).
