# DDAC Exporter

Maakt van uw eigen ADIF-log (WSJT-X, WSJT-Z, JTDX, …) een kant-en-klaar exportbestand voor de DDAC-contesten in de [ContestRobot](https://vhf-uhf.veron.nl/contesten/contestrobot/).

## Functies

- Contestkalender van het lopende jaar (klik vult datum, band en tijdvenster in)
- Zomer-/wintertijdvenster 19:00–22:00 NL, automatisch naar UTC
- Meerdere logbestanden samenvoegen, met dubbelencontrole
- Validatie vooraf, band óf frequentie voldoende
- Score: unieke stations × unieke 4-tekens locators
- *Mijn resultaten* uit eerdere contesten, actieve banden instelbaar, Verbindingstest

## Downloaden en installeren

Download de nieuwste versie rechtstreeks:

- **Windows:** [`DDAC_Exporter_Setup.exe`](https://github.com/ieddev/ADIF-exporter/releases/latest/download/DDAC_Exporter_Setup.exe) en start het bestand. Windows kan een SmartScreen-melding tonen omdat het programma niet digitaal ondertekend is: kies *Meer informatie* → *Toch uitvoeren*.
- **Linux (Debian, Ubuntu, Mint):** [`ddac-exporter_all.deb`](https://github.com/ieddev/ADIF-exporter/releases/latest/download/ddac-exporter_all.deb), installeren met
  `sudo apt install ./ddac-exporter_all.deb`

Oudere versies en de lijst met wijzigingen staan op de [releasepagina](https://github.com/ieddev/ADIF-exporter/releases).
Gebruik deze downloads en niet *Code → Download ZIP*: dat is alleen de broncode, zonder installer.

## Documentatie

- Handleiding: [`docs/DDAC_Exporter_Manual.odt`](docs/DDAC_Exporter_Manual.odt)
- Website: https://ddac-exporter.ied.nl

## Contact

ieddev@gmail.com

## Licentie

MIT – zie [LICENSE.txt](LICENSE.txt).
