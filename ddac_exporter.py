#!/usr/bin/env python3
"""
ddac_exporter.py

DDAC Exporter -- a single cross-platform (Windows/Linux/Mac) GUI
application that reads an existing local ADIF (.adi) logbook file and
exports a contest-ready ADIF file for the weekly DDAC contest.

Copyright (c) 2026 Gert de Haan. Released under the MIT License
(see LICENSE.txt).

Key behaviour (per the DDAC export specification):
  - Source is one or more local ADIF files on disk (e.g. two WSJT-X
    versions used during one contest). Files are merged; a QSO present in
    more than one file is kept once. The only online parts are the
    optional contest calendar and the "Mijn resultaten" screen.
  - Exports these fields for every QSO: CALL, QSO_DATE, TIME_ON, BAND,
    FREQ, MODE, RST_SENT, RST_RCVD, GRIDSQUARE, STATION_CALLSIGN, OPERATOR.
    SUBMODE and QSO_COMPLETE are passed through unchanged when the source
    record has them (never added when absent).
  - BAND or FREQ is enough: a missing band is derived from the frequency,
    a missing frequency is not an error when the band is known. Records
    with neither are reported explicitly and not exported.
  - Duplicate contacts (the same two stations working each other more than
    once) are KEPT in the export, never removed. For the displayed score a
    worked station counts once, and QSOs marked QSO_COMPLETE=N/NIL do not
    count (the contest robot excludes them too).
  - Right before writing, the records are sorted chronologically; the
    EARLIEST QSO is then the first record in the file and additionally
    carries MY_GRIDSQUARE, TX_PWR and MY_ANTENNA (or MY_ANTENNA_INTL for
    non-ASCII antenna descriptions), all taken from the saved settings.
  - Filtering is by band (23cm / 70cm / 2m) and a UTC date + start/stop
    time window. DDAC runs 19:00-22:00 Dutch local time, so the default
    window depends on the date: 17:00-20:00 UTC in summer time and
    18:00-21:00 UTC in winter time (EU rule, computed in the program).
    When the contest calendar of the contest robot can be downloaded, its
    start/end times (and band) for the chosen date are used instead; the
    built-in rule is the fallback (offline or unexpected format).
  - All times are handled as plain UTC (datetime.timezone.utc). The Dutch
    summer/winter switch is computed from the EU rule (last Sunday of
    March / October), so no "tzdata" package is needed -- nothing extra to
    bundle or install, on Windows or Linux.
  - Every exported record is validated before export: all required
    fields must be filled in, and GRIDSQUARE must look like a real
    Maidenhead locator. Export is blocked (not just warned) until every
    row is valid; invalid rows are highlighted so you can see what to
    fix in your logging software and re-export.
  - Export is also blocked as soon as any input (logfile, callsign,
    operator, band, date, time window) differs from what was loaded:
    click "Laad & Valideer" again, so the export never contains a stale
    selection.
  - Output file name: DDAC_EXP_<band>_<DDMMYYYY>.adi, e.g.
    DDAC_EXP_2m_10102026, written to Documents/DDAC Exporter.

Settings (Instellingen menu) are saved once and reused every week:
  - STATION_CALLSIGN (callsign), OPERATOR (optional, club stations only),
    MY_GRIDSQUARE
  - a TX_PWR and ANTENNA value per band (23cm / 70cm / 2m)
These are also editable directly from the main screen before each export
(station callsign / operator), defaulting to the last values used.

Run it with:
    python3 ddac_exporter.py

No third-party packages required -- only the Python standard library
(Tkinter is included with standard Python on Windows/Mac; on some Linux
distros install it separately, e.g. "sudo apt install python3-tk").
"""

import gzip
import hashlib
import io
import json
import os
import re
import sys
import threading
import http.client
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone

import tkinter as tk
from tkinter import ttk, messagebox, filedialog

try:
    # Embedded program icon (see ddac_icon.py). If that file is missing the
    # program still works, just with the default Tk icon.
    from ddac_icon import ICON_PNG_B64
except ImportError:
    ICON_PNG_B64 = {}

# ---------------------------------------------------------------------------
# APP IDENTITY
# ---------------------------------------------------------------------------

APP_NAME = "DDAC Exporter"
APP_VERSION = "2026.12-7"
APP_AUTHOR = "Gert de Haan"
APP_AUTHOR_CREDIT = "with Claude.AI"
APP_AUTHOR_EMAIL = "ieddev@gmail.com"

BANDS = ["23cm", "70cm", "2m"]

EXPORT_FIELDS = [
    "call", "qso_date", "time_on", "band", "freq", "mode",
    "rst_sent", "rst_rcvd", "gridsquare", "station_callsign", "operator",
]

# Field names as they should appear in the export file (ADIF convention
# is upper case; CALL is used for the exported callsign column).
EXPORT_FIELD_ADIF_NAMES = {
    "call": "CALL",
    "qso_date": "QSO_DATE",
    "time_on": "TIME_ON",
    "band": "BAND",
    "freq": "FREQ",
    "mode": "MODE",
    "rst_sent": "RST_SENT",
    "rst_rcvd": "RST_RCVD",
    "gridsquare": "GRIDSQUARE",
    "station_callsign": "STATION_CALLSIGN",
    "operator": "OPERATOR",
}

# Fields copied through to the export only when the source record has them.
# They are never added when absent (QSO_COMPLETE is optional in ADIF; the
# contest robot treats N and NIL as "exclude this QSO").
PASSTHROUGH_FIELDS = ["submode", "qso_complete"]
PASSTHROUGH_ADIF_NAMES = {"submode": "SUBMODE", "qso_complete": "QSO_COMPLETE"}
EXCLUDING_QSO_COMPLETE = ("N", "NIL")

# Order of the fields in the export file.
WRITE_ORDER = ["call", "qso_date", "time_on", "band", "freq", "mode", "submode",
               "rst_sent", "rst_rcvd", "gridsquare", "qso_complete",
               "station_callsign", "operator"]
# Written only when they have a value.
WRITE_ONLY_IF_FILLED = ("operator", "freq", "submode", "qso_complete")

# These are considered "required" for a valid, exportable DDAC record.
# OPERATOR is optional: an individual only needs a callsign; only a club
# station (e.g. PI4VPO operated by PD6XYZ) fills in an operator.
# BAND and FREQ are handled together: at least ONE of them must be filled
# in (see missing_fields); the other is derived or left out.
REQUIRED_FIELDS = [f for f in EXPORT_FIELDS
                   if f not in ("operator", "band", "freq")]
BAND_OR_FREQ_LABEL = "band of freq"

# Frequency ranges (MHz) used to derive the band from FREQ -- the ADIF band
# edges, like the contest robot does.
BAND_FREQ_RANGES = {
    "2m": (144.0, 148.0),
    "70cm": (420.0, 450.0),
    "23cm": (1240.0, 1300.0),
}

# Contest calendar of the contest robot (JSON). Used when reachable; the
# built-in summer/winter rule is the fallback (offline, other format).
CALENDAR_URL = "https://contestrobot.pe1itr.com/api/calendar.php?year={year}&type=DIGIACTIVI"
CALENDAR_TIMEOUT_SECONDS = 6
CALENDAR_MAX_BYTES = 2_000_000
CALENDAR_CONTEST_TYPE = "DIGIACTIVI"

# DDAC runs 19:00-22:00 Dutch local time.
CONTEST_LOCAL_START_HOUR = 19
CONTEST_LOCAL_END_HOUR = 22

# Maidenhead locator: 2 letters (A-R) + 2 digits, optionally + 2 letters
# (A-X) + optionally 2 more digits. Case-insensitive; "format check only"
# (no distance/plausibility check), per the user's explicit choice.
GRIDSQUARE_PATTERN = re.compile(
    r"^[A-R]{2}[0-9]{2}([A-X]{2}([0-9]{2})?)?$", re.IGNORECASE
)

DATE_FMT_ADIF = "%Y%m%d"   # ADIF's own QSO_DATE format
DATE_FMT_FILENAME = "%d%m%Y"  # DDAC export file name format


# ---------------------------------------------------------------------------
# SETTINGS (persisted once, editable any time via Instellingen)
# ---------------------------------------------------------------------------

def _documents_dir():
    """
    The user's Documents folder. On Windows/Mac that is ~/Documents. On
    Linux the folder is localized (e.g. "Documenten" on a Dutch desktop),
    so ask the desktop's own setting (XDG user-dirs) before falling back
    to ~/Documents -- otherwise a stray English "Documents" folder would
    be created next to the real one.
    """
    home = os.path.expanduser("~")
    if sys.platform.startswith("linux"):
        config_home = os.environ.get("XDG_CONFIG_HOME") or os.path.join(home, ".config")
        try:
            with open(os.path.join(config_home, "user-dirs.dirs"), "r",
                      encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line.startswith("XDG_DOCUMENTS_DIR="):
                        value = line.split("=", 1)[1].strip().strip('"')
                        path = os.path.normpath(value.replace("$HOME", home))
                        if path != os.path.normpath(home) and os.path.isabs(path):
                            return path
        except OSError:
            pass
    return os.path.join(home, "Documents")


def _default_output_dir():
    """
    Files always go in the user's Documents folder, in a dedicated
    subfolder -- easy to find, and always writable by a normal user
    regardless of where the app itself is installed.
    """
    docs = _documents_dir()
    target = os.path.join(docs, "DDAC Exporter")
    try:
        os.makedirs(target, exist_ok=True)
        return target
    except OSError:
        fallback = os.path.join(os.path.expanduser("~"), "DDAC Exporter")
        os.makedirs(fallback, exist_ok=True)
        return fallback


OUTPUT_DIR = _default_output_dir()
SETTINGS_FILE = os.path.join(OUTPUT_DIR, "ddac_exporter_settings.json")
# Settings written by the earlier "DDAC Contest Exporter" builds; read once
# so testers don't have to re-enter everything after the rename.
LEGACY_SETTINGS_FILE = os.path.join(
    os.path.dirname(OUTPUT_DIR), "DDAC Contest Export",
    "ddac_contest_exporter_settings.json")


def _settings_path_to_read():
    if os.path.isfile(SETTINGS_FILE):
        return SETTINGS_FILE
    if os.path.isfile(LEGACY_SETTINGS_FILE):
        return LEGACY_SETTINGS_FILE
    return None


def settings_exist():
    """False on the very first start (no settings file saved yet)."""
    return _settings_path_to_read() is not None

DEFAULT_SETTINGS = {
    "station_callsign": "",
    "operator": "",
    "my_gridsquare": "",
    "last_adif_path": "",
    "last_band": BANDS[0],
    # Look of the window: "auto" (follow the system), "light" or "dark".
    "theme": "auto",
    "accent": "blauw",
    # Optional QRZ.com login, used only to look up a missing locator by callsign.
    "qrz_username": "",
    "qrz_password": "",
    # Bands this station takes part in (e.g. a Novice licence has no 23cm).
    "active_bands": list(BANDS),
    "bands": {b: {"tx_pwr": "", "antenna": ""} for b in BANDS},
}


def load_settings():
    settings = json.loads(json.dumps(DEFAULT_SETTINGS))  # deep copy
    read_path = _settings_path_to_read()
    if read_path:
        try:
            with open(read_path, "r", encoding="utf-8") as f:
                saved = json.load(f)
            # Merge saved values onto the defaults so new fields added in
            # later versions always exist even for an older settings file.
            for key in ("station_callsign", "operator", "my_gridsquare",
                         "last_adif_path", "last_band", "qrz_username", "qrz_password"):
                if key in saved:
                    settings[key] = saved[key]
            if saved.get("theme") in ("auto", "light", "dark"):
                settings["theme"] = saved["theme"]
            if saved.get("accent") in ACCENTS:
                settings["accent"] = saved["accent"]
            active = saved.get("active_bands")
            if isinstance(active, list):
                active = [b for b in BANDS if b in active]
                if active:
                    settings["active_bands"] = active
            saved_bands = saved.get("bands", {})
            for b in BANDS:
                if b in saved_bands:
                    settings["bands"][b].update(saved_bands[b])
        except (OSError, ValueError, json.JSONDecodeError):
            pass  # fall back to defaults silently
    return settings


def save_settings(settings):
    try:
        os.makedirs(OUTPUT_DIR, exist_ok=True)
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(settings, f, indent=2, ensure_ascii=False)
        return True
    except OSError as exc:
        messagebox.showerror(APP_NAME, f"Kon instellingen niet opslaan:\n{exc}")
        return False


# ---------------------------------------------------------------------------
# ADIF parsing (byte-length-safe -- correct even with non-ASCII values)
# ---------------------------------------------------------------------------

def strip_adif_header(text):
    match = re.search(r"<eoh>", text, re.IGNORECASE)
    return text[match.end():] if match else text


def parse_adif(adif_text):
    """Byte-safe ADIF parser -> list of dicts, one per QSO record."""
    records = []
    raw_records = re.split(r"<eor>", adif_text, flags=re.IGNORECASE)
    field_pattern = re.compile(r"<(\w+):(\d+)(?::\w+)?>", re.IGNORECASE)

    for raw_record in raw_records:
        if not raw_record.strip():
            continue
        record_bytes = raw_record.encode("utf-8")
        fields = {}
        for m in field_pattern.finditer(raw_record):
            field_name = m.group(1).lower()
            length = int(m.group(2))
            byte_offset = len(raw_record[:m.end()].encode("utf-8"))
            value_bytes = record_bytes[byte_offset:byte_offset + length]
            fields[field_name] = value_bytes.decode("utf-8", errors="replace")
        if fields:
            records.append(fields)
    return records


def load_adif_file(path):
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        raw_text = f.read()
    body = strip_adif_header(raw_text)
    return parse_adif(body)


PATH_SEPARATOR = " | "
DUPLICATE_TIME_TOLERANCE_MINUTES = 2


def split_paths(text):
    """'a.adi | b.adi' -> ['a.adi', 'b.adi'] (empty parts dropped)."""
    return [p.strip() for p in (text or "").split("|") if p.strip()]


def join_paths(paths):
    return PATH_SEPARATOR.join(paths)


def _record_minute(record):
    dt = record_datetime_utc(record)
    return None if dt is None else int(dt.timestamp() // 60)


def load_adif_files(paths):
    """
    Load one or more ADIF files into ONE list of records. Handy when the
    same contest was logged by two programs (or two WSJT-X versions).

    A QSO that appears in more than one FILE (same call, band and date,
    within a couple of minutes) is kept once -- the copy from the earlier
    file in `paths`. QSOs repeated inside one file are never touched: those
    are real duplicates and all stay in the export.

    Returns (records, info) with info = [(path, loaded, added)].
    """
    merged = []
    info = []
    seen = {}  # (call, band) -> list of minutes from EARLIER files
    for path in paths:
        records = load_adif_file(path)
        added = 0
        new_marks = []
        for r in records:
            call = (r.get("call") or "").strip().upper()
            band = record_band(r)
            minute = _record_minute(r)
            is_copy = False
            if minute is not None and call:
                for other in seen.get((call, band), ()):
                    if abs(other - minute) <= DUPLICATE_TIME_TOLERANCE_MINUTES:
                        is_copy = True
                        break
            if is_copy:
                continue
            merged.append(r)
            added += 1
            if minute is not None and call:
                new_marks.append(((call, band), minute))
        for key, minute in new_marks:
            seen.setdefault(key, []).append(minute)
        info.append((path, len(records), added))
    return merged, info


def normalize_band(band_raw):
    """Real-world logs have '2M', '2m', '2m ' etc. -- normalize for comparison."""
    return (band_raw or "").strip().lower()


def parse_freq_mhz(value):
    """FREQ as float MHz, or None when missing/unparsable (accepts ',')."""
    try:
        freq = float((value or "").strip().replace(",", "."))
    except ValueError:
        return None
    return freq if freq > 0 else None


def band_from_freq(value):
    """'2m' / '70cm' / '23cm' for a frequency in MHz, else '' (other band)."""
    freq = parse_freq_mhz(value)
    if freq is None:
        return ""
    for band, (low, high) in BAND_FREQ_RANGES.items():
        if low <= freq <= high:
            return band
    return ""


def has_band_info(record):
    """True when the record gives a BAND or a usable FREQ at all."""
    return bool(normalize_band(record.get("band"))) or \
        parse_freq_mhz(record.get("freq")) is not None


def record_band(record):
    """
    The record's band: BAND when it is one of the DDAC bands, otherwise
    derived from FREQ, otherwise whatever BAND says ('' if nothing).
    BAND or FREQ is enough; both present is fine.
    """
    band = normalize_band(record.get("band"))
    if band in BANDS:
        return band
    derived = band_from_freq(record.get("freq"))
    return derived or band


def band_freq_conflict(record):
    """True when BAND and FREQ are both given but name different DDAC bands."""
    band = normalize_band(record.get("band"))
    derived = band_from_freq(record.get("freq"))
    return bool(band and derived and band != derived)


def filter_by_band(records, band):
    band_norm = normalize_band(band)
    return [r for r in records if record_band(r) == band_norm]


def record_datetime_utc(record):
    qso_date = (record.get("qso_date") or "").strip()
    time_on = (record.get("time_on") or "").strip().zfill(4)[:4]
    if len(qso_date) != 8 or len(time_on) != 4:
        return None
    try:
        y, mo, d = int(qso_date[:4]), int(qso_date[4:6]), int(qso_date[6:8])
        h, mi = int(time_on[:2]), int(time_on[2:4])
        return datetime(y, mo, d, h, mi, tzinfo=timezone.utc)
    except ValueError:
        return None


def in_utc_range(record, utc_start, utc_end):
    dt = record_datetime_utc(record)
    return dt is not None and utc_start <= dt <= utc_end


def filter_by_utc_window(records, utc_start, utc_end):
    return [r for r in records if in_utc_range(r, utc_start, utc_end)]


def select_records(records, band, utc_start, utc_end):
    """
    Pick the QSOs for one band and UTC window and report what could not be
    placed, so nothing disappears silently.
    Returns (selected, unclassified, bad_time):
      selected     -- records of this band inside the window
      unclassified -- no BAND and no usable FREQ (and inside the window,
                      or without a usable date/time): band unknown
      bad_time     -- band matches but QSO_DATE/TIME_ON is unusable
    """
    band_norm = normalize_band(band)
    selected, unclassified, bad_time = [], [], []
    for r in records:
        dt = record_datetime_utc(r)
        if not has_band_info(r):
            if dt is None or utc_start <= dt <= utc_end:
                unclassified.append(r)
        elif record_band(r) == band_norm:
            if dt is None:
                bad_time.append(r)
            elif utc_start <= dt <= utc_end:
                selected.append(r)
    return selected, unclassified, bad_time


def record_sort_key(record):
    """Chronological key (date, time padded to HHMMSS) for sorting."""
    return ((record.get("qso_date") or "").strip(),
            (record.get("time_on") or "").strip().ljust(6, "0"))


def sort_records(records):
    """Chronological order; stable, so equal times keep log order."""
    return sorted(records, key=record_sort_key)


# ---------------------------------------------------------------------------
# DDAC time window: 19:00-22:00 Dutch local time -> UTC (summer/winter)
# ---------------------------------------------------------------------------

def _last_sunday(year, month):
    d = date(year, month, 31)  # March and October both have 31 days
    return d - timedelta(days=(d.weekday() + 1) % 7)


def is_dutch_summer_time(day):
    """
    True when `day` (a date) is in EU summer time (CEST, UTC+2): from the
    last Sunday of March until the last Sunday of October. The switch
    happens at 01:00 UTC, far from the 19:00-22:00 contest evening, so a
    plain date comparison is exact for this purpose.
    """
    return _last_sunday(day.year, 3) <= day < _last_sunday(day.year, 10)


def _parse_iso_utc(value):
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def parse_calendar_json(text):
    """
    Contest calendar JSON -> list of {"start", "end", "band", "name"}
    (UTC datetimes). Accepts {"contests": [...]}, a plain list or a single
    contest object. Entries of another contest type, with unusable times
    or ending on another UTC date than they start are skipped. Raises
    ValueError for text that is not JSON at all.
    """
    data = json.loads(text)
    if isinstance(data, dict) and isinstance(data.get("contests"), list):
        items = data["contests"]
    elif isinstance(data, list):
        items = data
    elif isinstance(data, dict):
        items = [data]
    else:
        return []

    result = []
    for item in items:
        if not isinstance(item, dict):
            continue
        ctype = item.get("contest_type")
        if ctype and str(ctype).upper() != CALENDAR_CONTEST_TYPE:
            continue
        start = _parse_iso_utc(item.get("starts_at"))
        end = _parse_iso_utc(item.get("ends_at"))
        if start is None or end is None or end <= start:
            continue
        if start.date() != end.date():
            continue  # the date/time boxes hold one UTC day only
        name = str(item.get("name") or "").strip()
        match = re.search(r"(\d+)\s*MHz", name, re.IGNORECASE)
        band = band_from_freq(match.group(1)) if match else ""
        result.append({"start": start, "end": end, "band": band, "name": name,
                       "status": str(item.get("status") or "").strip().lower()})
    return result


# Last network problem per feature ("calendar" / "results"), in plain Dutch,
# so the screen can say WHY something is unreachable instead of just "no".
NET_ERRORS = {}
NET_EXCEPTIONS = (OSError, ValueError, UnicodeDecodeError, http.client.HTTPException)


def describe_net_error(exc):
    """A short, readable reason for a failed download."""
    if isinstance(exc, urllib.error.HTTPError):
        return f"HTTP {exc.code} {exc.reason}"
    reason = getattr(exc, "reason", exc)
    text = str(reason)
    if isinstance(reason, ssl.SSLCertVerificationError) or "CERTIFICATE_VERIFY_FAILED" in text:
        return f"SSL-certificaat niet vertrouwd ({text})"
    if isinstance(reason, ssl.SSLError):
        return f"SSL-fout ({text})"
    if isinstance(reason, (socket.timeout, TimeoutError)) or "timed out" in text:
        return "time-out (geen antwoord binnen de tijd; firewall of trage verbinding?)"
    if isinstance(reason, socket.gaierror):
        return f"servernaam niet gevonden (DNS): {text}"
    if isinstance(reason, ConnectionRefusedError):
        return "verbinding geweigerd (firewall of proxy?)"
    if isinstance(exc, (ValueError, UnicodeDecodeError)):
        return f"onverwacht antwoord, geen geldige JSON ({exc})"
    return f"{type(exc).__name__}: {text}"


def http_get(url, max_bytes, timeout):
    """GET -> (bytes, status, content_type). Raises on any problem."""
    req = urllib.request.Request(
        url, headers={"User-Agent": f"{APP_NAME}/{APP_VERSION}",
                      "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read(max_bytes + 1)
        status = getattr(resp, "status", 200)
        ctype = resp.headers.get("Content-Type", "")
    if len(raw) > max_bytes:
        raise ValueError("antwoord te groot")
    return raw, status, ctype


def fetch_calendar(year):
    """Download + parse the calendar of one year; None when unavailable."""
    url = CALENDAR_URL.format(year=int(year))
    try:
        raw, _status, _ctype = http_get(url, CALENDAR_MAX_BYTES, CALENDAR_TIMEOUT_SECONDS)
        entries = parse_calendar_json(raw.decode("utf-8"))
        NET_ERRORS.pop("calendar", None)
        return entries
    except NET_EXCEPTIONS as exc:
        NET_ERRORS["calendar"] = describe_net_error(exc)
        return None


# ---------------------------------------------------------------------------
# Locator lookup by callsign (QRZ.com XML service; needs a QRZ XML
# subscription). Only used when the operator asks for it on one QSO.
# ---------------------------------------------------------------------------

QRZ_URL = "https://xmldata.qrz.com/xml/current/"
QRZ_TIMEOUT_SECONDS = 15
QRZ_MAX_BYTES = 200_000
_QRZ_SESSION = {"key": None}


class QrzError(Exception):
    """A problem that can be shown to the operator as it is (Dutch text)."""


def parse_qrz_xml(text):
    """QRZ XML -> dict with the keys found (key, error, grid, call, ...).
    Tag names are matched without the XML namespace."""
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise QrzError(f"Onverwacht antwoord van QRZ.com ({exc})")
    found = {}
    for el in root.iter():
        tag = el.tag.rsplit("}", 1)[-1].lower()
        if el.text and el.text.strip() and tag not in found:
            found[tag] = el.text.strip()
    return found


def _qrz_get(params):
    url = QRZ_URL + "?" + urllib.parse.urlencode(params)
    raw, _status, _ctype = http_get(url, QRZ_MAX_BYTES, QRZ_TIMEOUT_SECONDS)
    return parse_qrz_xml(raw.decode("utf-8", "replace"))


def qrz_lookup_grid(callsign, username, password):
    """Locator of a callsign according to QRZ.com (upper case, 4 or 6 chars).
    Raises QrzError with a readable message; network problems propagate as
    NET_EXCEPTIONS so the caller can describe them."""
    callsign = (callsign or "").strip().upper()
    if not callsign:
        raise QrzError("Dit record heeft geen roepletter.")
    if not username or not password:
        raise QrzError("Vul eerst je QRZ.com-gegevens in bij Instellingen.")
    for _attempt in (1, 2):
        if not _QRZ_SESSION["key"]:
            login = _qrz_get({"username": username, "password": password,
                              "agent": f"{APP_NAME}-{APP_VERSION}"})
            if not login.get("key"):
                err = login.get("error", "")
                if "password" in err.lower() or "username" in err.lower():
                    raise QrzError("QRZ.com weigert de inlog: controleer gebruikersnaam "
                                   "en wachtwoord bij Instellingen.")
                raise QrzError("Inloggen bij QRZ.com is niet gelukt"
                               + (f": {err}" if err else "."))
            _QRZ_SESSION["key"] = login["key"]
        data = _qrz_get({"s": _QRZ_SESSION["key"], "callsign": callsign})
        err = data.get("error", "")
        if err:
            low = err.lower()
            if "timeout" in low or "invalid session" in low:
                _QRZ_SESSION["key"] = None   # log in again, once
                continue
            if "not found" in low:
                raise QrzError(f"{callsign} is niet gevonden bij QRZ.com.")
            if "subscription" in low or "not authorized" in low:
                raise QrzError("Voor opzoeken van locators heeft QRZ.com een "
                               "XML-abonnement nodig.")
            raise QrzError(f"QRZ.com meldt: {err}")
        grid = data.get("grid", "").strip().upper()
        if not is_valid_gridsquare(grid):
            raise QrzError(f"QRZ.com heeft voor {callsign} geen locator.")
        return grid
    raise QrzError("Inloggen bij QRZ.com is niet gelukt (sessie verlopen).")


class QrzNietIngesteld(QrzError):
    """No QRZ.com login filled in (and PSK Reporter had no answer either)."""


# ---------------------------------------------------------------------------
# Locator lookup via PSK Reporter (no account needed). PSK Reporter keeps the
# reception reports of the last 24 hours, including the locator the station
# configured in its own software; that is often more current than QRZ.com for
# portable or foreign stations. Tried first, QRZ.com is the fallback.
# Rules of the service (pskreporter.info/pskdev.html): data of 24 hours at most,
# do not poll, compression welcome; so: one small query per click, cached.
# ---------------------------------------------------------------------------

PSK_URL = "https://retrieve.pskreporter.info/query"
PSK_TIMEOUT_SECONDS = 20
PSK_MAX_BYTES = 4_000_000
PSK_WINDOW_SECONDS = 24 * 3600          # the most PSK Reporter can look back
PSK_MAX_DELTA_SECONDS = 6 * 3600        # report may differ this much from the QSO
PSK_CACHE_SECONDS = 300                 # same callsign: reuse the answer
PSK_MIN_GAP_SECONDS = 10                # never two queries closer together
PSK_REPORT_LIMIT = 1000
_PSK_CACHE = {}                         # callsign -> (monotonic time, reports)
_PSK_LAST = {"t": -1e9}
_psk_sleep = time.sleep


class PskError(Exception):
    """PSK Reporter gave no usable answer; text can be shown as it is."""


def parse_psk_xml(text):
    """PSK Reporter XML -> list of dicts with the attributes of every
    receptionReport element (attribute names as lower case keys)."""
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise PskError(f"Onverwacht antwoord van PSK Reporter ({exc})")
    reports = []
    for el in root.iter():
        if el.tag.rsplit("}", 1)[-1].lower() == "receptionreport":
            reports.append({k.lower(): v for k, v in el.attrib.items()})
    return reports


def _psk_fetch(callsign):
    """Reception reports of the last 24 hours in which `callsign` was sender or
    receiver. Raises PskError / NET_EXCEPTIONS."""
    now = time.monotonic()
    cached = _PSK_CACHE.get(callsign)
    if cached and now - cached[0] < PSK_CACHE_SECONDS:
        return cached[1]
    wait = PSK_MIN_GAP_SECONDS - (now - _PSK_LAST["t"])
    if wait > 0:
        _psk_sleep(wait)      # runs in the background thread; keeps the pace polite
    _PSK_LAST["t"] = time.monotonic()
    params = {"callsign": callsign, "flowStartSeconds": -PSK_WINDOW_SECONDS,
              "rronly": 1, "rptlimit": PSK_REPORT_LIMIT}
    req = urllib.request.Request(
        PSK_URL + "?" + urllib.parse.urlencode(params),
        headers={"User-Agent": f"{APP_NAME}/{APP_VERSION}", "Accept-Encoding": "gzip"})
    try:
        with urllib.request.urlopen(req, timeout=PSK_TIMEOUT_SECONDS) as resp:
            raw = resp.read(PSK_MAX_BYTES + 1)
            encoding = resp.headers.get("Content-Encoding", "")
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            raise PskError("PSK Reporter vraagt even te wachten (te vaak bevraagd).")
        raise PskError(f"PSK Reporter meldt een fout (HTTP {exc.code}).")
    if len(raw) > PSK_MAX_BYTES:
        raise PskError("Antwoord van PSK Reporter is te groot.")
    if "gzip" in encoding.lower():
        try:
            raw = gzip.GzipFile(fileobj=io.BytesIO(raw)).read(PSK_MAX_BYTES + 1)
        except (OSError, EOFError) as exc:
            raise PskError(f"Onleesbaar antwoord van PSK Reporter ({exc})")
        if len(raw) > PSK_MAX_BYTES:
            raise PskError("Antwoord van PSK Reporter is te groot.")
    reports = parse_psk_xml(raw.decode("utf-8", "replace"))
    _PSK_CACHE[callsign] = (now, reports)
    return reports


def psk_pick_grid(callsign, reports, qso_dt):
    """Locator of `callsign` from the report closest in time to the QSO.
    -> (grid, report_datetime, role) or None. role 'receiver' = the locator
    the station configured itself; 'sender' = the locator it transmitted.
    Reports further than PSK_MAX_DELTA_SECONDS from the QSO are ignored."""
    callsign = callsign.upper()
    qso_ts = qso_dt.timestamp()
    best = None
    for rep in reports:
        try:
            ts = int(rep.get("flowstartseconds", ""))
        except ValueError:
            continue
        delta = abs(ts - qso_ts)
        if delta > PSK_MAX_DELTA_SECONDS:
            continue
        for role in ("receiver", "sender"):
            if rep.get(role + "callsign", "").strip().upper() != callsign:
                continue
            grid = rep.get(role + "locator", "").strip().upper()
            if not is_valid_gridsquare(grid):
                continue
            key = (delta, 0 if role == "receiver" else 1)
            if best is None or key < best[0]:
                best = (key, grid, ts, role)
    if best is None:
        return None
    return best[1], datetime.fromtimestamp(best[2], tz=timezone.utc), best[3]


_CALL_SUFFIXES = {"P", "M", "MM", "AM", "QRP", "A", "B", "LH", "T", "R"}


def callsign_variants(callsign):
    """[exact callsign, home callsign]. 'ON/PD2PC' and 'PD2PC/P' both give
    'PD2PC' as second entry; a plain callsign gives just itself."""
    call = (callsign or "").strip().upper()
    out = [call] if call else []
    parts = [p for p in call.split("/") if p and p not in _CALL_SUFFIXES]
    parts = [p for p in parts if any(c.isdigit() for c in p)] or parts
    if parts:
        home = max(parts, key=len)
        if home != call and home not in out:
            out.append(home)
    return out


def _psk_lookup_variants(variants, qso_dt):
    """First PSK Reporter hit over the callsign variants, or None."""
    for var in variants:
        hit = psk_pick_grid(var, _psk_fetch(var), qso_dt)
        if hit:
            return hit + (var,)
    return None


def lookup_grid_online(callsign, qso_dt, username, password, now=None):
    """Locator for a callsign: PSK Reporter first (report near the QSO time),
    then QRZ.com. A callsign with a prefix or suffix (ON/PD2PC, PD2PC/P) is
    also tried as its home callsign. -> (grid, explanation in Dutch). Raises
    QrzError (also QrzNietIngesteld) or NET_EXCEPTIONS when QRZ.com is needed
    and fails."""
    variants = callsign_variants(callsign)
    if not variants:
        raise QrzError("Dit record heeft geen roepletter.")
    callsign = variants[0]
    now = now or datetime.now(timezone.utc)
    note = ""
    if qso_dt is None:
        note = "PSK Reporter overgeslagen: datum/tijd van het QSO ontbreekt."
    elif now - qso_dt > timedelta(seconds=PSK_WINDOW_SECONDS):
        note = ("PSK Reporter overgeslagen: het QSO is ouder dan 24 uur en "
                "PSK Reporter bewaart niet langer.")
    else:
        try:
            hit = _psk_lookup_variants(variants, qso_dt)
            if hit:
                grid, when, role, used = hit
                minutes = int(round((when - qso_dt).total_seconds() / 60))
                if minutes == 0:
                    verschil = "op het tijdstip van het QSO"
                elif abs(minutes) < 90:
                    verschil = f"{abs(minutes)} min {'na' if minutes > 0 else 'voor'} het QSO"
                else:
                    verschil = (f"{abs(minutes) / 60:.1f} uur "
                                f"{'na' if minutes > 0 else 'voor'} het QSO")
                wat = ("ingestelde locator van het station zelf" if role == "receiver"
                       else "door het station uitgezonden locator")
                als = f" als {used}" if used != callsign else ""
                return grid, (f"via PSK Reporter ({wat}{als}, rapport van "
                              f"{when:%H:%M} UTC, {verschil})")
            gezocht = " / ".join(variants)
            note = (f"Geen PSK Reporter-rapport van {gezocht} rond het QSO gevonden "
                    "(het station rapporteert niet, of niet in dit tijdvak).")
        except PskError as exc:
            note = str(exc)
        except NET_EXCEPTIONS as exc:
            note = "PSK Reporter niet bereikbaar: " + describe_net_error(exc)
    if not username or not password:
        raise QrzNietIngesteld(
            f"{note} Vul voor de terugval je QRZ.com-gegevens in bij Instellingen.")
    last_error = None
    for var in variants:
        try:
            grid = qrz_lookup_grid(var, username, password)
        except QrzError as exc:
            if "niet gevonden" in str(exc) and var != variants[-1]:
                last_error = exc
                continue
            raise QrzError(f"{note} {exc}".strip())
        als = f" (als {var})" if var != callsign else ""
        return grid, ("bij QRZ.com" + als + ". Let op: dat is het adres uit QRZ.com; "
                      "het station kan elders actief zijn geweest. " + note)
    raise QrzError(f"{note} {last_error}".strip())


# ---------------------------------------------------------------------------
# Update check against the GitHub releases of the project
# ---------------------------------------------------------------------------

RELEASE_API_URL = "https://api.github.com/repos/ieddev/ADIF-exporter/releases/latest"
RELEASE_PAGE_URL = "https://github.com/ieddev/ADIF-exporter/releases/latest"
RELEASE_DOWNLOAD_PREFIX = "https://github.com/ieddev/ADIF-exporter/releases/download/"
UPDATE_MAX_BYTES = 200_000_000


class UpdateError(Exception):
    """Readable (Dutch) problem with the update check."""


def parse_version(text):
    """'2026.12-1' or 'v2026.12-1' -> (2026, 12, 1); None when not of that form."""
    m = re.fullmatch(r"v?(\d+)\.(\d+)-(\d+)", (text or "").strip())
    return tuple(int(x) for x in m.groups()) if m else None


def parse_release_json(raw_text):
    """GitHub 'latest release' JSON -> {'tag', 'version', 'assets': [...]}.
    Only assets of our own repository's release downloads are kept."""
    try:
        data = json.loads(raw_text)
        tag = str(data["tag_name"])
    except (ValueError, KeyError, TypeError):
        raise UpdateError("Onverwacht antwoord van GitHub.")
    version = parse_version(tag)
    if version is None:
        raise UpdateError(f"Onbekend versienummer bij de nieuwste release: {tag}")
    assets = []
    for a in data.get("assets") or []:
        url = str(a.get("browser_download_url", ""))
        if not url.startswith(RELEASE_DOWNLOAD_PREFIX):
            continue
        digest = str(a.get("digest") or "")
        sha = digest.split(":", 1)[1].lower() if digest.lower().startswith("sha256:") else ""
        assets.append({"name": str(a.get("name", "")), "url": url,
                       "size": int(a.get("size") or 0), "sha256": sha})
    return {"tag": tag, "version": version, "assets": assets}


def fetch_latest_release():
    """Newest release of the project (raises UpdateError / NET_EXCEPTIONS)."""
    raw, _status, _ctype = http_get(RELEASE_API_URL, 500_000, 15)
    return parse_release_json(raw.decode("utf-8", "replace"))


def pick_update_asset(release, platform=None):
    """The file to download for this system: .exe on Windows, .deb on Linux."""
    platform = platform or sys.platform
    ext = ".exe" if platform.startswith("win") else ".deb" if platform.startswith("linux") else None
    if ext is None:
        return None
    for a in release["assets"]:
        if a["name"].lower().endswith(ext):
            return a
    return None


def download_file(url, dest, progress=None, timeout=30):
    """Download to dest; returns the SHA-256 (hex). progress(done, total)."""
    req = urllib.request.Request(url, headers={"User-Agent": f"{APP_NAME}/{APP_VERSION}"})
    digest = hashlib.sha256()
    done = 0
    with urllib.request.urlopen(req, timeout=timeout) as resp, open(dest, "wb") as out:
        total = int(resp.headers.get("Content-Length") or 0)
        while True:
            chunk = resp.read(65536)
            if not chunk:
                break
            done += len(chunk)
            if done > UPDATE_MAX_BYTES:
                raise ValueError("bestand te groot")
            out.write(chunk)
            digest.update(chunk)
            if progress:
                progress(done, total)
    return digest.hexdigest()


def connection_test():
    """Plain-text report of what happens when the program contacts the robot."""
    year = date.today().year
    lines = [f"{APP_NAME} v{APP_VERSION} -- verbindingstest",
             f"Python {sys.version.split()[0]}, {ssl.OPENSSL_VERSION}, "
             f"{'exe' if getattr(sys, 'frozen', False) else 'script'}",
             f"Proxy-instellingen: "
             f"{ {k: v for k, v in urllib.request.getproxies().items() if k in ('http', 'https')} or 'geen'}",
             ""]
    for label, url, limit in (
            ("Contestkalender", CALENDAR_URL.format(year=year), CALENDAR_MAX_BYTES),
            ("Uitslagen", RESULTS_URL.format(year=year), RESULTS_MAX_BYTES)):
        lines.append(f"{label}: {url}")
        started = time.time()
        try:
            raw, status, ctype = http_get(url, limit, 20)
            seconds = time.time() - started
            lines.append(f"  OK: HTTP {status}, {len(raw)} bytes, {seconds:.1f} s, {ctype}")
            try:
                json.loads(raw.decode("utf-8"))
                lines.append("  Antwoord is geldige JSON.")
            except (ValueError, UnicodeDecodeError) as exc:
                lines.append(f"  LET OP: geen geldige JSON ({exc}); begin: "
                             f"{raw[:80].decode('utf-8', 'replace')!r}")
        except NET_EXCEPTIONS as exc:
            seconds = time.time() - started
            lines.append(f"  MISLUKT na {seconds:.1f} s: {describe_net_error(exc)}")
        lines.append("")
    return "\n".join(lines)


CALENDAR_STATUS_LABELS = {"open": "open", "pending": "wacht op uitslag",
                          "closed": "afgerond"}


def contests_of_year(entries, year):
    """All calendar contests that start in `year`, in date order."""
    return sorted((e for e in entries or [] if e["start"].year == year),
                  key=lambda e: e["start"])


def upcoming_contests(calendars, now=None):
    """
    Contests one can still work on / export for: everything in the calendars
    that is not 'closed' (published). `calendars` is a list of entry lists.
    Entries without a status count when they have not ended yet.
    Sorted by start time.
    """
    now = now or datetime.now(timezone.utc)
    result = []
    for entries in calendars:
        for entry in entries or []:
            status = entry.get("status", "")
            if status == "closed":
                continue
            if not status and entry["end"] < now:
                continue
            result.append(entry)
    result.sort(key=lambda e: e["start"])
    return result


def calendar_entry_for_date(entries, day):
    """The calendar contest that starts on UTC date `day`, or None."""
    for entry in entries or []:
        if entry["start"].date() == day:
            return entry
    return None


# ---------------------------------------------------------------------------
# Published results of the contest robot ("Mijn resultaten")
# ---------------------------------------------------------------------------

RESULTS_URL = "https://contestrobot.pe1itr.com/api/contest-results.php?year={year}&type=DIGIACTIVI"
RESULTS_MAX_BYTES = 20_000_000
RESULT_BAND_NAMES = {"144 MHz": "2m", "432 MHz": "70cm", "1.3 GHz": "23cm",
                     "1296 MHz": "23cm"}


def parse_results_json(text):
    """Contest-results JSON -> list of contest dicts (raises ValueError if not JSON)."""
    data = json.loads(text)
    contests = data.get("contests") if isinstance(data, dict) else None
    return contests if isinstance(contests, list) else []


def fetch_results(year):
    """Published DIGIACTIVI results of one year; None when unavailable."""
    url = RESULTS_URL.format(year=int(year))
    try:
        raw, _status, _ctype = http_get(url, RESULTS_MAX_BYTES, 20)
        contests = parse_results_json(raw.decode("utf-8"))
        NET_ERRORS.pop("results", None)
        return contests
    except NET_EXCEPTIONS as exc:
        NET_ERRORS["results"] = describe_net_error(exc)
        return None


def extract_my_results(contests, callsign):
    """
    The rows of `callsign` in the published results, oldest first.
    Rows without a score (unranked sections such as X) are skipped.
    Each item: contest dict + band ('2m'...), section, rank, of (rows in the
    section), qsos, locators, score, best_dx_call, best_dx_km, modes.
    """
    call = (callsign or "").strip().upper()
    found = []
    if not call:
        return found
    for contest in contests or []:
        if not isinstance(contest, dict):
            continue
        start = _parse_iso_utc(contest.get("starts_at"))
        end = _parse_iso_utc(contest.get("ends_at"))
        if start is None or end is None:
            continue
        stats = contest.get("statistics") if isinstance(contest.get("statistics"), dict) else {}
        for group in contest.get("groups") or []:
            rows = group.get("rows") or []
            for row in rows:
                if str(row.get("callsign") or "").strip().upper() != call:
                    continue
                if row.get("score") is None:
                    continue
                found.append({
                    "contest": contest,
                    "group": group,
                    "start": start,
                    "end": end,
                    "band": RESULT_BAND_NAMES.get(group.get("band"), group.get("band") or ""),
                    "section": group.get("section") or "",
                    "rank": row.get("rank"),
                    "of": len(rows),
                    "qsos": row.get("qsos"),
                    "locators": row.get("locators"),
                    "score": row.get("score"),
                    "best_dx_call": row.get("best_dx_call") or "",
                    "best_dx_km": row.get("best_dx_km"),
                    "modes": row.get("modes") or "",
                    "participants": stats.get("participant_count"),
                })
    found.sort(key=lambda r: r["start"])
    return found


def local_score_for(records, band, start, end, settings):
    """Score the exporter computes from the local log for one contest, or None."""
    selected, _unc, _bad = select_records(records, band, start, end)
    if not selected:
        return None
    exported = [apply_settings_to_record(r, settings) for r in selected]
    return calculate_grid_score(exported)[2]


def default_contest_window_utc(day):
    """
    (start_hour, end_hour) in UTC for the DDAC on `day`:
    (17, 20) in summer time, (18, 21) in winter time.
    This is the single place to hook in the contest calendar of the
    contest robot once that endpoint is available.
    """
    offset = 2 if is_dutch_summer_time(day) else 1
    return (CONTEST_LOCAL_START_HOUR - offset, CONTEST_LOCAL_END_HOUR - offset)


# ---------------------------------------------------------------------------
# Settings application + validation
# ---------------------------------------------------------------------------

def apply_settings_to_record(record, settings):
    """
    Return a NEW dict: the record's own export fields, with
    STATION_CALLSIGN and OPERATOR overwritten from the current
    settings/main-screen values. The source log rarely has a reliable
    OPERATOR value (and sometimes a stray trailing space on
    STATION_CALLSIGN), so the operator-entered values always win.
    """
    out = {}
    for field in EXPORT_FIELDS:
        out[field] = (record.get(field) or "").strip()
    # SUBMODE / QSO_COMPLETE: carried over unchanged, only when present.
    for field in PASSTHROUGH_FIELDS:
        value = (record.get(field) or "").strip()
        if value:
            out[field] = value
    out["station_callsign"] = settings["station_callsign"].strip()
    out["operator"] = settings["operator"].strip()
    out["band"] = record_band(out)
    return out


def missing_fields(record):
    missing = []
    for field in REQUIRED_FIELDS:
        value = record.get(field, "")
        if value is None or not str(value).strip():
            missing.append(field)
    # BAND or FREQ: one of the two is enough.
    if not has_band_info(record):
        missing.append(BAND_OR_FREQ_LABEL)
    return missing


def is_valid_gridsquare(value):
    if not value:
        return False
    return bool(GRIDSQUARE_PATTERN.match(value.strip()))


def validate_record(record):
    """
    Returns {"missing": [...], "bad_gridsquare": bool,
    "band_freq_conflict": bool, "ok": bool}.
    "ok" is True only when nothing is missing, the gridsquare format is
    valid AND BAND and FREQ (when both given) agree with each other.
    """
    missing = missing_fields(record)
    grid = record.get("gridsquare", "")
    bad_grid = "gridsquare" not in missing and not is_valid_gridsquare(grid)
    conflict = band_freq_conflict(record)
    return {
        "missing": missing,
        "bad_gridsquare": bad_grid,
        "band_freq_conflict": conflict,
        "ok": not missing and not bad_grid and not conflict,
    }


def counts_for_score(record):
    """QSO_COMPLETE=N / NIL is excluded by the contest robot."""
    flag = (record.get("qso_complete") or "").strip().upper()
    return flag not in EXCLUDING_QSO_COMPLETE


def calculate_grid_score(records):
    """
    Contest-style scoring: unique worked stations multiplied by the number
    of unique 4-character grid locators (e.g. "JO32" out of "JO32AB").

    A station worked more than once counts once (all QSOs still stay in
    the export -- score and export are handled separately). QSOs marked
    QSO_COMPLETE=N/NIL do not count. Records without a usable gridsquare
    still count as a station but add no locator. Only valid Maidenhead
    locators count (not placeholders like ZZ00).

    Returns (unique_stations, unique_grid_count, score, sorted_grids).
    """
    stations = set()
    grids = set()
    for r in records:
        if not counts_for_score(r):
            continue
        call = (r.get("call") or "").strip().upper()
        if not call:
            continue
        stations.add(call)
        grid = (r.get("gridsquare") or "").strip().upper()
        # Only real Maidenhead locators count; placeholders such as "ZZ00"
        # or an empty field add no locator (the robot ignores them too).
        if is_valid_gridsquare(grid):
            grids.add(grid[:4])

    unique_grid_count = len(grids)
    score = len(stations) * unique_grid_count

    return len(stations), unique_grid_count, score, sorted(grids)


def score_breakdown(records):
    """(qsos_in_export, duplicates, excluded_by_qso_complete) for display."""
    excluded = sum(1 for r in records if not counts_for_score(r))
    counted = [r for r in records if counts_for_score(r)]
    calls = {(r.get("call") or "").strip().upper() for r in counted}
    calls.discard("")
    duplicates = len(counted) - len(calls)
    return len(records), max(duplicates, 0), excluded


def compute_statistics(records, band, utc_start, utc_end):
    """
    QSO counts and unique worked callsigns for one band, both over the
    whole log and within the selected UTC window. Callsigns are compared
    upper-case and trimmed (portable suffixes like /P count as distinct).
    Returns {"log": (qsos, calls), "window": (qsos, calls)}.
    """
    in_band = filter_by_band(records, band)
    in_window = filter_by_utc_window(in_band, utc_start, utc_end)

    def count(recs):
        calls = {(r.get("call") or "").strip().upper() for r in recs}
        calls.discard("")
        return len(recs), len(calls)

    return {"log": count(in_band), "window": count(in_window)}


# ---------------------------------------------------------------------------
# Export writer
# ---------------------------------------------------------------------------

def _is_ascii(value):
    try:
        value.encode("ascii")
        return True
    except UnicodeEncodeError:
        return False


def _adif_field(name, value):
    value = "" if value is None else str(value)
    byte_len = len(value.encode("utf-8"))
    return f"<{name.upper()}:{byte_len}>{value}"


def build_export_filename(band, qso_date_adif):
    """DDAC_EXP_<band>_<DDMMYYYY>.adi, e.g. DDAC_EXP_2m_10102026"""
    dt = datetime.strptime(qso_date_adif, DATE_FMT_ADIF)
    return f"DDAC_EXP_{band}_{dt.strftime(DATE_FMT_FILENAME)}.adi"


def write_export_file(export_records, out_path, settings, band):
    """
    export_records: list of dicts already settings-applied, already the
    exact set being exported (callers decide filtering).
    The records are sorted chronologically HERE, right before writing, so
    the earliest QSO really is the first record in the file; that first
    record gets the extra MY_GRIDSQUARE / TX_PWR / MY_ANTENNA(_INTL)
    fields (the contest robot reads them from the first QSO record).
    """
    if not export_records:
        raise ValueError("Geen records om te exporteren.")

    export_records = sort_records(export_records)

    band_settings = settings["bands"].get(band, {"tx_pwr": "", "antenna": ""})
    my_grid = settings["my_gridsquare"].strip()
    tx_pwr = band_settings.get("tx_pwr", "").strip()
    antenna = band_settings.get("antenna", "").strip()

    lines = []
    lines.append(f"DDAC contest export -- generated by {APP_NAME} v{APP_VERSION}")
    lines.append(_adif_field("ADIF_VER", "3.1.4"))
    lines.append(_adif_field("PROGRAMID", APP_NAME))
    lines.append(_adif_field("PROGRAMVERSION", APP_VERSION))
    lines.append("<EOH>")
    lines.append("")

    for idx, rec in enumerate(export_records):
        field_parts = []
        for field in WRITE_ORDER:
            value = rec.get(field, "")
            if field in WRITE_ONLY_IF_FILLED and not value:
                continue  # optional: leave the field out entirely
            adif_name = (EXPORT_FIELD_ADIF_NAMES.get(field)
                         or PASSTHROUGH_ADIF_NAMES[field])
            field_parts.append(_adif_field(adif_name, value))

        if idx == 0:
            if my_grid:
                field_parts.append(_adif_field("MY_GRIDSQUARE", my_grid))
            if tx_pwr:
                field_parts.append(_adif_field("TX_PWR", tx_pwr))
            if antenna:
                antenna_tag = "MY_ANTENNA" if _is_ascii(antenna) else "MY_ANTENNA_INTL"
                field_parts.append(_adif_field(antenna_tag, antenna))

        lines.append(" ".join(field_parts) + " <EOR>")

    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    return 0


# ---------------------------------------------------------------------------
# GUI
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Look & feel (same colour language as AX25Chat: blue header band, white
# cards on a light grey page, flat buttons; light and dark variant)
# ---------------------------------------------------------------------------

PALETTES = {
    "light": {
        "bg": "#f6f7f9", "kaart": "#ffffff", "tekst": "#1b1f24", "zacht": "#5b6470",
        "lijn": "#dde1e6", "blauw": "#1d4f91", "blauw_z": "#e8eef8", "knop": "#1d4f91",
        "knop_hover": "#173f75", "kop": "#1d4f91", "kop_pill": "#3a68a6",
        "kop_tekst": "#ffffff", "kop_zacht": "#d5e0f2",
        "rood": "#b3261e", "rood_z": "#fbe9e7", "rood_sterk": "#f4c3bd",
        "groen": "#1e7a3a", "groen_z": "#e6f4ea", "oranje": "#a85d00",
        "selectie_tekst": "#ffffff",
    },
    "dark": {
        "bg": "#14171b", "kaart": "#1d2126", "tekst": "#e8eaed", "zacht": "#a0a8b3",
        "lijn": "#30353c", "blauw": "#8ab4f8", "blauw_z": "#1c2a40", "knop": "#3d6fb6",
        "knop_hover": "#4b80c9", "kop": "#173a6b", "kop_pill": "#2c5189",
        "kop_tekst": "#ffffff", "kop_zacht": "#c3d3ee",
        "rood": "#f28b82", "rood_z": "#3b1d1b", "rood_sterk": "#5c2a27",
        "groen": "#81c995", "groen_z": "#16301f", "oranje": "#f6ae55",
        "selectie_tekst": "#ffffff",
    },
}
THEME = dict(PALETTES["light"])  # the palette currently in use

# Accent colours the user can choose (Weergave > Kleur). Each one overrides
# only the accent entries of the light / dark palette; everything else
# (backgrounds, text, red/green status colours) stays the same.
ACCENT_KEYS = ("blauw", "knop", "knop_hover", "kop", "kop_pill", "blauw_z", "kop_zacht")
ACCENTS = {
    "blauw": ("Blauw", {
        "light": ("#1d4f91", "#1d4f91", "#173f75", "#1d4f91", "#3a68a6", "#e8eef8", "#d5e0f2"),
        "dark": ("#8ab4f8", "#3d6fb6", "#4b80c9", "#173a6b", "#2c5189", "#1c2a40", "#c3d3ee"),
    }),
    "groen": ("Groen", {
        "light": ("#1b6e4a", "#1b6e4a", "#14563a", "#1b6e4a", "#3f8a68", "#e6f3ec", "#d2eadd"),
        "dark": ("#7fd1a3", "#2f8a5f", "#3a9d6f", "#14432f", "#25644a", "#17302a", "#bfe3d0"),
    }),
    "oranje": ("Oranje", {
        "light": ("#b45309", "#b45309", "#92400e", "#b45309", "#d0762a", "#fdf0e3", "#fbe2c8"),
        "dark": ("#f6ae55", "#c2660e", "#d4781f", "#6b3508", "#8e4c12", "#33230f", "#f3d3ae"),
    }),
    "paars": ("Paars", {
        "light": ("#5b3fa3", "#5b3fa3", "#47318a", "#5b3fa3", "#7a60b8", "#eee9f8", "#e0d8f3"),
        "dark": ("#c4b0f5", "#6f52bd", "#8064cf", "#3a2870", "#55409a", "#251d3a", "#d6cbf1"),
    }),
    "antraciet": ("Antraciet", {
        "light": ("#3b4450", "#3b4450", "#2a313a", "#3b4450", "#5b6573", "#eceef1", "#d9dde2"),
        "dark": ("#b8c2cf", "#55606e", "#66727f", "#2a2f36", "#424a55", "#23282e", "#c5ccd6"),
    }),
}
DEFAULT_ACCENT = "blauw"


def system_prefers_dark():
    """True when the operating system is set to a dark theme (Windows and
    GNOME/GTK; anything else, or any problem, counts as light)."""
    try:
        if sys.platform.startswith("win"):
            import winreg
            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
            return winreg.QueryValueEx(key, "AppsUseLightTheme")[0] == 0
        if sys.platform.startswith("linux"):
            import subprocess
            out = subprocess.run(
                ["gsettings", "get", "org.gnome.desktop.interface", "color-scheme"],
                capture_output=True, text=True, timeout=1).stdout
            return "dark" in out.lower()
    except Exception:
        pass
    return False


def resolve_theme(mode):
    if mode == "dark":
        return "dark"
    if mode == "light":
        return "light"
    return "dark" if system_prefers_dark() else "light"


def ui_font_family():
    return "Segoe UI" if sys.platform.startswith("win") else "TkDefaultFont"


def apply_theme(root, mode, accent=DEFAULT_ACCENT):
    """Select the palette and (re)configure all ttk styles. Safe to call
    again while the window is open (ttk widgets follow immediately)."""
    import tkinter.font as tkfont
    name = resolve_theme(mode)
    THEME.clear()
    THEME.update(PALETTES[name])
    if accent not in ACCENTS:
        accent = DEFAULT_ACCENT
    THEME.update(dict(zip(ACCENT_KEYS, ACCENTS[accent][1][name])))
    c = THEME
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass
    family = ui_font_family()
    for fname in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
        try:
            f = tkfont.nametofont(fname)
            if family != "TkDefaultFont":
                f.configure(family=family)
            f.configure(size=10)
        except tk.TclError:
            pass
    bold = (family, 10, "bold")

    root.configure(background=c["kaart"])
    for pattern, value in (("*Toplevel.background", c["kaart"]),
                           ("*Text.background", c["bg"]), ("*Text.foreground", c["tekst"]),
                           ("*Text.relief", "flat"), ("*Text.highlightThickness", 1),
                           ("*Text.highlightBackground", c["lijn"]),
                           ("*Text.insertBackground", c["tekst"]),
                           ("*Text.padX", 8), ("*Text.padY", 6),
                           ("*Menu.background", c["kaart"]), ("*Menu.foreground", c["tekst"]),
                           ("*Menu.activeBackground", c["blauw_z"]),
                           ("*Menu.activeForeground", c["blauw"]),
                           ("*Menu.relief", "flat")):
        root.option_add(pattern, value)

    style.configure(".", background=c["kaart"], foreground=c["tekst"],
                    bordercolor=c["lijn"], lightcolor=c["kaart"], darkcolor=c["kaart"],
                    troughcolor=c["bg"], focuscolor=c["blauw"], selectbackground=c["blauw"],
                    selectforeground=c["selectie_tekst"])
    style.configure("TFrame", background=c["kaart"])
    style.configure("TLabel", background=c["kaart"], foreground=c["tekst"])
    style.configure("Zacht.TLabel", background=c["kaart"], foreground=c["zacht"])
    style.configure("Fout.TLabel", background=c["kaart"], foreground=c["rood"])
    style.configure("Goed.TLabel", background=c["kaart"], foreground=c["groen"])
    style.configure("Titel.TLabel", background=c["kaart"], foreground=c["tekst"],
                    font=(family, 14, "bold"))
    style.configure("Sectie.TLabel", background=c["kaart"], foreground=c["blauw"], font=bold)
    style.configure("Page.TFrame", background=c["kaart"])
    style.configure("Page.TLabel", background=c["kaart"], foreground=c["zacht"])
    style.configure("Score.TLabel", background=c["kaart"], foreground=c["blauw"],
                    font=(family, 11, "bold"))
    style.configure("TLabelframe", background=c["kaart"], bordercolor=c["lijn"],
                    lightcolor=c["lijn"], darkcolor=c["lijn"], relief="solid",
                    borderwidth=1)
    style.configure("TLabelframe.Label", background=c["kaart"], foreground=c["blauw"],
                    font=bold)
    # Cards on the grey page of the main window: the title sits on the page colour.
    style.configure("Kaart.TLabelframe", background=c["kaart"], bordercolor=c["lijn"],
                    lightcolor=c["lijn"], darkcolor=c["lijn"], relief="solid", borderwidth=1)
    style.configure("Kaart.TLabelframe.Label", background=c["kaart"], foreground=c["blauw"],
                    font=bold)
    style.configure("TCheckbutton", background=c["kaart"], foreground=c["tekst"])
    style.configure("TRadiobutton", background=c["kaart"], foreground=c["tekst"])
    style.map("TCheckbutton", background=[("active", c["kaart"])])
    style.map("TRadiobutton", background=[("active", c["kaart"])])
    style.configure("TSeparator", background=c["lijn"])
    style.configure("TNotebook", background=c["kaart"], bordercolor=c["lijn"],
                    lightcolor=c["lijn"], darkcolor=c["lijn"], tabmargins=(0, 0, 0, 0))
    style.configure("TNotebook.Tab", background=c["bg"], foreground=c["zacht"],
                    padding=(16, 8), bordercolor=c["lijn"], lightcolor=c["bg"],
                    darkcolor=c["bg"], font=(family, 10))
    style.map("TNotebook.Tab", background=[("selected", c["kaart"])],
              foreground=[("selected", c["blauw"])],
              lightcolor=[("selected", c["kaart"])], darkcolor=[("selected", c["kaart"])])

    style.configure("TButton", background=c["knop"], foreground="#ffffff",
                    bordercolor=c["knop"], lightcolor=c["knop"], darkcolor=c["knop"],
                    relief="flat", borderwidth=1, padding=(14, 6), font=bold,
                    focuscolor=c["knop"])
    style.map("TButton",
              background=[("disabled", c["lijn"]), ("pressed", c["knop_hover"]),
                          ("active", c["knop_hover"])],
              bordercolor=[("disabled", c["lijn"]), ("active", c["knop_hover"])],
              lightcolor=[("disabled", c["lijn"]), ("active", c["knop_hover"])],
              darkcolor=[("disabled", c["lijn"]), ("active", c["knop_hover"])],
              foreground=[("disabled", c["zacht"])])
    style.configure("Licht.TButton", background=c["kaart"], foreground=c["blauw"],
                    bordercolor=c["lijn"], lightcolor=c["kaart"], darkcolor=c["kaart"],
                    relief="solid", borderwidth=1, padding=(12, 5), font=(family, 10),
                    focuscolor=c["kaart"])
    style.map("Licht.TButton",
              background=[("disabled", c["kaart"]), ("pressed", c["blauw_z"]),
                          ("active", c["blauw_z"])],
              bordercolor=[("active", c["blauw"])],
              lightcolor=[("active", c["blauw_z"])], darkcolor=[("active", c["blauw_z"])],
              foreground=[("disabled", c["zacht"])])

    for entry in ("TEntry", "TCombobox", "TSpinbox"):
        style.configure(entry, fieldbackground=c["bg"], foreground=c["tekst"],
                        background=c["kaart"], bordercolor=c["lijn"],
                        lightcolor=c["lijn"], darkcolor=c["lijn"], insertcolor=c["tekst"],
                        arrowcolor=c["zacht"], padding=4, selectbackground=c["blauw"],
                        selectforeground=c["selectie_tekst"])
        style.map(entry, bordercolor=[("focus", c["blauw"])],
                  lightcolor=[("focus", c["blauw"])], darkcolor=[("focus", c["blauw"])],
                  fieldbackground=[("readonly", c["bg"]), ("disabled", c["kaart"])],
                  foreground=[("disabled", c["zacht"])])
    root.option_add("*TCombobox*Listbox.background", c["kaart"])
    root.option_add("*TCombobox*Listbox.foreground", c["tekst"])
    root.option_add("*TCombobox*Listbox.selectBackground", c["blauw"])
    root.option_add("*TCombobox*Listbox.selectForeground", c["selectie_tekst"])

    style.configure("Treeview", background=c["kaart"], fieldbackground=c["kaart"],
                    foreground=c["tekst"], bordercolor=c["lijn"], lightcolor=c["lijn"],
                    darkcolor=c["lijn"], rowheight=24, borderwidth=1, relief="solid")
    style.map("Treeview", background=[("selected", c["blauw"])],
              foreground=[("selected", c["selectie_tekst"])])
    style.configure("Treeview.Heading", background=c["blauw_z"], foreground=c["blauw"],
                    relief="flat", borderwidth=0, padding=(6, 6), font=bold)
    style.map("Treeview.Heading", background=[("active", c["lijn"])])
    style.configure("TScrollbar", background=c["lijn"], troughcolor=c["bg"],
                    bordercolor=c["bg"], lightcolor=c["lijn"], darkcolor=c["lijn"],
                    arrowcolor=c["zacht"], relief="flat", borderwidth=0, arrowsize=14)
    style.map("TScrollbar", background=[("active", c["zacht"])])
    return name


def style_tree_tags(tree):
    """Row colours of a Treeview in the current palette."""
    c = THEME
    tree.tag_configure("bad", background=c["rood_z"])
    tree.tag_configure("first", background=c["blauw_z"])
    tree.tag_configure("first_bad", background=c["rood_sterk"])
    tree.tag_configure("me", background=c["blauw_z"])
    tree.tag_configure("past", foreground=c["zacht"])


class SettingsDialog(tk.Toplevel):
    def __init__(self, master, settings, on_saved):
        super().__init__(master)
        self.settings = settings
        self.on_saved = on_saved
        self.title(f"Instellingen - {APP_NAME}")
        self.resizable(False, False)
        self.transient(master)

        outer = ttk.Frame(self, padding=(16, 16, 16, 12))
        outer.pack(fill="both", expand=True)
        notebook = ttk.Notebook(outer)
        notebook.pack(fill="both", expand=True)
        tab_station = ttk.Frame(notebook, padding=14)
        tab_banden = ttk.Frame(notebook, padding=14)
        notebook.add(tab_station, text="Station & logbestand")
        notebook.add(tab_banden, text="Banden")
        frame = tab_station

        row = 0
        ttk.Label(frame, text="Algemeen", style="Sectie.TLabel").grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(0, 6))
        row += 1

        self.var_station = tk.StringVar(value=settings["station_callsign"])
        self.var_operator = tk.StringVar(value=settings["operator"])
        self.var_grid = tk.StringVar(value=settings["my_gridsquare"])

        for label, var in (
            ("Callsign: ", self.var_station),
            ("Operator (opt): ", self.var_operator),
            ("Eigen Gridlocator: ", self.var_grid),
        ):
            ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", pady=3)
            ttk.Entry(frame, textvariable=var, width=20).grid(row=row, column=1, sticky="w", pady=3)
            row += 1

        ttk.Separator(frame, orient="horizontal").grid(
            row=row, column=0, columnspan=4, sticky="ew", pady=10)
        row += 1

        ttk.Label(frame, text="Logbestand(en) -- meerdere bestanden worden samengevoegd",
                  style="Sectie.TLabel").grid(
            row=row, column=0, columnspan=4, sticky="w", pady=(0, 6))
        row += 1
        self.var_adif = tk.StringVar(value=settings.get("last_adif_path", ""))
        ttk.Entry(frame, textvariable=self.var_adif, width=48).grid(
            row=row, column=0, columnspan=2, sticky="w", pady=3)
        ttk.Button(frame, text="Bladeren...", style="Licht.TButton",
                   command=lambda: self._pick_logs(add=False)).grid(
            row=row, column=2, padx=(8, 0))
        ttk.Button(frame, text="Toevoegen...", style="Licht.TButton",
                   command=lambda: self._pick_logs(add=True)).grid(
            row=row, column=3, padx=(6, 0))
        row += 1

        ttk.Separator(frame, orient="horizontal").grid(
            row=row, column=0, columnspan=4, sticky="ew", pady=10)
        row += 1

        ttk.Label(frame, text="Locator opzoeken (QRZ.com, optioneel)",
                  style="Sectie.TLabel").grid(
            row=row, column=0, columnspan=4, sticky="w", pady=(0, 6))
        row += 1
        self.var_qrz_user = tk.StringVar(value=settings.get("qrz_username", ""))
        self.var_qrz_pass = tk.StringVar(value=settings.get("qrz_password", ""))
        for label, var, hide in (("QRZ.com gebruikersnaam: ", self.var_qrz_user, False),
                                 ("QRZ.com wachtwoord: ", self.var_qrz_pass, True)):
            ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", pady=3)
            ttk.Entry(frame, textvariable=var, width=20, show="*" if hide else "").grid(
                row=row, column=1, sticky="w", pady=3)
            row += 1
        ttk.Label(frame, text="Een ontbrekende locator (bijv. ZZ00) wordt eerst bij PSK Reporter gezocht\n"
                              "(geen account nodig, alleen QSO's van de laatste 24 uur) en anders\n"
                              "bij QRZ.com. Voor QRZ.com is een XML-abonnement nodig; het wachtwoord\n"
                              "wordt in het instellingenbestand op deze computer bewaard (niet versleuteld).",
                  style="Zacht.TLabel", justify="left").grid(
            row=row, column=0, columnspan=4, sticky="w", pady=(2, 0))
        row += 1

        # Second tab: bands
        frame = tab_banden
        row = 0
        ttk.Label(frame, text="Banden waaraan je meedoet",
                  style="Sectie.TLabel").grid(
            row=row, column=0, columnspan=4, sticky="w", pady=(0, 4))
        row += 1
        active_frame = ttk.Frame(frame)
        active_frame.grid(row=row, column=0, columnspan=4, sticky="w")
        self.active_vars = {}
        for b in BANDS:
            var = tk.BooleanVar(value=b in settings.get("active_bands", BANDS))
            ttk.Checkbutton(active_frame, text=b, variable=var,
                            command=self._sync_band_rows).pack(side="left", padx=(0, 14))
            self.active_vars[b] = var
        row += 1
        ttk.Label(frame, text="Vink alleen de banden aan waarop je mag uitkomen en wilt "
                              "meedoen.\nBandkeuze en contestlijst worden daarop aangepast.",
                  style="Zacht.TLabel", justify="left").grid(
            row=row, column=0, columnspan=4, sticky="w", pady=(4, 0))
        row += 1

        ttk.Separator(frame, orient="horizontal").grid(
            row=row, column=0, columnspan=4, sticky="ew", pady=10)
        row += 1

        ttk.Label(frame, text="Per band: vermogen & antenne",
                  style="Sectie.TLabel").grid(
            row=row, column=0, columnspan=4, sticky="w", pady=(0, 6))
        row += 1

        ttk.Label(frame, text="Band").grid(row=row, column=0, sticky="w")
        ttk.Label(frame, text="Vermogen").grid(row=row, column=1, sticky="w")
        ttk.Label(frame, text="Antenne").grid(row=row, column=2, sticky="w")
        row += 1

        self.band_vars = {}
        self.band_entries = {}
        for b in BANDS:
            band_settings = settings["bands"].get(b, {"tx_pwr": "", "antenna": ""})
            v_pwr = tk.StringVar(value=band_settings.get("tx_pwr", ""))
            v_ant = tk.StringVar(value=band_settings.get("antenna", ""))
            ttk.Label(frame, text=b).grid(row=row, column=0, sticky="w", pady=3)
            e_pwr = ttk.Entry(frame, textvariable=v_pwr, width=10)
            e_pwr.grid(row=row, column=1, sticky="w", padx=4)
            e_ant = ttk.Entry(frame, textvariable=v_ant, width=22)
            e_ant.grid(row=row, column=2, sticky="w", padx=4)
            self.band_vars[b] = (v_pwr, v_ant)
            self.band_entries[b] = (e_pwr, e_ant)
            row += 1
        self._sync_band_rows()

        btn_frame = ttk.Frame(outer)
        btn_frame.pack(fill="x", pady=(12, 0))
        ttk.Button(btn_frame, text="Annuleren", style="Licht.TButton", command=self.destroy).pack(side="right", padx=(6, 0))
        ttk.Button(btn_frame, text="Opslaan", command=self.save).pack(side="right")

        self.center_over(master)
        # Only grab input focus once every widget is actually built and
        # the window has been drawn -- grabbing earlier can leave the
        # window rendered blank on some platforms until the user
        # interacts with it (a known Tk timing quirk).
        self.update()
        self.lift()
        self.focus_force()
        self.grab_set()

    def _sync_band_rows(self):
        """Power/antenna fields are only editable for bands you take part in."""
        for b, (e_pwr, e_ant) in self.band_entries.items():
            state = "normal" if self.active_vars[b].get() else "disabled"
            e_pwr.configure(state=state)
            e_ant.configure(state=state)

    def center_over(self, master):
        center_over_parent(self, master)

    def _pick_logs(self, add):
        """Choose logfile(s) (several at once); 'add' keeps the ones already listed."""
        paths = filedialog.askopenfilenames(
            parent=self, title="Voeg ADIF-bestand(en) toe" if add else "Kies ADIF-bestand(en)",
            filetypes=[("ADIF-bestanden", "*.adi *.adif"), ("Alle bestanden", "*.*")])
        if not paths:
            return
        current = split_paths(self.var_adif.get()) if add else []
        for p in paths:
            if p not in current:
                current.append(p)
        self.var_adif.set(join_paths(current))

    def save(self):
        active = [b for b in BANDS if self.active_vars[b].get()]
        if not active:
            messagebox.showerror(APP_NAME, "Vink minstens één band aan.", parent=self)
            return
        if not self.var_station.get().strip():
            messagebox.showerror(APP_NAME, "Vul je roepnaam in.", parent=self)
            return
        grid = self.var_grid.get().strip()
        if not is_valid_gridsquare(grid):
            messagebox.showerror(
                APP_NAME,
                "Vul je eigen gridsquare in met een geldig formaat (bv. JO32 of JO32CD).",
                parent=self)
            return
        self.settings["station_callsign"] = self.var_station.get().strip()
        self.settings["operator"] = self.var_operator.get().strip()
        self.settings["my_gridsquare"] = self.var_grid.get().strip()
        self.settings["last_adif_path"] = self.var_adif.get().strip()
        self.settings["qrz_username"] = self.var_qrz_user.get().strip()
        self.settings["qrz_password"] = self.var_qrz_pass.get()
        _QRZ_SESSION["key"] = None   # new login data -> log in again
        self.settings["active_bands"] = active
        for b, (v_pwr, v_ant) in self.band_vars.items():
            self.settings["bands"][b]["tx_pwr"] = v_pwr.get().strip()
            self.settings["bands"][b]["antenna"] = v_ant.get().strip()
        if save_settings(self.settings):
            self.on_saved()
            self.destroy()


# Fields the operator may edit by hand on a QSO row. STATION_CALLSIGN and
# OPERATOR are deliberately left out here -- those always come from the
# main screen/settings (see apply_settings_to_record), so editing them per
# row would be undone on the next load anyway.
EDITABLE_FIELDS = [f for f in EXPORT_FIELDS if f not in ("station_callsign", "operator")]

EDITABLE_FIELD_LABELS = {
    "call": "Call",
    "qso_date": "Datum (JJJJMMDD)",
    "time_on": "Tijd (UUMMSS of UUMM)",
    "band": "Band",
    "freq": "Frequentie",
    "mode": "Mode",
    "rst_sent": "RST verzonden",
    "rst_rcvd": "RST ontvangen",
    "gridsquare": "Gridsquare",
}


class EditRecordDialog(tk.Toplevel):
    """
    Opened by double-clicking a row in the results grid. Lets the
    operator correct a single QSO's fields by hand (e.g. fill in a
    gridsquare that's missing from the source log) without having to
    edit the ADIF file itself and reload. Re-validates live as you type
    so you can see immediately whether the fix is accepted.
    """

    def __init__(self, master, record, on_saved, settings=None, on_open_settings=None):
        super().__init__(master)
        self.record = record
        self.on_saved = on_saved
        self.settings = settings or {}
        self.on_open_settings = on_open_settings
        self.btn_lookup = None
        self.title("QSO corrigeren")
        self.resizable(False, False)
        self.transient(master)

        frame = ttk.Frame(self, padding=16)
        frame.pack(fill="both", expand=True)

        self.vars = {}
        row = 0
        for field in EDITABLE_FIELDS:
            ttk.Label(frame, text=EDITABLE_FIELD_LABELS[field] + ":").grid(
                row=row, column=0, sticky="w", pady=3)
            var = tk.StringVar(value=record.get(field, ""))
            entry = ttk.Entry(frame, textvariable=var, width=24)
            entry.grid(row=row, column=1, sticky="w", pady=3, padx=(6, 0))
            var.trace_add("write", lambda *a: self._revalidate())
            self.vars[field] = var
            if field == "gridsquare":
                self.btn_lookup = ttk.Button(frame, text="Zoek online", style="Licht.TButton",
                                             command=self.lookup_grid)
                self.btn_lookup.grid(row=row, column=2, padx=(8, 0))
            row += 1

        self.var_feedback = tk.StringVar()
        self.feedback_label = ttk.Label(frame, textvariable=self.var_feedback,
                                         style="Fout.TLabel", wraplength=400, justify="left")
        self.feedback_label.grid(row=row, column=0, columnspan=3, sticky="w", pady=(8, 0))
        row += 1

        btn_frame = ttk.Frame(frame)
        btn_frame.grid(row=row, column=0, columnspan=2, pady=(14, 0), sticky="e")
        ttk.Button(btn_frame, text="Annuleren", style="Licht.TButton", command=self.destroy).pack(side="right", padx=(6, 0))
        self.btn_save = ttk.Button(btn_frame, text="Opslaan", command=self.save)
        self.btn_save.pack(side="right")

        self._revalidate()
        self.center_over(master)
        # Only grab input focus once every widget is actually built and
        # the window has been drawn -- grabbing earlier can leave the
        # window rendered blank on some platforms until the user
        # interacts with it (a known Tk timing quirk).
        self.update()
        self.lift()
        self.focus_force()
        self.grab_set()

    def center_over(self, master):
        center_over_parent(self, master)

    def _current_values(self):
        updated = dict(self.record)
        for field, var in self.vars.items():
            updated[field] = var.get().strip()
        return updated

    def _revalidate(self):
        updated = self._current_values()
        result = validate_record(updated)
        if result["ok"]:
            self.var_feedback.set("Geldig.")
            self.feedback_label.configure(style="Goed.TLabel")
            self.btn_save.configure(state="normal")
        else:
            parts = []
            if result["missing"]:
                parts.append("Ontbreekt nog: " + ", ".join(result["missing"]))
            if result["bad_gridsquare"]:
                parts.append("Gridsquare heeft geen geldig formaat (bv. JO32 of JO32CD).")
            if result["band_freq_conflict"]:
                parts.append("Band en frequentie komen niet overeen.")
            self.var_feedback.set("\n".join(parts))
            self.feedback_label.configure(style="Fout.TLabel")
            # Saving an incomplete/invalid row is still allowed -- the row
            # just stays red in the grid afterwards -- but we nudge the
            # operator with live feedback rather than blocking Save here.
            self.btn_save.configure(state="normal")

    def lookup_grid(self):
        """Look the locator of this QSO's callsign up: PSK Reporter first (a
        reception report near the QSO time), then QRZ.com (background thread,
        so the window stays responsive)."""
        user = self.settings.get("qrz_username", "")
        password = self.settings.get("qrz_password", "")
        call = self.vars["call"].get().strip()
        qso_dt = record_datetime_utc({"qso_date": self.vars["qso_date"].get(),
                                      "time_on": self.vars["time_on"].get()})
        self.btn_lookup.configure(state="disabled")
        self.var_feedback.set(f"{call} opzoeken (PSK Reporter, daarna QRZ.com)...")
        self.feedback_label.configure(style="Zacht.TLabel")
        box = []

        def work():
            try:
                box.append(("ok", lookup_grid_online(call, qso_dt, user, password)))
            except QrzNietIngesteld as exc:
                box.append(("geen_qrz", str(exc)))
            except QrzError as exc:
                box.append(("fout", str(exc)))
            except NET_EXCEPTIONS as exc:
                box.append(("fout", "QRZ.com is niet bereikbaar: " + describe_net_error(exc)))

        threading.Thread(target=work, daemon=True).start()

        def poll():
            if not self.winfo_exists():
                return
            if not box:
                self.after(200, poll)
                return
            self.btn_lookup.configure(state="normal")
            soort, waarde = box[0]
            if soort == "ok":
                grid, bron = waarde
                self.vars["gridsquare"].set(grid)   # also re-validates
                self.var_feedback.set(f"Locator {grid} gevonden {bron}\n"
                                      "Klik op Opslaan om over te nemen.")
                self.feedback_label.configure(style="Goed.TLabel")
            else:
                self.var_feedback.set(waarde)
                self.feedback_label.configure(style="Fout.TLabel")
                if soort == "geen_qrz" and self.on_open_settings and messagebox.askyesno(
                        APP_NAME, "Er zijn nog geen QRZ.com-gegevens ingevuld.\n"
                                  "Instellingen nu openen?", parent=self):
                    self.on_open_settings()

        self.after(200, poll)

    def save(self):
        updated = self._current_values()
        self.on_saved(updated)
        self.destroy()


class UpdateDialog(tk.Toplevel):
    """Help > Controleer op updates: asks GitHub for the newest release and,
    when it is newer, offers to download and start the installer."""

    def __init__(self, master, on_quit_for_install=None):
        super().__init__(master)
        self.on_quit_for_install = on_quit_for_install
        self.title("Controleren op updates")
        self.resizable(False, False)
        self.transient(master)
        self.release = None
        self.asset = None
        self._box = []
        self._progress = [0, 0]

        frame = ttk.Frame(self, padding=18)
        frame.pack(fill="both", expand=True)
        self.var_text = tk.StringVar(value="Bezig met controleren bij GitHub...")
        ttk.Label(frame, textvariable=self.var_text, wraplength=420, justify="left").pack(
            anchor="w")
        self.bar = ttk.Progressbar(frame, mode="indeterminate", length=420)
        self.bar.pack(fill="x", pady=(12, 0))
        self.bar.start(15)
        buttons = ttk.Frame(frame)
        buttons.pack(fill="x", pady=(16, 0))
        self.btn_close = ttk.Button(buttons, text="Sluiten", style="Licht.TButton",
                                    command=self.destroy)
        self.btn_close.pack(side="right")
        self.btn_action = ttk.Button(buttons, text="", command=lambda: None)

        center_over_parent(self, master)
        self.lift()
        self.focus_force()
        threading.Thread(target=self._check, daemon=True).start()
        self.after(150, self._poll_check)

    # -- step 1: is there a newer release? --
    def _check(self):
        try:
            self._box.append(("ok", fetch_latest_release()))
        except UpdateError as exc:
            self._box.append(("fout", str(exc)))
        except NET_EXCEPTIONS as exc:
            self._box.append(("fout", "GitHub is niet bereikbaar: " + describe_net_error(exc)
                              + "\n(zie Help > Verbindingstest)"))

    def _poll_check(self):
        if not self.winfo_exists():
            return
        if not self._box:
            self.after(150, self._poll_check)
            return
        self.bar.stop()
        self.bar.pack_forget()
        kind, value = self._box.pop(0)
        if kind == "fout":
            self.var_text.set(value)
            return
        self.release = value
        current = parse_version(APP_VERSION)
        newest = value["version"]
        name_new = value["tag"].lstrip("v")
        if current is not None and newest <= current:
            self.var_text.set(f"Je gebruikt de nieuwste versie ({APP_VERSION}).")
            return
        self.asset = pick_update_asset(value)
        if self.asset is None:
            self.var_text.set(f"Versie {name_new} is beschikbaar (jij hebt {APP_VERSION}), "
                              "maar er is geen installatiebestand voor dit systeem. "
                              "Open de downloadpagina.")
            self._show_action("Downloadpagina openen", self._open_page)
            return
        mb = f" ({self.asset['size'] / 1e6:.0f} MB)" if self.asset["size"] else ""
        self.var_text.set(f"Er is een nieuwe versie: {name_new} (jij hebt {APP_VERSION}).\n"
                          f"Bestand: {self.asset['name']}{mb}\n\n"
                          "Wil je deze nu downloaden en installeren?")
        self._show_action("Downloaden en installeren", self._start_download)

    def _show_action(self, text, command):
        self.btn_action.configure(text=text, command=command)
        self.btn_action.pack(side="right", padx=(0, 8))

    def _open_page(self):
        import webbrowser
        webbrowser.open(RELEASE_PAGE_URL)

    # -- step 2: download (checksum checked when GitHub supplies one) --
    def _start_download(self):
        import tempfile
        self.btn_action.pack_forget()
        self.btn_close.configure(state="disabled")
        downloads = os.path.join(os.path.expanduser("~"), "Downloads")
        folder = downloads if (not sys.platform.startswith("win") and os.path.isdir(downloads)) \
            else tempfile.mkdtemp(prefix="ddac_update_")
        self.dest = os.path.join(folder, os.path.basename(self.asset["name"]))
        self.bar.configure(mode="determinate", maximum=100, value=0)
        self.bar.pack(fill="x", pady=(12, 0), before=self.btn_close.master)
        self.var_text.set(f"Downloaden: {self.asset['name']} ...")
        threading.Thread(target=self._download, daemon=True).start()
        self.after(150, self._poll_download)

    def _download(self):
        def progress(done, total):
            self._progress[:] = [done, total]
        try:
            sha = download_file(self.asset["url"], self.dest, progress)
            want = self.asset["sha256"]
            if want and sha.lower() != want:
                try:
                    os.remove(self.dest)
                except OSError:
                    pass
                raise UpdateError("Het gedownloade bestand klopt niet met de controlesom "
                                  "van GitHub. Het is verwijderd; probeer het later opnieuw.")
            self._box.append(("ok", self.dest))
        except UpdateError as exc:
            self._box.append(("fout", str(exc)))
        except (NET_EXCEPTIONS) as exc:
            self._box.append(("fout", "Downloaden is mislukt: " + describe_net_error(exc)))

    def _poll_download(self):
        if not self.winfo_exists():
            return
        done, total = self._progress
        if total:
            self.bar.configure(value=min(100, 100.0 * done / total))
        if not self._box:
            self.after(150, self._poll_download)
            return
        self.btn_close.configure(state="normal")
        kind, value = self._box.pop(0)
        if kind == "fout":
            self.bar.pack_forget()
            self.var_text.set(value)
            return
        self.bar.configure(value=100)
        self._launch(value)

    # -- step 3: start the installer --
    def _launch(self, path):
        if sys.platform.startswith("win"):
            self.var_text.set("Download klaar. De installatie start nu; DDAC Exporter wordt "
                              "afgesloten zodat de installatie kan doorgaan.")
            try:
                reset_pyinstaller_environment()
                os.startfile(path)  # type: ignore[attr-defined]
            except OSError as exc:
                self.var_text.set(f"Kon de installatie niet starten: {exc}\nHet bestand staat in:\n{path}")
                return
            if self.on_quit_for_install:
                self.after(1500, self.on_quit_for_install)
            return
        # Linux: installing a .deb needs administrator rights, so hand over to
        # the software installer or show the command for a terminal.
        opened = False
        try:
            import subprocess
            subprocess.Popen(["xdg-open", path], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
            opened = True
        except (OSError, ValueError):
            pass
        self.var_text.set(
            "Download klaar: " + path + "\n\n"
            + ("Het pakket wordt geopend in je softwarebeheer; kies daar Installeren.\n"
               if opened else "")
            + "Of installeer via een terminal:\n  sudo apt install " + shlex_quote(path)
            + "\n\nStart DDAC Exporter daarna opnieuw.")


def shlex_quote(text):
    import shlex
    return shlex.quote(text)


def reset_pyinstaller_environment():
    """Make sure a program we start (the installer, and through it the new
    DDAC Exporter) does not inherit the PyInstaller variables of this running
    copy. Otherwise the new copy tries to use this copy's temporary folder
    (_MEI...), which is deleted as soon as we quit, and fails with
    'Failed to load Python DLL'."""
    for key in list(os.environ):
        if key.startswith("_PYI_") or key == "_MEIPASS2":
            del os.environ[key]
    os.environ["PYINSTALLER_RESET_ENVIRONMENT"] = "1"


def center_over_parent(win, parent):
    """Place a dialog in the middle of the main window (kept on the screen),
    so every pop-up opens in the same place."""
    win.update_idletasks()
    try:
        w, h = win.winfo_reqwidth(), win.winfo_reqheight()
        size = win.geometry().split("+")[0].split("x")   # fixed size, if one was set
        if len(size) == 2 and int(size[0]) > 1 and int(size[1]) > 1:
            w, h = int(size[0]), int(size[1])
        x = parent.winfo_rootx() + (parent.winfo_width() - w) // 2
        y = parent.winfo_rooty() + (parent.winfo_height() - h) // 2
        x = max(0, min(x, win.winfo_screenwidth() - w))
        y = max(0, min(y, win.winfo_screenheight() - h))
        win.geometry(f"+{x}+{y}")
    except tk.TclError:
        pass


class ResultsDialog(tk.Toplevel):
    """
    "Mijn resultaten": the published results of the contest robot for the
    own callsign, per contest, with the score the exporter computes from the
    local log next to it. Double-click a row for the full section.
    """

    def __init__(self, master, app):
        super().__init__(master)
        self.app = app
        self.title("Mijn resultaten")
        self.transient(master)
        self._results = []
        self._pending = False
        self._fetched = []   # filled by the download thread

        frame = ttk.Frame(self, padding=12)
        frame.pack(fill="both", expand=True)

        top = ttk.Frame(frame)
        top.pack(fill="x")
        ttk.Label(top, text="Roepnaam:").pack(side="left")
        self.var_call = tk.StringVar(value=app.var_station.get().strip())
        ttk.Entry(top, textvariable=self.var_call, width=12).pack(side="left", padx=(4, 14))
        ttk.Label(top, text="Jaar:").pack(side="left")
        years = [str(y) for y in range(date.today().year, 2019, -1)]
        self.var_year = tk.StringVar(value=str(date.today().year))
        ttk.Combobox(top, textvariable=self.var_year, values=years, width=6,
                     state="readonly").pack(side="left", padx=(4, 14))
        self.btn_fetch = ttk.Button(top, text="Ophalen", command=self.fetch)
        self.btn_fetch.pack(side="left")

        self.var_status = tk.StringVar(value="Kies een jaar en klik op 'Ophalen'.")
        ttk.Label(frame, textvariable=self.var_status, style="Zacht.TLabel").pack(
            fill="x", pady=(8, 6))

        columns = ["date", "band", "section", "place", "qsos", "locators",
                   "score", "local", "dx"]
        headers = ["Datum", "Band", "Sectie", "Plaats", "QSO's", "Locators",
                   "Score", "Eigen log", "Best DX"]
        widths = [90, 55, 55, 65, 55, 70, 65, 120, 140]
        self.tree = ttk.Treeview(frame, columns=columns, show="headings", height=14)
        for col, head, width in zip(columns, headers, widths):
            self.tree.heading(col, text=head)
            self.tree.column(col, width=width, anchor="center")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<Double-1>", self._on_double_click)

        self.var_total = tk.StringVar()
        ttk.Label(frame, textvariable=self.var_total,
                  style="Sectie.TLabel").pack(fill="x", pady=(8, 0))
        ttk.Label(frame, text="'Eigen log' = score die de exporter uit je logbestand berekent. "
                              "Kleine verschillen komen van de crosscheck door de robot.",
                  style="Zacht.TLabel", wraplength=640, justify="left").pack(
            fill="x", pady=(4, 8))
        ttk.Button(frame, text="Sluiten", style="Licht.TButton", command=self.destroy).pack(anchor="e")

        center_over_parent(self, master)
        self.update()
        self.lift()
        self.focus_force()

    def fetch(self):
        if self._pending:
            return
        try:
            year = int(self.var_year.get())
        except ValueError:
            return
        self._pending = True
        self.btn_fetch.config(state="disabled")
        self.var_status.set("Uitslagen worden opgehaald...")

        def worker():
            self._fetched.append((year, fetch_results(year)))

        threading.Thread(target=worker, daemon=True).start()
        self.after(250, self._poll)

    def _poll(self):
        if not self.winfo_exists():
            return
        if not self._fetched:
            self.after(250, self._poll)
            return
        year, contests = self._fetched.pop(0)
        self._pending = False
        self.btn_fetch.config(state="normal")
        if contests is None:
            self.var_status.set(
                "Uitslagen niet bereikbaar: " + NET_ERRORS.get("results", "onbekende fout")
                + "  (zie Help > Verbindingstest)")
            return
        self._show(year, contests)

    def _local_records(self):
        paths = split_paths(self.app.var_adif_path.get())
        if paths and all(os.path.isfile(p) for p in paths):
            try:
                return load_adif_files(paths)[0]
            except OSError:
                return None
        return None

    def _show(self, year, contests):
        call = self.var_call.get().strip()
        self._results = extract_my_results(contests, call)
        self.tree.delete(*self.tree.get_children())
        records = self._local_records()
        settings = dict(self.app.settings)
        settings["station_callsign"] = call
        totals = {}
        for res in self._results:
            local = ""
            if records is not None:
                score = local_score_for(records, res["band"], res["start"],
                                        res["end"], settings)
                if score is None:
                    local = "-"
                elif score == res["score"]:
                    local = f"{score}  ="
                else:
                    local = f"{score}  (verschil {score - res['score']:+d})"
            dx = ""
            if res["best_dx_call"]:
                dx = f"{res['best_dx_call']} {res['best_dx_km'] or ''} km".strip()
            self.tree.insert("", "end", values=(
                res["start"].strftime("%Y-%m-%d"), res["band"], res["section"],
                f"{res['rank']} / {res['of']}", res["qsos"], res["locators"],
                res["score"], local or "(geen log)", dx))
            totals.setdefault(res["band"], []).append(res["score"])

        publ = sum(1 for c in contests if isinstance(c, dict))
        if not self._results:
            self.var_total.set("")
            self.var_status.set(
                f"{year}: geen resultaten voor {call.upper()} gevonden in {publ} "
                f"gepubliceerde wedstrijden (recente wedstrijden staan er pas na "
                f"publicatie in).")
            return
        parts = [f"{band}: {sum(v)} punten in {len(v)} wedstrijden"
                 for band, v in sorted(totals.items())]
        grand = sum(sum(v) for v in totals.values())
        self.var_total.set(f"Totaal {year}: {grand} punten  --  " + "  |  ".join(parts))
        self.var_status.set(
            f"{len(self._results)} wedstrijden voor {call.upper()} in {year} "
            f"(van {publ} gepubliceerd). Dubbelklik voor de hele sectie.")

    def _on_double_click(self, event):
        item = self.tree.identify_row(event.y)
        if not item:
            return
        res = self._results[self.tree.index(item)]
        win = tk.Toplevel(self)
        win.title(f"{res['contest'].get('name', '').strip()} -- {res['start']:%Y-%m-%d} "
                  f"-- {res['band']} {res['section']}")
        win.transient(self)
        columns = res["group"].get("columns") or []
        keys = [c.get("key") for c in columns]
        tree = ttk.Treeview(win, columns=keys, show="headings", height=min(
            20, max(len(res["group"].get("rows") or []), 3)))
        for col in columns:
            tree.heading(col.get("key"), text=col.get("label") or col.get("key"))
            tree.column(col.get("key"), width=90, anchor="center")
        mine = self.var_call.get().strip().upper()
        style_tree_tags(tree)
        for row in res["group"].get("rows") or []:
            tags = ("me",) if str(row.get("callsign") or "").upper() == mine else ()
            tree.insert("", "end", values=[
                "" if row.get(k) is None else row.get(k) for k in keys], tags=tags)
        tree.pack(fill="both", expand=True, padx=8, pady=8)
        ttk.Button(win, text="Sluiten", style="Licht.TButton", command=win.destroy).pack(pady=(0, 8))
        center_over_parent(win, self)


class DdacExporterApp:
    def __init__(self, root):
        self.root = root
        self.settings = load_settings()
        self.current_export_records = []  # exact records shown & validated
        self.validation_ok = False
        # Inputs as they were at the last "Laad & Valideer"; None = nothing
        # loaded. Any difference afterwards means the selection is stale.
        self.loaded_snapshot = None
        self._auto_window = True      # time window follows the date until edited by hand
        self._setting_window = False  # True while the program itself sets the times
        self._auto_band = True        # band follows the calendar until chosen by hand
        self.calendar = {}            # year -> list of calendar entries, or None (unavailable)
        self._calendar_pending = set()
        self._calendar_results = []
        self.skipped_note = ""

        root.title(f"{APP_NAME} v{APP_VERSION}")
        root.resizable(False, True)
        apply_theme(root, self.settings.get("theme", "auto"),
                    self.settings.get("accent", DEFAULT_ACCENT))

        # Own icon instead of the default Tk feather: window, taskbar and
        # every dialog (iconphoto default=True applies to all Toplevels).
        # The PhotoImages must stay referenced or Tk drops them.
        self._icons = {}
        for size, data in ICON_PNG_B64.items():
            try:
                self._icons[size] = tk.PhotoImage(data="".join(data))
            except tk.TclError:
                pass
        if self._icons:
            try:
                root.iconphoto(True, *[self._icons[k] for k in sorted(self._icons)])
            except tk.TclError:
                pass

        # Logfile(s), callsign and operator live in Settings (they rarely
        # change); the variables stay here because the whole workflow uses them.
        self.var_adif_path = tk.StringVar(value=self.settings.get("last_adif_path", ""))
        self.var_station = tk.StringVar(value=self.settings.get("station_callsign", ""))
        self.var_operator = tk.StringVar(value=self.settings.get("operator", ""))
        self.var_band = tk.StringVar(value=self.settings.get("last_band", BANDS[0]))
        self.var_band_info = tk.StringVar()

        self.build_header()
        self.build_nav()

        outer = ttk.Frame(root, padding=16, style="Page.TFrame")
        outer.pack(fill="both", expand=True)

        # -- date/time window --
        time_frame = ttk.LabelFrame(outer, style="Kaart.TLabelframe", text="Datum & tijdvenster (UTC)", padding=10)
        time_frame.pack(fill="x", pady=(0, 10))

        today = date.today()
        self.var_day = tk.StringVar(value=f"{today.day:02d}")
        self.var_month = tk.StringVar(value=f"{today.month:02d}")
        self.var_year = tk.StringVar(value=f"{today.year:04d}")

        ttk.Label(time_frame, text="Datum:").grid(row=0, column=0, sticky="w")
        ttk.Spinbox(time_frame, from_=1, to=31, textvariable=self.var_day, width=3,
                    wrap=True, format="%02.0f").grid(row=0, column=1)
        ttk.Label(time_frame, text="/").grid(row=0, column=2)
        ttk.Spinbox(time_frame, from_=1, to=12, textvariable=self.var_month, width=3,
                    wrap=True, format="%02.0f").grid(row=0, column=3)
        ttk.Label(time_frame, text="/").grid(row=0, column=4)
        ttk.Spinbox(time_frame, from_=2000, to=2099, textvariable=self.var_year, width=5).grid(
            row=0, column=5)

        self.var_start_h = tk.StringVar(value="17")
        self.var_start_m = tk.StringVar(value="00")
        self.var_stop_h = tk.StringVar(value="20")
        self.var_stop_m = tk.StringVar(value="00")

        ttk.Label(time_frame, text="Start:").grid(row=0, column=6, padx=(20, 0), sticky="w")
        ttk.Spinbox(time_frame, from_=0, to=23, textvariable=self.var_start_h, width=3,
                    wrap=True, format="%02.0f").grid(row=0, column=7)
        ttk.Label(time_frame, text=":").grid(row=0, column=8)
        ttk.Spinbox(time_frame, from_=0, to=59, textvariable=self.var_start_m, width=3,
                    wrap=True, format="%02.0f").grid(row=0, column=9)

        ttk.Label(time_frame, text="Stop:").grid(row=0, column=10, padx=(14, 0), sticky="w")
        ttk.Spinbox(time_frame, from_=0, to=23, textvariable=self.var_stop_h, width=3,
                    wrap=True, format="%02.0f").grid(row=0, column=11)
        ttk.Label(time_frame, text=":").grid(row=0, column=12)
        ttk.Spinbox(time_frame, from_=0, to=59, textvariable=self.var_stop_m, width=3,
                    wrap=True, format="%02.0f").grid(row=0, column=13)

        # Contests one can take part in (from the contest calendar); click to
        # fill in date, band and window.
        cal_box = ttk.Frame(time_frame)
        cal_box.grid(row=0, column=14, rowspan=2, padx=(18, 0), sticky="ns")
        self.cal_tree = ttk.Treeview(cal_box, columns=("date", "band", "status"),
                                     show="headings", height=4, selectmode="browse")
        for col, head, width in (("date", "Datum", 85), ("band", "Band", 50),
                                 ("status", "Status", 120)):
            self.cal_tree.heading(col, text=head)
            self.cal_tree.column(col, width=width, anchor="center")
        cal_scroll = ttk.Scrollbar(cal_box, orient="vertical", command=self.cal_tree.yview)
        self.cal_tree.configure(yscrollcommand=cal_scroll.set)
        self.cal_tree.grid(row=0, column=0, sticky="ns")
        cal_scroll.grid(row=0, column=1, sticky="ns")
        self.cal_tree.bind("<<TreeviewSelect>>", self._on_calendar_pick)
        self._cal_list = []

        self.var_window_info = tk.StringVar()
        ttk.Label(time_frame, textvariable=self.var_window_info, style="Zacht.TLabel",
                  wraplength=520, justify="left").grid(
            row=1, column=0, columnspan=10, sticky="w", pady=(6, 0))
        ttk.Button(time_frame, text="Standaard", width=10, style="Licht.TButton",
                   command=self.reset_window_to_default).grid(
            row=1, column=10, columnspan=4, sticky="e", pady=(6, 0))

        # -- action buttons --
        action_frame = ttk.Frame(outer, style="Page.TFrame")
        action_frame.pack(fill="x", pady=(0, 10))
        ttk.Label(action_frame, text="Band:", style="Page.TLabel").pack(side="left")
        self.band_combo = ttk.Combobox(action_frame, textvariable=self.var_band,
                                        values=BANDS, state="readonly", width=8)
        self.band_combo.pack(side="left", padx=(6, 14))
        self.band_combo.bind("<<ComboboxSelected>>", lambda e: self._on_band_chosen())
        ttk.Button(action_frame, text="Laad & Valideer", command=self.load_and_validate).pack(
            side="left")
        self.btn_export = ttk.Button(action_frame, text="Exporteer", command=self.do_export,
                                      state="disabled")
        self.btn_export.pack(side="left", padx=(8, 0))

        # -- own data that ends up in the first QSO of the export --
        info_frame = ttk.LabelFrame(outer, style="Kaart.TLabelframe",
                                    text="Dit komt in het exportbestand (eerste QSO)",
                                    padding=(10, 6))
        info_frame.pack(fill="x", pady=(0, 10))
        ttk.Label(info_frame, textvariable=self.var_band_info, style="Zacht.TLabel",
                  wraplength=1000, justify="left").pack(anchor="w")

        self.var_status = tk.StringVar(value="Klaar om te laden.")
        ttk.Label(outer, textvariable=self.var_status, style="Page.TLabel").pack(
            fill="x", pady=(0, 6))

        # -- score display --
        score_frame = ttk.LabelFrame(
            outer, style="Kaart.TLabelframe", text="Contest score (QSO's x unieke 4-char gridlocators)", padding=8)
        score_frame.pack(fill="x", pady=(0, 10))
        self.var_score = tk.StringVar(value="Nog niets geladen.")
        ttk.Label(score_frame, textvariable=self.var_score,
                  style="Score.TLabel").pack(anchor="w")

        # -- results grid --
        grid_frame = ttk.LabelFrame(
            outer, style="Kaart.TLabelframe", text="Resultaten (dubbelklik op een regel om te corrigeren)", padding=6)
        grid_frame.pack(fill="both", expand=True)

        columns = ["call", "qso_date", "time_on", "band", "freq", "mode",
                   "rst_sent", "rst_rcvd", "gridsquare", "station_callsign",
                   "operator", "status"]
        headers = ["Call", "Datum", "Tijd", "Band", "Freq", "Mode", "RST-S",
                   "RST-O", "Grid", "Roepnaam", "Operator", "Status"]

        self.tree = ttk.Treeview(grid_frame, columns=columns, show="headings", height=12)
        for col, head in zip(columns, headers):
            self.tree.heading(col, text=head)
            self.tree.column(col, width=80, anchor="center")
        self.tree.column("status", width=160, anchor="w")

        vsb = ttk.Scrollbar(grid_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        grid_frame.rowconfigure(0, weight=1)
        grid_frame.columnconfigure(0, weight=1)

        style_tree_tags(self.tree)

        self.tree.bind("<Double-1>", self.on_row_double_click)

        self.refresh_band_info()

        # Date -> default window; any input change -> selection is stale.
        for var in (self.var_day, self.var_month, self.var_year):
            var.trace_add("write", lambda *a: self._on_date_changed())
        for var in (self.var_start_h, self.var_start_m, self.var_stop_h, self.var_stop_m):
            var.trace_add("write", lambda *a: self._on_time_edited())
        for var in (self.var_adif_path, self.var_station, self.var_operator, self.var_band):
            var.trace_add("write", lambda *a: self._update_export_state())
        self.apply_default_window()
        self._apply_active_bands()

        root.update_idletasks()
        # Small screens: show fewer result rows rather than a window that
        # does not fit (the height can also be changed by hand).
        rows = int(self.tree.cget("height"))
        while rows > 4 and root.winfo_reqheight() > root.winfo_screenheight() - 110:
            rows -= 1
            self.tree.configure(height=rows)
            root.update_idletasks()
        self.center_window(root)

    # -- window helpers --
    @staticmethod
    def center_window(win):
        win.update_idletasks()
        try:
            win.tk.eval(f"tk::PlaceWindow {win} center")
        except tk.TclError:
            width = win.winfo_width()
            height = win.winfo_height()
            screen_width = win.winfo_screenwidth()
            screen_height = win.winfo_screenheight()
            x = max((screen_width - width) // 2, 0)
            y = max((screen_height - height) // 2, 0)
            win.geometry(f"{width}x{height}+{x}+{y}")

    def build_nav(self):
        """Navigation bar under the header (like AX25Chat) instead of the
        small native menu bar: big click targets, same look on every system."""
        import tkinter.font as tkfont
        self.var_theme = tk.StringVar(value=self.settings.get("theme", "auto"))
        self.var_accent = tk.StringVar(value=self.settings.get("accent", DEFAULT_ACCENT))
        base =tkfont.nametofont("TkDefaultFont")
        self._nav_font = tkfont.Font(family=base.actual("family"), size=11)
        self._nav_font_bold = tkfont.Font(family=base.actual("family"), size=11, weight="bold")

        self.nav = tk.Frame(self.root, padx=8, pady=4)
        self.nav.pack(fill="x")
        self._nav_line = tk.Frame(self.root, height=1)
        self._nav_line.pack(fill="x")
        self._nav_items = []

        view_menu = tk.Menu(self.root, tearoff=False, font=self._nav_font)
        for value, label in (("auto", "Automatisch (volgt het systeem)"),
                             ("light", "Licht"), ("dark", "Donker")):
            view_menu.add_radiobutton(label=label, value=value, variable=self.var_theme,
                                      command=self.change_theme)
        view_menu.add_separator()
        for value, (label, _colors) in ACCENTS.items():
            view_menu.add_radiobutton(label="Kleur: " + label, value=value,
                                      variable=self.var_accent, command=self.change_theme)
        help_menu =tk.Menu(self.root, tearoff=False, font=self._nav_font)
        help_menu.add_command(label="Controleer op updates...", command=self.show_update_check)
        help_menu.add_command(label="Verbindingstest...", command=self.show_connection_test)
        help_menu.add_command(label="Over", command=self.show_about)
        self._nav_menus = [view_menu, help_menu]

        def add(text, command=None, menu=None, side="left"):
            label = tk.Label(self.nav, text=text + ("  \u25be" if menu else ""),
                             padx=14, pady=7, cursor="hand2", font=self._nav_font)
            label.pack(side=side, padx=(0, 2))

            def hover(on, lab=label):
                c = THEME
                if on:
                    lab.configure(background=c["blauw_z"], foreground=c["blauw"])
                else:
                    lab.configure(background=c["kaart"], foreground=c["tekst"])

            def click(_event, menu=menu, command=command, lab=label):
                if menu is not None:
                    x = lab.winfo_rootx()
                    y = lab.winfo_rooty() + lab.winfo_height()
                    try:
                        menu.tk_popup(x, y)
                    finally:
                        menu.grab_release()
                elif command is not None:
                    command()

            label.bind("<Enter>", lambda e: hover(True))
            label.bind("<Leave>", lambda e: hover(False))
            label.bind("<Button-1>", click)
            self._nav_items.append(label)
            return label

        add("Instellingen", command=self.open_settings)
        add("Statistiek", command=self.show_statistics)
        add("Mijn resultaten", command=self.show_results)
        add("Help", menu=help_menu, side="right")
        add("Weergave", menu=view_menu, side="right")
        self.style_nav()

    def style_nav(self):
        c = THEME
        self.nav.configure(background=c["kaart"])
        self._nav_line.configure(background=c["lijn"])
        for label in self._nav_items:
            label.configure(background=c["kaart"], foreground=c["tekst"])

    def build_header(self):
        """Blue header band with logo, title and version (as in AX25Chat)."""
        self.header = tk.Frame(self.root, padx=18, pady=8)
        self.header.pack(fill="x")
        self._header_widgets = []
        if 96 in self._icons:
            self._header_icon = self._icons[96].subsample(2, 2)  # 48 px
            self._hdr_logo = tk.Label(self.header, image=self._header_icon, bd=0)
            self._hdr_logo.pack(side="left", padx=(0, 12))
        else:
            self._hdr_logo = None
        text_box = tk.Frame(self.header)
        text_box.pack(side="left")
        self._hdr_title = tk.Label(text_box, text=APP_NAME, anchor="w")
        self._hdr_title.pack(anchor="w")
        self._hdr_sub = tk.Label(text_box, text="", anchor="w")
        self._hdr_sub.pack(anchor="w")
        for var in (self.var_station, self.var_adif_path):
            var.trace_add("write", lambda *a: self.update_header_info())
        self._hdr_pill = tk.Label(self.header, text=f"v{APP_VERSION}", padx=10, pady=2)
        self._hdr_pill.pack(side="right")
        self._hdr_box = text_box
        self.style_header()
        self.update_header_info()

    def update_header_info(self):
        """Subtitle of the header: callsign and number of logfiles."""
        call = self.var_station.get().strip() or "roepnaam nog niet ingesteld"
        n = len(split_paths(self.var_adif_path.get()))
        logs = ("geen logbestand gekozen" if n == 0 else
                "1 logbestand" if n == 1 else f"{n} logbestanden")
        self._hdr_sub.configure(text=f"{call} \u00b7 {logs}")

    def style_header(self):
        c = THEME
        family = ui_font_family()
        for w in (self.header, self._hdr_box, self._hdr_title, self._hdr_sub):
            w.configure(background=c["kop"])
        if self._hdr_logo is not None:
            self._hdr_logo.configure(background=c["kop"])
        self._hdr_title.configure(foreground=c["kop_tekst"], font=(family, 16, "bold"))
        self._hdr_sub.configure(foreground=c["kop_zacht"], font=(family, 10))
        self._hdr_pill.configure(background=c["kop_pill"], foreground=c["kop_tekst"],
                                 font=(family, 10))

    def change_theme(self):
        """Weergave menu: switch light/dark/automatic and the accent colour
        right away and remember both."""
        mode = self.var_theme.get()
        accent = self.var_accent.get()
        apply_theme(self.root, mode, accent)
        self.style_header()
        self.style_nav()
        style_tree_tags(self.tree)
        style_tree_tags(self.cal_tree)
        self.settings["theme"] = mode
        self.settings["accent"] = accent
        save_settings(self.settings)

    def show_update_check(self):
        UpdateDialog(self.root, on_quit_for_install=self.root.destroy)

    def show_connection_test(self):
        """Run the connection test in the background and show the report."""
        win = tk.Toplevel(self.root)
        win.title("Verbindingstest")
        win.transient(self.root)
        text = tk.Text(win, width=90, height=16, wrap="word")
        text.pack(fill="both", expand=True, padx=10, pady=(10, 4))
        text.insert("1.0", "Bezig met testen (maximaal een halve minuut)...")
        buttons = ttk.Frame(win)
        buttons.pack(fill="x", padx=10, pady=(0, 10))

        def copy():
            self.root.clipboard_clear()
            self.root.clipboard_append(text.get("1.0", "end").strip())

        ttk.Button(buttons, text="Kopieer", style="Licht.TButton", command=copy).pack(side="left")
        ttk.Button(buttons, text="Sluiten", style="Licht.TButton", command=win.destroy).pack(side="right")
        center_over_parent(win, self.root)
        box = []
        threading.Thread(target=lambda: box.append(connection_test()), daemon=True).start()

        def poll():
            if not win.winfo_exists():
                return
            if box:
                text.delete("1.0", "end")
                text.insert("1.0", box[0])
            else:
                self.root.after(300, poll)

        self.root.after(300, poll)

    def show_about(self):
        about = tk.Toplevel(self.root)
        about.title(f"Over {APP_NAME}")
        about.resizable(False, False)
        about.transient(self.root)
        # No fixed size: with larger fonts / display scaling (Windows) the content
        # is taller and a fixed height squeezed the Sluiten button.
        ttk.Frame(about, width=340, height=1).pack()   # minimum width

        frame = ttk.Frame(about, padding=20)
        frame.pack(fill="both", expand=True)

        if 96 in self._icons:
            ttk.Label(frame, image=self._icons[96]).pack(pady=(0, 6))
        ttk.Label(frame, text=APP_NAME, style="Titel.TLabel").pack(pady=(0, 4))
        ttk.Label(frame, text=f"Versie {APP_VERSION}").pack(pady=(0, 12))
        ttk.Label(frame, text=f"{APP_AUTHOR} {APP_AUTHOR_CREDIT}").pack()
        ttk.Label(frame, text=APP_AUTHOR_EMAIL).pack(pady=(0, 12))
        ttk.Label(frame, text="Exporteert QSO's uit een lokaal ADIF-\nbestand voor het DDAC.",
                  justify="center").pack(pady=(0, 12))
        ttk.Label(frame, text="Copyright (c) 2026 Gert de Haan\nVrije software onder de MIT-licentie",
                  justify="center", style="Zacht.TLabel").pack(pady=(0, 12))

        ttk.Button(frame, text="Sluiten", style="Licht.TButton", command=about.destroy).pack()
        center_over_parent(about, self.root)
        about.update()
        about.lift()
        about.focus_force()
        about.grab_set()

    def open_settings(self):
        SettingsDialog(self.root, self.settings, on_saved=self._on_settings_saved)

    def _on_settings_saved(self):
        self.var_station.set(self.settings["station_callsign"])
        self.var_operator.set(self.settings["operator"])
        self.var_adif_path.set(self.settings.get("last_adif_path", ""))
        self._apply_active_bands()
        self.refresh_band_info()

    # -- date-dependent default window --
    def _selected_date(self):
        try:
            return date(int(self.var_year.get()), int(self.var_month.get()),
                        int(self.var_day.get()))
        except ValueError:
            return None

    def _calendar_entry(self, day):
        return calendar_entry_for_date(self.calendar.get(day.year), day)

    def _window_for_date(self, day):
        """(start_h, start_m, end_h, end_m, source) -- calendar first, else the rule."""
        entry = self._calendar_entry(day)
        if entry:
            return (entry["start"].hour, entry["start"].minute,
                    entry["end"].hour, entry["end"].minute, "kalender")
        start_h, end_h = default_contest_window_utc(day)
        return start_h, 0, end_h, 0, "regel"

    def apply_default_window(self, suggest_band=False):
        """Set start/stop to the DDAC window (UTC) for the chosen date."""
        day = self._selected_date()
        if day is None:
            return
        self._request_calendar(day.year)
        start_h, start_m, end_h, end_m, _src = self._window_for_date(day)
        self._setting_window = True
        try:
            self.var_start_h.set(f"{start_h:02d}")
            self.var_start_m.set(f"{start_m:02d}")
            self.var_stop_h.set(f"{end_h:02d}")
            self.var_stop_m.set(f"{end_m:02d}")
        finally:
            self._setting_window = False
        self._auto_window = True
        if suggest_band and self._auto_band:
            entry = self._calendar_entry(day)
            if entry and entry["band"] in BANDS and self.var_band.get() != entry["band"]:
                self.var_band.set(entry["band"])
                self.refresh_band_info()
        self._update_window_info()
        self._update_export_state()

    # -- contest calendar (background download, fallback = built-in rule) --
    def _request_calendar(self, year):
        if year in self.calendar or year in self._calendar_pending:
            return
        self._calendar_pending.add(year)

        def worker():
            result = fetch_calendar(year)
            self._calendar_results.append((year, result))

        threading.Thread(target=worker, daemon=True).start()
        self.root.after(250, self._poll_calendar)

    def _poll_calendar(self):
        while self._calendar_results:
            year, result = self._calendar_results.pop(0)
            self._calendar_pending.discard(year)
            self.calendar[year] = result
            self._refresh_calendar_list()
            day = self._selected_date()
            if day is not None and day.year == year and self._auto_window:
                self.apply_default_window(suggest_band=True)
            else:
                self._update_window_info()
        if self._calendar_pending:
            self.root.after(250, self._poll_calendar)

    def active_bands(self):
        """The bands this station takes part in (never empty)."""
        chosen = [b for b in BANDS if b in self.settings.get("active_bands", BANDS)]
        return chosen or list(BANDS)

    def _apply_active_bands(self):
        """Limit the band choice and the contest list to the active bands."""
        active = self.active_bands()
        self.band_combo.configure(values=active)
        if self.var_band.get() not in active:
            self.var_band.set(active[0])
            self.refresh_band_info()
        self._refresh_calendar_list()

    def _refresh_calendar_list(self):
        """Fill the grid with the contests of this year on the active bands."""
        year = date.today().year
        active = self.active_bands()
        entries = [e for e in contests_of_year(self.calendar.get(year), year)
                   if not e["band"] or e["band"] in active]
        self._cal_list = entries
        self.cal_tree.delete(*self.cal_tree.get_children())
        now = datetime.now(timezone.utc)
        style_tree_tags(self.cal_tree)
        next_index = None
        for i, entry in enumerate(entries):
            past = entry["end"] < now
            if not past and next_index is None:
                next_index = i
            self.cal_tree.insert("", "end", iid=str(i), values=(
                entry["start"].strftime("%d-%m-%Y"), entry["band"] or "?",
                CALENDAR_STATUS_LABELS.get(entry["status"], entry["status"] or "")),
                tags=("past",) if past else ())
        # Scroll so the next (or most recent) contest is in view; the whole
        # year stays reachable by scrolling, e.g. to redo an earlier one.
        if entries:
            target = next_index if next_index is not None else len(entries) - 1
            self.cal_tree.see(str(target))
            self.cal_tree.selection_remove(*self.cal_tree.selection())

    def _on_calendar_pick(self, _event=None):
        selection = self.cal_tree.selection()
        if not selection:
            return
        try:
            entry = self._cal_list[int(selection[0])]
        except (ValueError, IndexError):
            return
        day = entry["start"].date()
        self._auto_window = True
        self._auto_band = True
        self.var_year.set(f"{day.year:04d}")
        self.var_month.set(f"{day.month:02d}")
        self.var_day.set(f"{day.day:02d}")
        self.apply_default_window(suggest_band=True)
        if entry["band"] in BANDS and self.var_band.get() != entry["band"]:
            self.var_band.set(entry["band"])
        self.refresh_band_info()

    def _on_band_chosen(self):
        self._auto_band = False
        self.refresh_band_info()

    def reset_window_to_default(self):
        self.apply_default_window()

    def _on_date_changed(self):
        if self._auto_window:
            self.apply_default_window(suggest_band=True)
        else:
            self._update_window_info()
            self._update_export_state()

    def _on_time_edited(self):
        if not self._setting_window:
            self._auto_window = False
        self._update_window_info()
        self._update_export_state()

    def _update_window_info(self):
        day = self._selected_date()
        if day is None:
            self.var_window_info.set("")
            return
        start_h, start_m, end_h, end_m, src = self._window_for_date(day)
        season = "zomertijd" if is_dutch_summer_time(day) else "wintertijd"
        if src == "kalender":
            entry = self._calendar_entry(day)
            text = (f"Contestkalender: {entry['name']} -- "
                    f"{start_h:02d}:{start_m:02d}-{end_h:02d}:{end_m:02d} UTC")
        else:
            text = (f"DDAC {CONTEST_LOCAL_START_HOUR}:00-{CONTEST_LOCAL_END_HOUR}:00 NL-tijd "
                    f"({season}) = {start_h:02d}:00-{end_h:02d}:00 UTC")
            if self.calendar.get(day.year) is not None:
                text += " (geen contest in de kalender op deze datum)"
            elif day.year in self._calendar_pending:
                text += " (kalender wordt opgehaald...)"
            else:
                text += (" (kalender niet bereikbaar: "
                         + NET_ERRORS.get("calendar", "onbekende fout")
                         + "; ingebouwde regel)")
        if not self._auto_window:
            text += "  [tijden handmatig aangepast]"
        self.var_window_info.set(text)

    def refresh_band_info(self):
        band = self.var_band.get()
        band_settings = self.settings["bands"].get(band, {"tx_pwr": "", "antenna": ""})
        pwr = band_settings.get("tx_pwr", "")
        pwr = f"{pwr} Watt" if pwr else "(niet ingesteld)"
        ant = band_settings.get("antenna", "") or "(niet ingesteld)"
        grid = self.settings.get("my_gridsquare", "") or "(niet ingesteld)"
        station = self.var_station.get().strip() or "(niet ingesteld)"
        operator = self.var_operator.get().strip()
        parts = [f"Roepnaam: {station}"]
        if operator:
            parts.append(f"Operator: {operator}")
        parts += [f"Locator: {grid}", f"Vermogen {band}: {pwr}", f"Antenne: {ant}"]
        self.var_band_info.set("   |   ".join(parts))

    def _ask_adif_files(self, title):
        paths = filedialog.askopenfilenames(
            title=title,
            filetypes=[("ADIF-bestanden", "*.adi *.adif"), ("Alle bestanden", "*.*")],
        )
        return list(paths) if paths else []

    def browse_adif(self):
        """Choose the logfile(s); several can be selected at once."""
        paths = self._ask_adif_files("Kies ADIF-bestand(en)")
        if paths:
            self.var_adif_path.set(join_paths(paths))

    def add_adif(self):
        """Add more logfile(s) to the ones already chosen."""
        paths = self._ask_adif_files("Voeg ADIF-bestand(en) toe")
        if paths:
            current = split_paths(self.var_adif_path.get())
            for p in paths:
                if p not in current:
                    current.append(p)
            self.var_adif_path.set(join_paths(current))

    def _check_adif_paths(self):
        """The chosen files, or None (after an error message) when unusable."""
        paths = split_paths(self.var_adif_path.get())
        if not paths:
            if messagebox.askyesno(APP_NAME, "Er is nog geen logbestand gekozen.\n"
                                             "Instellingen nu openen?"):
                self.open_settings()
            return None
        missing = [p for p in paths if not os.path.isfile(p)]
        if missing:
            messagebox.showerror(
                APP_NAME, "Dit logbestand bestaat niet:\n" + "\n".join(missing))
            return None
        return paths

    # -- core workflow --
    def _get_utc_window(self):
        try:
            d = int(self.var_day.get())
            mo = int(self.var_month.get())
            y = int(self.var_year.get())
            sh, sm = int(self.var_start_h.get()), int(self.var_start_m.get())
            eh, em = int(self.var_stop_h.get()), int(self.var_stop_m.get())
            start = datetime(y, mo, d, sh, sm, tzinfo=timezone.utc)
            end = datetime(y, mo, d, eh, em, tzinfo=timezone.utc)
        except ValueError as exc:
            messagebox.showerror(APP_NAME, f"Ongeldige datum/tijd:\n{exc}")
            return None
        if end < start:
            messagebox.showerror(APP_NAME, "Stoptijd ligt voor starttijd.")
            return None
        return start, end

    def load_and_validate(self):
        adif_paths = self._check_adif_paths()
        if adif_paths is None:
            return
        adif_path = join_paths(adif_paths)

        station = self.var_station.get().strip()
        operator = self.var_operator.get().strip()
        if not station:
            messagebox.showerror(
                APP_NAME, "Vul eerst je roepnaam in voordat je laadt.")
            return

        window = self._get_utc_window()
        if window is None:
            return
        utc_start, utc_end = window

        band = self.var_band.get()

        try:
            records, file_info = load_adif_files(adif_paths)
        except OSError as exc:
            messagebox.showerror(APP_NAME, f"Kon bestand niet lezen:\n{exc}")
            return

        filtered, unclassified, bad_time = select_records(
            records, band, utc_start, utc_end)

        # Save the live station/operator values into settings so they
        # become next time's defaults, and remember this band + path.
        self.settings["station_callsign"] = station
        self.settings["operator"] = operator
        self.settings["last_adif_path"] = adif_path
        self.settings["last_band"] = band
        save_settings(self.settings)

        export_records = [apply_settings_to_record(r, self.settings) for r in filtered]
        # Chronological order; ALL duplicates stay in the export (only the
        # score counts a worked station once).
        export_records = sort_records(export_records)

        self.current_export_records = export_records
        self.loaded_snapshot = self._input_snapshot()
        self.skipped_note = ""
        if len(file_info) > 1:
            total_in = sum(n for _p, n, _a in file_info)
            self.skipped_note = (
                f" {len(file_info)} logbestanden samengevoegd: {total_in} regels, "
                f"{total_in - len(records)} dubbel uit meerdere bestanden verwijderd.")
        if unclassified or bad_time:
            self.skipped_note += (
                f" Let op: {len(unclassified)} zonder band/freq en "
                f"{len(bad_time)} met onbruikbare datum/tijd niet meegenomen.")
        self._refresh_after_data_change(initial_band=band)
        if unclassified or bad_time:
            self._report_skipped(unclassified, bad_time)

    def _report_skipped(self, unclassified, bad_time):
        """Say explicitly which records could not be placed (never silent)."""
        def describe(recs):
            lines = []
            for r in recs[:10]:
                lines.append("   {} {} {}".format(
                    (r.get("call") or "?").strip(),
                    (r.get("qso_date") or "?").strip(),
                    (r.get("time_on") or "?").strip()))
            if len(recs) > 10:
                lines.append(f"   ... en {len(recs) - 10} meer")
            return "\n".join(lines)

        parts = []
        if unclassified:
            parts.append(
                f"{len(unclassified)} QSO's hebben geen BAND en geen bruikbare FREQ "
                f"en kunnen dus niet worden ingedeeld (niet geëxporteerd):\n"
                + describe(unclassified))
        if bad_time:
            parts.append(
                f"{len(bad_time)} QSO's van deze band hebben een onbruikbare "
                f"QSO_DATE/TIME_ON (niet geëxporteerd):\n" + describe(bad_time))
        messagebox.showwarning(APP_NAME, "\n\n".join(parts))

    def _input_snapshot(self):
        """Everything the loaded selection depends on."""
        return (
            self.var_adif_path.get().strip(),
            self.var_station.get().strip(),
            self.var_operator.get().strip(),
            self.var_band.get(),
            self.var_day.get(), self.var_month.get(), self.var_year.get(),
            self.var_start_h.get(), self.var_start_m.get(),
            self.var_stop_h.get(), self.var_stop_m.get(),
        )

    def _is_stale(self):
        return (self.loaded_snapshot is not None
                and self._input_snapshot() != self.loaded_snapshot)

    def _update_export_state(self):
        """
        Enable "Exporteer" only when the loaded data is still what the
        inputs say AND every record is valid. Called after every load, row
        edit and input change, so a changed band/date/window/logfile/
        callsign can never export an old selection.
        """
        if self.loaded_snapshot is None:
            return
        records = self.current_export_records
        if self._is_stale():
            self.validation_ok = False
            self.btn_export.config(state="disabled")
            self.var_status.set(
                "Invoer gewijzigd na het laden -- klik opnieuw op 'Laad & Valideer' "
                "om te kunnen exporteren.")
            return

        band = self.var_band.get()
        if not records:
            self.var_status.set(
                f"Geen QSO's gevonden voor band {band} in dit tijdvenster."
                + getattr(self, "skipped_note", ""))
            self.validation_ok = False
            self.btn_export.config(state="disabled")
            return

        bad_count = sum(0 if validate_record(r)["ok"] else 1 for r in records)
        note = getattr(self, "skipped_note", "")
        if bad_count:
            self.var_status.set(
                f"{len(records)} QSO's geladen, {bad_count} met fouten "
                f"(rood gemarkeerd). Dubbelklik een regel om te corrigeren." + note)
            self.validation_ok = False
            self.btn_export.config(state="disabled")
        else:
            self.var_status.set(
                f"{len(records)} QSO's geladen, allemaal geldig. Klaar om te exporteren."
                + note)
            self.validation_ok = True
            self.btn_export.config(state="normal")

    def _refresh_after_data_change(self, initial_band=None):
        """
        Re-render the grid, re-validate, update the score display and the
        Export button state from self.current_export_records. Called after
        the initial load AND after every in-grid edit, so everything on
        screen always reflects the current data.
        """
        export_records = self.current_export_records
        self._populate_grid(export_records)
        self._update_score_display(export_records)
        self._update_export_state()

    def _update_score_display(self, export_records):
        stations, unique_grid_count, score, _grids = calculate_grid_score(export_records)
        qsos, duplicates, excluded = score_breakdown(export_records)
        # "stations" = every callsign counted once = the QSO points of the rules
        text = (f"{stations} QSO's  x  {unique_grid_count} unieke gridlocators"
                f"  =  {score} punten")
        extra = [f"{qsos} QSO's in export"]
        if duplicates:
            extra.append(f"{duplicates} dubbel (telt niet mee)")
        if excluded:
            extra.append(f"{excluded} uitgesloten (QSO_COMPLETE N/NIL)")
        self.var_score.set(text + "\n(" + ", ".join(extra) + ")")

    def _populate_grid(self, export_records):
        self.tree.delete(*self.tree.get_children())
        if not export_records:
            return

        # The list is kept chronological, so the first row is the one that
        # gets MY_GRIDSQUARE/TX_PWR/ANTENNE in the export file.
        seen_calls = set()

        for idx, rec in enumerate(export_records):
            result = validate_record(rec)
            if result["ok"]:
                status_text = "OK"
            else:
                parts = []
                if result["missing"]:
                    parts.append("ontbreekt: " + ", ".join(result["missing"]))
                if result["bad_gridsquare"]:
                    parts.append("ongeldige gridsquare")
                if result["band_freq_conflict"]:
                    parts.append("band/freq komen niet overeen")
                status_text = "; ".join(parts)

            notes = []
            call = (rec.get("call") or "").strip().upper()
            if not counts_for_score(rec):
                notes.append("telt niet mee: QSO_COMPLETE=" + rec.get("qso_complete", ""))
            elif call in seen_calls:
                notes.append("dubbel (telt niet extra)")
            elif call:
                seen_calls.add(call)
            if notes:
                status_text = status_text + " | " + "; ".join(notes) \
                    if status_text != "OK" else "; ".join(notes)

            is_first = idx == 0
            if is_first:
                status_text = ("EERSTE QSO (+MY_GRIDSQUARE/TX_PWR/ANTENNE) -- " + status_text
                               if status_text != "OK" else "EERSTE QSO (+MY_GRIDSQUARE/TX_PWR/ANTENNE)")

            if not result["ok"]:
                tag = "first_bad" if is_first else "bad"
            elif is_first:
                tag = "first"
            else:
                tag = ""

            values = [rec.get(f, "") for f in EXPORT_FIELDS] + [status_text]
            self.tree.insert("", "end", values=values, tags=(tag,) if tag else ())

    def on_row_double_click(self, event):
        item = self.tree.identify_row(event.y)
        if not item:
            return
        idx = self.tree.index(item)
        if idx >= len(self.current_export_records):
            return
        EditRecordDialog(self.root, self.current_export_records[idx],
                          on_saved=lambda updated: self._apply_row_edit(idx, updated),
                          settings=self.settings, on_open_settings=self.open_settings)

    def _apply_row_edit(self, idx, updated_record):
        self.current_export_records[idx] = updated_record
        # A corrected date/time can change the order: keep it chronological.
        self.current_export_records = sort_records(self.current_export_records)
        self._refresh_after_data_change()

    def show_results(self):
        ResultsDialog(self.root, self)

    def show_statistics(self):
        adif_paths = self._check_adif_paths()
        if adif_paths is None:
            return
        window = self._get_utc_window()
        if window is None:
            return
        band = self.var_band.get()
        try:
            records, _info = load_adif_files(adif_paths)
        except OSError as exc:
            messagebox.showerror(APP_NAME, f"Kon bestand niet lezen:\n{exc}")
            return
        stats = compute_statistics(records, band, *window)
        w_q, w_c = stats["window"]
        l_q, l_c = stats["log"]
        messagebox.showinfo(
            f"Statistiek {band}",
            f"Band {band}\n\n"
            f"In het gekozen tijdvenster:\n"
            f"   {w_q} QSO's, {w_c} unieke callsigns\n\n"
            f"In het hele logbestand:\n"
            f"   {l_q} QSO's, {l_c} unieke callsigns")

    def do_export(self):
        if self._is_stale():
            self._update_export_state()
            messagebox.showerror(
                APP_NAME,
                "De invoer (logbestand, roepnaam, band, datum of tijdvenster) is "
                "gewijzigd na het laden.\nKlik eerst opnieuw op 'Laad & Valideer'.")
            return
        if not self.validation_ok or not self.current_export_records:
            messagebox.showerror(
                APP_NAME, "Laad en valideer eerst de QSO's -- er zijn nog fouten of geen data.")
            return

        # Band comes from the loaded snapshot (== current input, checked above).
        band = self.loaded_snapshot[3]
        # Sort again right before export: manual date/time corrections must
        # never leave the earliest QSO somewhere in the middle of the file.
        records = sort_records(self.current_export_records)
        earliest = records[0]
        # Filename from the earliest record's date, matching the DDAC spec
        # example (DDAC_EXP_<band>_<DDMMYYYY>.adi).
        filename = build_export_filename(band, earliest["qso_date"])
        out_path = os.path.join(OUTPUT_DIR, filename)

        try:
            write_export_file(records, out_path, self.settings, band)
        except (OSError, ValueError) as exc:
            messagebox.showerror(APP_NAME, f"Export mislukt:\n{exc}")
            return

        self.var_status.set(f"Geëxporteerd naar: {out_path}")
        if messagebox.askyesno(
                APP_NAME, f"Export gereed:\n{out_path}\n\nMap openen?"):
            self._open_folder(OUTPUT_DIR)

    @staticmethod
    def _open_folder(path):
        try:
            if sys.platform.startswith("win"):
                os.startfile(path)  # noqa: S606 -- Windows-only call
            elif sys.platform == "darwin":
                os.system(f'open "{path}"')
            else:
                os.system(f'xdg-open "{path}"')
        except OSError:
            pass


def main():
    first_run = not settings_exist()
    root = tk.Tk()
    app = DdacExporterApp(root)
    if first_run:
        # No settings saved yet: ask for the fixed values straight away so
        # they can't be forgotten.
        root.after(300, app.open_settings)
    root.mainloop()


if __name__ == "__main__":
    main()
