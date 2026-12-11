#!/usr/bin/env python3
"""Baut die Übersicht und die Port-Seiten (Englisch und Deutsch) aus ports.txt, info/ und den ZIPs in zips/.

Aufruf:
  python3 build.py                     Seiten neu bauen (nur lokal)
  python3 build.py --upload zenonia4   zusätzlich zips/zenonia4.zip als GitHub-Release hochladen (braucht gh);
                                       mehrere Ports mit Komma trennen, "alle" lädt alle hoch
  python3 build.py --texte             Titel und Text aller Releases neu schreiben (Datei bleibt)

Die ZIPs liegen nur lokal in zips/ (nicht im Git). Heruntergeladen werden sie über GitHub-Releases:
ein Release pro Port mit dem Tag <zip-name>, das beim Hochladen ersetzt wird. So bleibt der Link immer gleich.
Größe, MD5 und Datum auf den Seiten kommen aus dem Release, also aus der Datei, die man wirklich bekommt.
"""
import hashlib
import html
import json
import re
import shutil
import subprocess
import sys
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

ROOT = Path(__file__).parent
GITHUB_REPO = "Lamor26/Lamor26-Ports"
BILD_BREITE = 160   # Breite der Vorschaubilder in der Übersicht

# Status: Text (en, de) und Farbe (grün = fertig, orange = in Arbeit)
STATUS = {
    "fertig":      ("Ready", "Fertig", "#3f9a5c"),
    "testversion": ("Testing", "Testversion", "#4a7fc1"),
    "in arbeit":   ("In progress", "In Arbeit", "#d0802c"),
    "geplant":     ("Planned", "Geplant", "#8b949e"),
}

TEXT = {
    "en": {
        "andere": "**English** · [Deutsch](README.de.md)",
        "intro": "My PortMaster ports for Linux handhelds.",
        "kopf": "| | Game | Version | Engine | Status | Get it |",
        "laden": "Download", "kein": "not yet",
        "install_titel": "How to install",
        "install": ["Download the port with the button on its row.",
                    "Copy the file, unopened, into `PortMaster/autoinstall/` on the SD card and start PortMaster.",
                    "Add the game files as the port's page describes."],
        "rechte": "Game files are not included unless a port's page says so. Games and trademarks belong to their owners.",
        "status": "Status", "version": "Version", "engine": "Engine", "entwickler": "Developer",
        "spieldateien": "Game files", "enthalten": "included", "nicht": "not included",
        "getestet_auf": "Tested on", "groesse": "Size", "stand": "Updated",
        "installation": "Installation", "steuerung": "Controls", "aenderungen": "Changes",
        "zurueck": "Back to the overview", "noch_kein": "No download yet: the port is still in progress.",
        "nicht_hier": "Not available for download here.",
        "schritt1": "Copy the downloaded file, unopened, into `PortMaster/autoinstall/` on the SD card and start PortMaster.",
        "getestet": "Tested", "aufl": "Resolution", "geraet": "Device", "fw": "Firmware",
    },
    "de": {
        "andere": "[English](README.md) · **Deutsch**",
        "intro": "Meine PortMaster-Ports für Linux-Handhelds.",
        "kopf": "| | Spiel | Version | Engine | Status | Holen |",
        "laden": "Herunterladen", "kein": "noch nicht",
        "install_titel": "So installierst du einen Port",
        "install": ["Lade den Port mit dem Knopf in seiner Zeile herunter.",
                    "Kopiere die Datei ungeöffnet nach `PortMaster/autoinstall/` auf der SD-Karte und starte PortMaster.",
                    "Füge die Spieldateien hinzu, wie es auf der Seite des Ports steht."],
        "rechte": "Spieldateien sind nicht enthalten, außer es steht auf der Seite des Ports. "
                  "Spiele und Marken gehören ihren Rechteinhabern.",
        "status": "Status", "version": "Version", "engine": "Engine", "entwickler": "Entwickler",
        "spieldateien": "Spieldateien", "enthalten": "enthalten", "nicht": "nicht enthalten",
        "getestet_auf": "Getestet auf", "groesse": "Größe", "stand": "Aktualisiert",
        "installation": "Installation", "steuerung": "Steuerung", "aenderungen": "Änderungen",
        "zurueck": "Zurück zur Übersicht", "noch_kein": "Noch kein Download: Der Port ist noch in Arbeit.",
        "nicht_hier": "Hier nicht zum Herunterladen.",
        "schritt1": "Die heruntergeladene Datei ungeöffnet nach `PortMaster/autoinstall/` auf der SD-Karte kopieren "
                    "und PortMaster starten.",
        "getestet": "Getestet", "aufl": "Auflösung", "geraet": "Gerät", "fw": "Firmware",
    },
}
DATEI = {"en": "README.md", "de": "README.de.md"}

ENGINES = {
    "godot": "Godot", "frt": "Godot (FRT)", "love": "LÖVE", "mono": "Mono",
    "java": "Java", "solarus": "Solarus", "renpy": "Ren'Py", "rlvm": "RLVM",
    "dotnet": ".NET",
}

RES_LISTE = [("480x320", "480x320"), ("640x480", "640x480"), ("720x480", "720x480"),
             ("720x720", "720x720"), ("hoeher", "1280x720+")]


# ---------- kleine Helfer ----------

def komma_liste(text):
    # trennt an Kommas, aber nicht innerhalb von Klammern
    return [t.strip() for t in re.split(r",(?![^()]*\))", text) if t.strip()]


def groesse(n, sprache):
    t = f"{max(1, round(n / 1e3))} KB" if n < 1e6 else f"{n / 1e6:.1f} MB"
    return t.replace(".", ",") if sprache == "de" else t


def release_url(slug):
    return f"https://github.com/{GITHUB_REPO}/releases/download/{slug}/{slug}.zip"


# Knöpfe als eigene SVG-Dateien in assets/: dünne Umrandung, Schrift in der Statusfarbe, kaum Füllung.
# Sieht im hellen und im dunklen GitHub gleich ruhig aus. Die Textbreite wird mit textLength festgelegt.
DOWNLOAD_FARBE = "#3f9a5c"


def svg_knopf(name, text, farbe, pfeil=False, hoehe=24, schrift=12):
    breite_text = round(len(text) * schrift * 0.56)
    links = 26 if pfeil else 12
    breite = links + breite_text + 12
    mitte = hoehe / 2
    teile = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{breite}" height="{hoehe}" viewBox="0 0 {breite} {hoehe}">',
             f'<rect x="0.75" y="0.75" width="{breite - 1.5}" height="{hoehe - 1.5}" rx="{mitte - 0.75}" '
             f'fill="{farbe}" fill-opacity="0.08" stroke="{farbe}" stroke-width="1.5"/>']
    if pfeil:
        teile.append(f'<path d="M14 {mitte - 5}v8m-3.5-3.5 3.5 3.5 3.5-3.5M9.5 {mitte + 5.5}h9" fill="none" '
                     f'stroke="{farbe}" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>')
    teile.append(f'<text x="{links}" y="{mitte + schrift * 0.36:.1f}" textLength="{breite_text}" '
                 f'lengthAdjust="spacingAndGlyphs" fill="{farbe}" font-size="{schrift}" font-weight="600" '
                 f'font-family="-apple-system,Segoe UI,Helvetica,Arial,sans-serif">{html.escape(text)}</text></svg>')
    pfad = ROOT / "assets" / f"{name}.svg"
    pfad.parent.mkdir(exist_ok=True)
    pfad.write_text("".join(teile) + "\n", encoding="utf-8")
    return f"assets/{name}.svg"


def status_badge(status, sprache, tiefe=""):
    en, de, farbe = STATUS[status]
    t = en if sprache == "en" else de
    src = svg_knopf(f"status-{status.replace(' ', '-')}-{sprache}", t, farbe)
    return f'<img src="{tiefe}{src}" alt="{html.escape(t)}">'


def knopf(slug, rel, sprache, tiefe=""):
    t = TEXT[sprache]["laden"]
    g = groesse(rel["groesse"], sprache)
    src = svg_knopf(f"download-{slug}-{sprache}", f"{t} · {g}", DOWNLOAD_FARBE, pfeil=True, hoehe=28, schrift=13)
    return f'<a href="{release_url(slug)}"><img src="{tiefe}{src}" alt="{t} ({g})"></a>'


# ---------- Eingaben lesen ----------

def lies_liste():
    eintraege = []
    for zeile in (ROOT / "ports.txt").read_text(encoding="utf-8").splitlines():
        zeile = zeile.strip()
        if not zeile or zeile.startswith("#"):
            continue
        teile = [t.strip() for t in zeile.split("|")]
        status = teile[0].lower()
        if status not in STATUS or len(teile) < 2:
            print(f"Unbekannter Status, Zeile übersprungen: {zeile}")
            continue
        eintraege.append((status, teile[1]))
    return eintraege


def lies_info(slug):
    info = {}
    pfad = ROOT / "info" / f"{slug}.txt"
    if pfad.exists():
        for z in pfad.read_text(encoding="utf-8").splitlines():
            z = z.strip()
            if not z or z.startswith("#") or ":" not in z:
                continue
            k, v = z.split(":", 1)
            info[k.strip().lower()] = v.strip()
    st = ROOT / "info" / f"{slug}.steuerung_de.md"
    if st.exists():
        info["steuerung_de"] = st.read_text(encoding="utf-8").strip().splitlines()
    return info


def engine_name(runtimes, skript):
    for r in runtimes or []:
        r = r.replace(".squashfs", "")
        if r.startswith("weston"):
            continue
        m = re.match(r"([A-Za-z]+)[_\-]?(.*)", r)
        if not m:
            continue
        name = ENGINES.get(m.group(1).lower(), m.group(1))
        version = re.split(r"-(aarch64|x86)", m.group(2))[0]
        if version.endswith(".mono"):
            return f"{name} {version[:-5]} (C#)"
        return f"{name} {version}".strip()
    if "gmloader" in skript.lower():
        return "GameMaker"
    if "box64" in skript.lower():
        return "box64"
    return "Nativ"


def steuerung(md):
    # der Controls-Abschnitt aus der README des Ports, mit Zwischentexten und allen Tabellen
    teil, aktiv = [], False
    for z in md.splitlines():
        if re.match(r"#+\s*(controls?|steuerung)\b", z, re.I):
            aktiv = True
            continue
        if aktiv:
            if z.startswith("#"):
                break
            teil.append(z.rstrip())
    while teil and not teil[-1].strip():
        teil.pop()
    while teil and not teil[0].strip():
        teil.pop(0)
    return teil


def lies_zip(pfad):
    z = zipfile.ZipFile(pfad)
    namen = [n for n in z.namelist() if not n.endswith("/")]

    def finde(muster):
        for n in namen:
            if "licenses/" in n.lower():
                continue
            if re.search(muster, n, re.I):
                return n

    def text(name):
        return z.read(name).decode("utf-8", errors="replace") if name else ""

    pj = json.loads(text(finde(r"(^|/)port\.json$")) or "{}")
    attr = pj.get("attr", {})
    titel_xml, entwickler = "", ""
    xml_name = finde(r"gameinfo\.xml$")
    if xml_name:
        root = ET.fromstring(text(xml_name))
        el = root.find(".//name")
        titel_xml = el.text.strip() if el is not None and el.text else ""
        dev = root.find(".//developer")
        entwickler = dev.text.strip() if dev is not None and dev.text else ""

    md = text(finde(r"(^|/)readme\.md$"))
    skript = text(finde(r"^[^/]*\.sh$"))

    bilder = {}
    for art, muster in (("cover", r"cover\.(png|jpe?g)$"), ("screenshot", r"screenshot[^/]*\.(png|jpe?g)$")):
        n = finde(muster)
        if n:
            bilder[art] = (Path(n).suffix.lower(), z.read(n))

    inst = attr.get("inst", "")
    url = ""
    for s in attr.get("store") or []:
        url = url or s.get("gameurl", "")
    if not url:
        m = re.search(r"https?://[^\s)]+", inst)
        url = m.group(0).rstrip(".,;") if m else ""
    return {
        "titel": attr.get("title") or titel_xml or Path(pfad).stem,
        "beschreibung": attr.get("desc", ""),
        "installation": inst,
        "spiel_url": url,
        "rtr": attr.get("rtr"),
        "entwickler": entwickler,
        "engine": engine_name(attr.get("runtime"), skript),
        "steuerung": steuerung(md),
        "bilder": bilder,
    }


def eigene_bilder(slug, bilder):
    # bilder/<zip-name>/cover.png|screenshot.png ersetzt oder ergänzt die Bilder aus dem ZIP
    ordner = ROOT / "bilder" / slug
    if ordner.is_dir():
        for p in ordner.iterdir():
            m = re.match(r"(cover|screenshot)\.(png|jpe?g)$", p.name, re.I)
            if m:
                bilder[m.group(1).lower()] = (p.suffix.lower(), p.read_bytes())
    return bilder


def lies_release(slug):
    # Größe, MD5 und Datum der Datei, die das Release gerade ausliefert
    r = subprocess.run(["gh", "release", "view", slug, "-R", GITHUB_REPO, "--json", "assets,body,publishedAt"],
                       capture_output=True, text=True)
    if r.returncode:
        return None
    j = json.loads(r.stdout)
    asset = next((a for a in j["assets"] if a["name"] == f"{slug}.zip"), None)
    if not asset:
        return None
    m = re.search(r"MD5: `([0-9a-f]{32})`", j.get("body", ""))
    datum = (asset.get("updatedAt") or j.get("publishedAt") or "")[:10]
    return {"groesse": asset["size"], "md5": m.group(1) if m else "", "datum": datum}


# ---------- Releases ----------

def release_text(slug, d, info, md5):
    version = info.get("version", "")
    titel = d["titel"] + (f" · game version {version}" if version else "")
    notes = "\n".join([
        f"**{d['titel']}**" + (f" · game version / Spielversion {version}" if version else ""), "",
        f"Copy `{slug}.zip` unopened into `PortMaster/autoinstall/` and start PortMaster.",
        f"`{slug}.zip` ungeöffnet nach `PortMaster/autoinstall/` kopieren und PortMaster starten.", "",
        f"MD5: `{md5}`", "",
        f"Details: https://github.com/{GITHUB_REPO}/tree/main/ports/{slug} · "
        f"[Deutsch](https://github.com/{GITHUB_REPO}/blob/main/ports/{slug}/README.de.md)",
    ])
    return titel, notes


def lade_hoch(slug, d, info):
    zip_pfad = ROOT / "zips" / f"{slug}.zip"
    md5 = hashlib.md5(zip_pfad.read_bytes()).hexdigest()
    titel, notes = release_text(slug, d, info, md5)
    vorhanden = subprocess.run(["gh", "release", "view", slug, "-R", GITHUB_REPO], capture_output=True).returncode == 0
    if vorhanden:
        subprocess.run(["gh", "release", "upload", slug, str(zip_pfad), "-R", GITHUB_REPO, "--clobber"], check=True)
        subprocess.run(["gh", "release", "edit", slug, "-R", GITHUB_REPO, "--title", titel, "--notes", notes],
                       check=True, capture_output=True)
    else:
        subprocess.run(["gh", "release", "create", slug, str(zip_pfad), "-R", GITHUB_REPO,
                        "--title", titel, "--notes", notes], check=True)
    print(f"Hochgeladen: {slug}.zip ({md5[:8]})")


def schreibe_release_text(slug, d, info, rel):
    titel, notes = release_text(slug, d, info, rel["md5"])
    subprocess.run(["gh", "release", "edit", slug, "-R", GITHUB_REPO, "--title", titel, "--notes", notes],
                   check=True, capture_output=True)
    print(f"Release-Text erneuert: {slug}")


# ---------- Seiten ----------

def zelle(v):
    # Markdown-Links, Code und Fett in HTML, weil die zentrierten Tabellen HTML sind
    v = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r'<a href="\2">\1</a>', v)
    v = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", v)
    return re.sub(r"`([^`]+)`", r"<code>\1</code>", v)


def zentriert(zeilen):
    # Markdown-Text mit Tabellen als zentriertes HTML (GitHub zentriert Markdown-Tabellen nicht)
    raus, tab = ['<div align="center">', ""], []

    def tabelle_fertig():
        if not tab:
            return
        zellen = [[c.strip() for c in z.strip().strip("|").split("|")] for z in tab]
        kopf, rumpf = zellen[0], [r for r in zellen[1:] if not all(re.fullmatch(r":?-+:?", c) for c in r)]
        raus.append('<table align="center">')
        raus.append("<tr>" + "".join(f"<th>{zelle(c)}</th>" for c in kopf) + "</tr>")
        raus.extend("<tr>" + "".join(f"<td>{zelle(c)}</td>" for c in r) + "</tr>" for r in rumpf)
        raus.extend(["</table>", ""])
        tab.clear()

    for z in zeilen:
        if z.strip().startswith("|"):
            tab.append(z)
            continue
        tabelle_fertig()
        if z.strip():
            raus += [f"<p>{zelle(z.strip())}</p>", ""]
    tabelle_fertig()
    return raus + ["</div>", ""]

def tests_abschnitt(info, s):
    t = TEXT[s]
    geraete = komma_liste(info.get("geraete", ""))
    res = set()
    for x in komma_liste(info.get("aufloesung", "")):
        m = re.match(r"(\d+)\s*x\s*(\d+)$", x.lower())
        if m:
            key = f"{m.group(1)}x{m.group(2)}"
            res.add(key if key in {k for k, _ in RES_LISTE} else "hoeher")
    if not (res or geraete):
        return []
    z = [f"## {t['getestet']}", ""]
    if geraete:
        z += [f"| {t['geraet']} | {t['fw']} |", "|---|---|"]
        for g in geraete:
            m = re.match(r"^(.*?)\s*\((.*)\)$", g)
            z += [f"| {m.group(1)} | {m.group(2)} |" if m else f"| {g} | – |"]
        z += [""]
    if res:
        z += [f"| {t['aufl']} | |", "|---|:---:|"]
        z += [f"| {name} | {'✅' if k in res else '–'} |" for k, name in RES_LISTE] + [""]
    return z


def schreibe_bilder(slug, bilder):
    ziel = ROOT / "ports" / slug
    if ziel.exists():
        shutil.rmtree(ziel)
    ziel.mkdir(parents=True)
    dateien = {}
    for art, (endung, daten) in bilder.items():
        (ziel / f"{art}{endung}").write_bytes(daten)
        dateien[art] = f"{art}{endung}"
    return dateien


def port_seite(slug, status, d, info, rel, dateien, s):
    t = TEXT[s]
    de = s == "de"
    titel = d["titel"]
    bild = dateien.get("screenshot") or dateien.get("cover")
    z = ['<div align="center">', "", f"# {titel}", "", t["andere"], ""]
    if bild:
        z += [f'<img src="{bild}" width="640" alt="{html.escape(titel)}">', ""]
    z += [knopf(slug, rel, s, "../../") if rel else f"<i>{t['noch_kein'] if status == 'in arbeit' else t['nicht_hier']}</i>", "", "</div>", ""]

    beschreibung = (info.get("beschreibung_de") if de else info.get("beschreibung_en")) or d["beschreibung"]
    if beschreibung:
        z += [beschreibung, ""]

    fakten = [(t["status"], status_badge(status, s, "../../"))]
    if info.get("version"):
        fakten.append((t["version"], info["version"]))
    fakten.append((t["engine"], d["engine"]))
    if d["entwickler"]:
        fakten.append((t["entwickler"], d["entwickler"]))
    if d["rtr"] is True:
        fakten.append((t["spieldateien"], t["enthalten"]))
    elif d["rtr"] is False:
        quelle = f" · [{urllib.parse.urlparse(d['spiel_url']).netloc}]({d['spiel_url']})" if d["spiel_url"] else ""
        fakten.append((t["spieldateien"], t["nicht"] + quelle))
    if info.get("geraete"):
        fakten.append((t["getestet_auf"], ", ".join(komma_liste(info["geraete"]))))
    if info.get("portmaster"):
        fakten.append(("PortMaster", info["portmaster"]))
    if rel:
        fakten.append((t["groesse"], groesse(rel["groesse"], s)))
        if rel["datum"]:
            j, m, tag = rel["datum"].split("-")
            fakten.append((t["stand"], f"{tag}.{m}.{j}" if de else rel["datum"]))
        if rel["md5"]:
            fakten.append(("MD5", f"`{rel['md5']}`"))
    z += ['<div align="center">', "", '<table align="center">']
    z += [f"<tr><td><b>{k}</b></td><td>{zelle(v)}</td></tr>" for k, v in fakten]
    z += ["</table>", "", "</div>", ""]

    inst = (info.get("installation_de") if de else info.get("installation_en")) or d["installation"]
    if rel or inst:
        z += [f"## {t['installation']}", ""]
        z += [f"1. {t['schritt1']}"] + ([f"2. {inst}"] if inst else []) if rel else [inst]
        z += [""]
    st = (info.get("steuerung_de") if de else None) or d["steuerung"]
    if st:
        z += [f'<h2 align="center">{t["steuerung"]}</h2>', ""] + zentriert(st)
    tests = tests_abschnitt(info, s)
    if tests:
        z += [f'<h2 align="center">{tests[0][3:]}</h2>', ""] + zentriert(tests[2:])
    aend = info.get("aenderungen_de" if de else "aenderungen_en") or info.get("aenderungen")
    if aend:
        z += [f"## {t['aenderungen']}", ""] + [f"- {x.strip()}" for x in aend.split(";") if x.strip()] + [""]
    z += [f"[← {t['zurueck']}](../../{DATEI[s]})", ""]
    (ROOT / "ports" / slug / DATEI[s]).write_text("\n".join(z), encoding="utf-8")


def main(upload, texte):
    zeilen = {"en": [], "de": []}
    for status, slug in lies_liste():
        zip_pfad = ROOT / "zips" / f"{slug}.zip"
        if not zip_pfad.exists():
            print(f"Fehlt: {zip_pfad} (Port wird übersprungen)")
            continue
        info = lies_info(slug)
        d = lies_zip(zip_pfad)
        d["bilder"] = eigene_bilder(slug, d["bilder"])
        d["engine"] = info.get("engine") or d["engine"]
        d["titel"] = info.get("titel") or d["titel"]
        d["entwickler"] = info.get("entwickler") or d["entwickler"]
        mit_download = info.get("download", "ja").lower() not in ("nein", "no")
        hochgeladen = mit_download and ("alle" in upload or slug in upload)
        if hochgeladen:
            lade_hoch(slug, d, info)
        rel = lies_release(slug) if mit_download else None
        if mit_download and not rel:
            print(f"Kein Release für {slug}: Seite ohne Download (mit --upload {slug} hochladen)")
        if rel and texte and not hochgeladen:
            schreibe_release_text(slug, d, info, rel)
        dateien = schreibe_bilder(slug, d["bilder"])
        vorschau = dateien.get("cover") or dateien.get("screenshot")
        for s in ("en", "de"):
            port_seite(slug, status, d, info, rel, dateien, s)
            seite = f"ports/{slug}" if s == "en" else f"ports/{slug}/README.de.md"
            # das Bild verlinkt auf die Port-Seite (sonst öffnet GitHub beim Klick nur die Bilddatei)
            bild = (f'<a href="{seite}"><img src="ports/{slug}/{vorschau}" width="{BILD_BREITE}" '
                    f'alt="{html.escape(d["titel"])}"></a>') if vorschau else ""
            holen = knopf(slug, rel, s) if rel else (TEXT[s]["kein"] if status == "in arbeit" else "–")
            zeilen[s].append((len(zeilen[s]), d["titel"].lower(),
                              f"| {bild} | **[{d['titel']}]({seite})** | {info.get('version', '–')} | {d['engine']} "
                              f"| {status_badge(status, s)} | {holen} |"))
        print(f"OK: {d['titel']} ({d['engine']}, {STATUS[status][1]}, Release: {'ja' if rel else 'nein'})")

    for s in ("en", "de"):
        t = TEXT[s]
        r = ["# Lamor26-Ports", "", t["andere"], "", t["intro"], ""]
        r += [t["kopf"], "|:---:|:---:|:---:|:---:|:---:|:---:|"] + [z[2] for z in sorted(zeilen[s])] + [""]
        r += [f"## {t['install_titel']}", ""] + [f"{i}. {x}" for i, x in enumerate(t["install"], 1)] + [""]
        r += [t["rechte"], ""]
        (ROOT / DATEI[s]).write_text("\n".join(r), encoding="utf-8")
    print("README.md und README.de.md erzeugt.")


if __name__ == "__main__":
    args = sys.argv[1:]
    hoch = set()
    if "--upload" in args:
        i = args.index("--upload")
        hoch = set((args[i + 1] if i + 1 < len(args) and not args[i + 1].startswith("--") else "alle").split(","))
    main(hoch, "--texte" in args)
