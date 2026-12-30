#!/usr/bin/env python3
"""Erzeugt das Bild fuer das MOJURO-Display (Seeed reTerminal E1002, 800 x 480, 6 Farben).

Liest Events, Team und Oeffnungszeiten von mojuro.ch und schreibt anzeige.png.

  python anzeige.py                 Bild von der Website erzeugen
  python anzeige.py --vorschau      zusaetzlich vorschau.png mit den gedaempften Panelfarben
  python anzeige.py --test ORDNER   gespeicherte Seiten statt der Website verwenden
                                    (events.html, team.html, jugendbuero.html)
"""
import argparse
import base64
import io
import os
import re
import sys
import urllib.request
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import qrcode
from bs4 import BeautifulSoup
from PIL import Image, ImageDraw, ImageFont

# ---------------------------------------------------------------- Einstellungen
ANZAHL_EVENTS = 4
QR_ZIEL = "https://www.mojuro.ch"
QR_TEXT = "www.mojuro.ch"
SEITEN = {
    "events": "https://mojuro.ch/events/",
    "team": "https://mojuro.ch/team/",
    "jugendbuero": "https://mojuro.ch/angebote/jugendburo/",
}
# Werden nur verwendet, wenn die Angaben auf der Website nicht gefunden werden.
ERSATZ_ZEITEN = ["Mi 14:00–18:00", "Fr 17:00–20:00"]
ERSATZ_TEAM = [
    ("Andreas Koller", "079 535 29 75"),
    ("Valerie Mäder", "079 535 29 03"),
    ("Ranja Heldner", "079 535 29 79"),
]

HIER = Path(__file__).resolve().parent
BREITE, HOEHE = 800, 480
GRUEN = (187, 209, 67)
SCHWARZ, WEISS = (0, 0, 0), (255, 255, 255)
MONATE = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August",
          "September", "Oktober", "November", "Dezember"]
MONATE_KURZ = ["Jan", "Feb", "März", "April", "Mai", "Juni", "Juli", "Aug",
               "Sept", "Okt", "Nov", "Dez"]
TAGE = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]

# Reihenfolge: Schwarz, Weiss, Rot, Gelb, Blau, Gruen
PANEL_REIN = [(0, 0, 0), (255, 255, 255), (255, 0, 0), (255, 255, 0), (0, 0, 255), (0, 255, 0)]
PANEL_ECHT = [(28, 30, 34), (228, 229, 224), (176, 32, 30), (232, 212, 48), (36, 82, 168), (44, 112, 62)]


def warnung(text):
    print(f"::warning::{text}" if os.environ.get("GITHUB_ACTIONS") else f"Warnung: {text}", file=sys.stderr)


# ---------------------------------------------------------------- Website lesen
def seite(name, testordner=None):
    if testordner:
        html = (Path(testordner) / f"{name}.html").read_text(encoding="utf-8")
    else:
        anfrage = urllib.request.Request(SEITEN[name], headers={"User-Agent": "MOJURO-Display/1.0 (+https://www.mojuro.ch)"})
        for versuch in (1, 2, 3):
            try:
                with urllib.request.urlopen(anfrage, timeout=30) as antwort:
                    html = antwort.read().decode("utf-8")
                break
            except OSError:
                if versuch == 3:
                    raise
    return BeautifulSoup(html, "html.parser")


def text_von(element):
    return re.sub(r"\s+", " ", element.get_text(" ")).strip()


def lies_datum(text):
    """'9. Januar 2027' oder '12. bis 16. Juli 2027' -> (Beginn, Ende)"""
    treffer = re.findall(r"(\d{1,2})\.\s*(" + "|".join(MONATE) + r")?\s*(\d{4})?", text)
    monat = jahr = None
    daten = []
    for t, m, j in reversed(treffer):          # fehlender Monat / fehlendes Jahr steht weiter hinten
        monat = MONATE.index(m) + 1 if m else monat
        jahr = int(j) if j else jahr
        if monat and jahr:
            daten.append(date(jahr, monat, int(t)))
    if not daten:
        raise ValueError(f"Datum nicht erkannt: {text!r}")
    return min(daten), max(daten)


def uhrzeit(text):
    h, m = re.match(r"(\d{1,2})[:.](\d{2})", text).groups()
    return f"{int(h):02d}:{m}"


def lies_events(suppe, heute):
    artikel = suppe.select("article.event")
    events, fehler = [], 0
    for a in artikel:
        try:
            beginn, ende = lies_datum(text_von(a.h3))
            titel = text_von(a.h2)
        except (ValueError, AttributeError) as e:
            fehler += 1
            warnung(f"Event übersprungen: {e}")
            continue
        zeit = ort = ""
        absaetze = [text_von(p) for p in a.select("div > p")]
        for i, p in enumerate(absaetze):
            bereich = re.fullmatch(r"von (\d{1,2}[:.]\d{2}) bis (\d{1,2}[:.]\d{2}) Uhr", p)
            start = re.fullmatch(r"(?:ab|um) (\d{1,2}[:.]\d{2}) Uhr", p)
            if bereich:
                zeit = "–".join(uhrzeit(z) for z in bereich.groups())
            elif start:
                zeit = "ab " + uhrzeit(start.group(1))
            elif i == 0 and len(p) <= 50 and not p.endswith((".", "!", "?")):
                ort = p                         # der Ort steht immer im ersten Absatz
        if ende >= heute:
            events.append({"beginn": beginn, "ende": ende, "titel": titel, "zeit": zeit, "ort": ort})
    if artikel and fehler == len(artikel):
        raise RuntimeError("Kein einziges Event lesbar. Wurde die Website umgebaut?")
    if not artikel:
        warnung("Keine Events auf der Website gefunden.")
    events.sort(key=lambda e: (e["beginn"], e["zeit"]))
    return events[:ANZAHL_EVENTS]


def lies_team(suppe):
    team = []
    for a in suppe.select("article.member"):
        nummer = re.search(r"Mobile:\s*([\d ]{10,})", text_von(a))
        if a.h2 and nummer:
            team.append((text_von(a.h2), nummer.group(1).strip()))
    if not team:
        warnung("Team nicht gefunden, Ersatzangaben verwendet.")
    return (team or ERSATZ_TEAM)[:4]


def lies_zeiten(suppe):
    text = text_von(suppe)
    text = text[text.find("Öffnungszeiten"):] if "Öffnungszeiten" in text else ""
    treffer = re.findall(r"(" + "|".join(TAGE) + r") (\d{1,2}[:.]\d{2}) bis (\d{1,2}[:.]\d{2}) Uhr", text)
    if not treffer:
        warnung("Öffnungszeiten nicht gefunden, Ersatzangaben verwendet.")
    zeiten = [f"{t[:2]} {uhrzeit(a)}–{uhrzeit(b)}" for t, a, b in treffer]
    return (zeiten or ERSATZ_ZEITEN)[:4]


# ---------------------------------------------------------------- Zeichnen
def lade_schrift(geheimnis, ersatz):
    """Serifa kommt aus den GitHub-Secrets, sonst Roboto Slab."""
    inhalt = os.environ.get(geheimnis, "").strip()
    if inhalt:
        from fontTools.ttLib import TTFont
        schrift = TTFont(io.BytesIO(base64.b64decode(inhalt)))
        schrift.flavor = None
        puffer = io.BytesIO()
        schrift.save(puffer)
        return puffer.getvalue()
    return (HIER / "schrift" / ersatz).read_bytes()


class Zeichner:
    def __init__(self):
        self.bild = Image.new("RGB", (BREITE, HOEHE), WEISS)
        self.stift = ImageDraw.Draw(self.bild)
        self.daten = {"fett": lade_schrift("SERIFA_BOLD", "RobotoSlab-Bold.ttf"),
                      "mittel": lade_schrift("SERIFA_MEDIUM", "RobotoSlab-Medium.ttf")}
        self.zwischenspeicher = {}

    def schrift(self, schnitt, groesse):
        k = (schnitt, groesse)
        if k not in self.zwischenspeicher:
            self.zwischenspeicher[k] = ImageFont.truetype(io.BytesIO(self.daten[schnitt]), groesse)
        return self.zwischenspeicher[k]

    def laenge(self, text, schnitt, groesse):
        return self.stift.textlength(text, font=self.schrift(schnitt, groesse))

    def text(self, x, y, text, schnitt, groesse, zeile, anker="l"):
        """y ist die Oberkante der Zeile, zeile ihre Hoehe."""
        s = self.schrift(schnitt, groesse)
        oben, unten = self.schrift("fett", groesse).getmetrics()   # gemeinsame Grundlinie
        self.stift.text((x, round(y + (zeile - oben - unten) / 2 + oben)), text, font=s, fill=SCHWARZ, anchor=anker + "s")

    def passend(self, text, schnitt, groesse, platz, minimum):
        """Zu lange Texte erst verkleinern, dann mit … kuerzen."""
        while groesse > minimum and self.laenge(text, schnitt, groesse) > platz:
            groesse -= 1
        if self.laenge(text, schnitt, groesse) > platz:
            while text and self.laenge(text + "…", schnitt, groesse) > platz:
                text = text[:-1].rstrip(" ,:–")
            text += "…"
        return text, groesse

    def grafik(self, datei, x, y, breite):
        g = Image.open(HIER / "grafik" / datei).convert("RGBA")
        g = g.resize((breite, round(g.height * breite / g.width)), Image.LANCZOS)
        self.bild.paste(g, (round(x), round(y)), g)
        return g.height


def zeichne(events, team, zeiten):
    z = Zeichner()
    rand, rechts = 28, BREITE - 28

    # Kopf
    z.text(rand, 25, "Nächste Events", "fett", 36, 42)
    z.grafik("mojuro.png", rechts - 170, 23, 170)

    # Events
    if not events:
        z.text(rand, 160, "Neue Events folgen bald.", "fett", 28, 36)
    platz = rechts - 114
    for i, e in enumerate(events):
        oben = 84 + i * 64
        z.stift.rounded_rectangle((rand, oben + 4, rand + 65, oben + 58), 14, fill=GRUEN)
        z.text(rand + 33, oben + 6, f"{e['beginn'].day}.", "fett", 28, 29, "m")
        z.text(rand + 33, oben + 35, MONATE_KURZ[e["beginn"].month - 1], "fett", 18, 20, "m")
        titel, groesse = z.passend(e["titel"], "fett", 25, platz, 20)
        z.text(114, oben + 5, titel, "fett", groesse, 30)
        wann = TAGE[e["beginn"].weekday()]
        if e["ende"] > e["beginn"]:
            wann += f" bis {TAGE[e['ende'].weekday()]}, {e['ende'].day}. {MONATE[e['ende'].month - 1]}"
        zeile = " ".join(t for t in (wann, e["zeit"]) if t) + (f", {e['ort']}" if e["ort"] else "")
        zeile, groesse = z.passend(zeile, "mittel", 17, platz, 15)
        z.text(114, oben + 35, zeile, "mittel", groesse, 23)

    # Fussbereich
    z.stift.rectangle((rand, 348, rechts - 1, 350), fill=SCHWARZ)
    mitte = 414
    logo = (rand, 363, 112, 102)
    z.grafik("jugendbuero.png", logo[0], logo[1], logo[2])
    abstand = 30 if len(zeiten) <= 3 else 25
    for i, t in enumerate(zeiten):
        z.text(156, mitte - len(zeiten) * abstand / 2 + i * abstand, t, "fett", 20, abstand)
    ende_links = 156 + max(z.laenge(t, "fett", 20) for t in zeiten)

    qr = qrcode.QRCode(border=0, box_size=3, error_correction=qrcode.constants.ERROR_CORRECT_M)
    qr.add_data(QR_ZIEL)
    qr_bild = qr.make_image().convert("RGB")
    breite_rechts = max(qr_bild.width, round(z.laenge(QR_TEXT, "fett", 16)))
    qr_mitte = rechts - breite_rechts / 2
    z.bild.paste(qr_bild, (round(qr_mitte - qr_bild.width / 2), 364))
    z.text(qr_mitte, 364 + qr_bild.height + 5, QR_TEXT, "fett", 16, 20, "m")

    abstand = 30 if len(team) <= 3 else 25
    groesse = 20
    frei = rechts - breite_rechts - ende_links
    while True:
        namen = max(z.laenge(n, "mittel", groesse) for n, _ in team)
        block = namen + 16 + max(z.laenge(t, "fett", groesse) for _, t in team)
        if block <= frei - 40 or groesse <= 15:
            break
        groesse -= 1
    x = round(ende_links + (frei - block) / 2)
    for i, (name, nummer) in enumerate(team):
        y = mitte - len(team) * abstand / 2 + i * abstand
        z.text(x, y, name, "mittel", groesse, abstand)
        z.text(round(x + namen + 16), y, nummer, "fett", groesse, abstand)
    return z.bild, logo


# ---------------------------------------------------------------- Auf 6 Farben reduzieren
def auf_panel(bild, logo):
    """Liefert die Nummer der Panelfarbe je Bildpunkt. Text wird hart schwarz/weiss,
    das MOJURO-Gruen entsteht als Raster aus Gelb, Gruen und Weiss."""
    schwarz, weiss = PANEL_ECHT[0], PANEL_ECHT[1]
    quelle = bild.load()
    rest = [[[schwarz[i] + quelle[x, y][i] * (weiss[i] - schwarz[i]) / 255 for i in range(3)]
             for x in range(BREITE)] for y in range(HOEHE)]
    ergebnis = Image.new("P", (BREITE, HOEHE))
    ziel = ergebnis.load()
    logofarben = [((255, 255, 255), 1), ((41, 24, 130), 4), ((221, 55, 143), 2), ((221, 233, 62), None)]
    lx, ly, lb, lh = logo
    for y in range(HOEHE):
        for x in range(BREITE):
            r, g, b = quelle[x, y]
            if lx <= x < lx + lb and ly <= y < ly + lh:      # Pink -> Rot, Dunkelblau -> Blau
                nr = min(logofarben, key=lambda f: sum((f[0][i] - (r, g, b)[i]) ** 2 for i in range(3)))[1]
                if nr is not None:
                    ziel[x, y] = nr
                    continue
            hell = .3 * r + .59 * g + .11 * b
            if max(r, g, b) - min(r, g, b) < 30:
                ziel[x, y] = 0 if hell < 145 else 1
                continue
            if hell < 105:
                ziel[x, y] = 0
                continue
            c = rest[y][x]
            nr = min((1, 3, 5), key=lambda n: sum((PANEL_ECHT[n][i] - c[i]) ** 2 for i in range(3)))
            ziel[x, y] = nr
            for dx, dy, anteil in ((1, 0, 7), (-1, 1, 3), (0, 1, 5), (1, 1, 1)):
                X, Y = x + dx, y + dy
                if 0 <= X < BREITE and Y < HOEHE:
                    for i in range(3):
                        rest[Y][X][i] = max(-60, min(315, rest[Y][X][i] + (c[i] - PANEL_ECHT[nr][i]) * anteil / 16))
    return ergebnis


def speichern(bild, farben, datei):
    kopie = bild.copy()
    kopie.putpalette([w for f in farben for w in f])
    kopie.convert("RGB").save(datei)


def main():
    p = argparse.ArgumentParser(description="Bild für das MOJURO-Display erzeugen")
    p.add_argument("--vorschau", action="store_true")
    p.add_argument("--test", metavar="ORDNER")
    p.add_argument("--datum", type=date.fromisoformat, help="Stichtag JJJJ-MM-TT, nur zum Testen")
    p.add_argument("--ausgabe", default=str(HIER / "anzeige.png"))
    a = p.parse_args()

    heute = a.datum or datetime.now(ZoneInfo("Europe/Zurich")).date()
    events = lies_events(seite("events", a.test), heute)      # Fehler hier brechen ab: altes Bild bleibt stehen
    try:
        team = lies_team(seite("team", a.test))
    except OSError as e:
        warnung(f"Teamseite nicht erreichbar: {e}")
        team = ERSATZ_TEAM
    try:
        zeiten = lies_zeiten(seite("jugendbuero", a.test))
    except OSError as e:
        warnung(f"Jugendbüro-Seite nicht erreichbar: {e}")
        zeiten = ERSATZ_ZEITEN

    for e in events:
        print(e["beginn"], e["zeit"], "|", e["titel"], "|", e["ort"])
    print(zeiten, team, sep="\n")
    bild, logo = zeichne(events, team, zeiten)
    fertig = auf_panel(bild, logo)
    speichern(fertig, PANEL_REIN, a.ausgabe)
    if a.vorschau:
        speichern(fertig, PANEL_ECHT, Path(a.ausgabe).with_name("vorschau.png"))


if __name__ == "__main__":
    main()
