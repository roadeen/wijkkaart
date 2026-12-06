"""
Genereert de interactieve wijkkaart (HTML) uit de Google Sheet met adressen.

Verbeterde versie (overgenomen uit wijkkaart-zwolle):
  * De kaart is een lichte Leaflet-pagina: de adressen staan als compacte JSON in de
    HTML en popups worden pas bij een klik opgebouwd. Daardoor is de pagina veel
    kleiner dan de folium-versie (één popup-HTML per marker, ~10 MB).
  * De HTML wordt niet via de GitHub API gecommit: de GitHub Action publiceert hem
    direct naar GitHub Pages. Dus geen GITHUB_TOKEN nodig en de repo groeit niet
    elk uur met een nieuwe kaart.

Gebruik:
    python generate_map.py                        # leest de Google Sheet
    python generate_map.py --xlsx adressen.xlsx   # lokaal testen met een Excel-bestand

Environment variables:
    GOOGLE_CREDENTIALS_JSON  inhoud van credentials.json (anders: credentials.json in deze map)
    SHEET_ID                 optioneel: ID van de sheet (uit de URL); anders wordt op naam gezocht
    SHEET_NAME               optioneel: naam van de sheet (standaard Adressen_Checklist)
    CARTO_API_KEY            optioneel: CARTO basemaps key
"""
import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

# ----------------------------
# 1. Instellingen
# ----------------------------
SHEET_NAME = os.environ.get("SHEET_NAME") or "Adressen_Checklist"
SHEET_ID = os.environ.get("SHEET_ID") or None
WORKSHEET = "Master_Sheet"
CARTO_API_KEY = os.environ.get("CARTO_API_KEY", "")
TITEL = "Wijkkaart Rotterdam"
OUTPUT = "site/index.html"

OPMERKING_COLOR = "#9b59b6"  # paars
AFGEVINKT_WAARDEN = {"ja", "j", "yes", "true", "waar", "x", "✓", "✔", "1"}


# ----------------------------
# 2. Data ophalen
# ----------------------------
def lees_google_sheet():
    import gspread

    creds_json = os.environ.get("GOOGLE_CREDENTIALS_JSON")
    if creds_json:
        client = gspread.service_account_from_dict(json.loads(creds_json))
    else:
        client = gspread.service_account(filename="credentials.json")

    sh = client.open_by_key(SHEET_ID) if SHEET_ID else client.open(SHEET_NAME)
    # UNFORMATTED_VALUE: getallen komen als getal binnen, ongeacht de landinstelling
    # van de sheet (bij NL-instelling zou 52,51 anders als tekst binnenkomen).
    data = sh.worksheet(WORKSHEET).get_all_records(value_render_option="UNFORMATTED_VALUE")
    return pd.DataFrame(data)


def naar_float(v):
    if isinstance(v, (int, float)):
        return float(v)
    return float(str(v).strip().replace(",", "."))


def is_afgevinkt(v):
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() in AFGEVINKT_WAARDEN


def schoon(v):
    s = "" if v is None else str(v).strip()
    return "" if s.lower() == "nan" else s


# ----------------------------
# 3. Groeperen per locatie
# ----------------------------
def bouw_groepen(df):
    """Eén marker per gebouw (kolom pand_id), zodat alle woningen in een flat samen in
    één popup staan. Zonder pand_id wordt (zoals in het origineel) op exacte
    coördinaten gegroepeerd. De marker staat op het gemiddelde punt van de groep."""
    groepen, overgeslagen = {}, []
    for row in df.to_dict("records"):
        adres = schoon(row.get("Adres")) or "Onbekend adres"
        try:
            lat, lon = naar_float(row["lat"]), naar_float(row["lon"])
        except (KeyError, TypeError, ValueError) as e:
            overgeslagen.append(f"{adres} (fout: {e})")
            continue
        if lat == 0 or lon == 0:
            overgeslagen.append(f"{adres} (lat=0, lon=0)")
            continue
        if not (50.5 <= lat <= 53.7 and 3.0 <= lon <= 7.5):
            overgeslagen.append(f"{adres} (buiten NL)")
            continue

        pand = schoon(row.get("pand_id"))
        key = f"pand:{pand}" if pand else f"{lat:.6f},{lon:.6f}"
        g = groepen.setdefault(key, {"lat": 0.0, "lon": 0.0, "adressen": []})
        g["lat"] += lat
        g["lon"] += lon
        g["adressen"].append([adres, 1 if is_afgevinkt(row.get("Afgevinkt")) else 0, schoon(row.get("Opmerkingen"))])

    resultaat = []
    for g in groepen.values():
        n = len(g["adressen"])
        resultaat.append([round(g["lat"] / n, 6), round(g["lon"] / n, 6), g["adressen"]])
    return resultaat, overgeslagen


# ----------------------------
# 4. HTML
# ----------------------------
HTML = r"""<!DOCTYPE html>
<html lang="nl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">
<title>__TITEL__</title>
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css">
<link rel="stylesheet" href="https://unpkg.com/leaflet.markercluster@1.5.3/dist/MarkerCluster.css">
<link rel="stylesheet" href="https://unpkg.com/leaflet.locatecontrol@0.81.0/dist/L.Control.Locate.min.css">
<style>
  html, body, #map { height: 100%; margin: 0; }
  body { font-family: Arial, sans-serif; }
  .info { background: #fff; padding: 8px 12px; border-radius: 8px; box-shadow: 0 1px 5px rgba(0,0,0,.3); font-size: 13px; line-height: 1.5; }
  .info b { font-size: 14px; }
  .info .bar { height: 6px; background: #eee; border-radius: 3px; margin: 4px 0; overflow: hidden; }
  .info .bar div { height: 100%; background: #28a745; }
  .info .legend span { display: inline-block; width: 10px; height: 10px; border-radius: 50%; margin: 0 3px 0 8px; vertical-align: middle; }
  .info .legend span:first-child { margin-left: 0; }
  .leaflet-popup-content-wrapper { border-radius: 8px; }
  .leaflet-popup-content { margin: 0; }
  .popup { min-width: 240px; max-width: 380px; }
  .popup .kop { background: #f8f9fa; padding: 10px 12px; border-left: 4px solid #007bff; border-radius: 8px 8px 0 0; font-weight: bold; }
  .popup .lijst { max-height: 50vh; overflow-y: auto; -webkit-overflow-scrolling: touch; padding: 4px 12px 10px; }
  .popup .adres { padding: 6px 0; border-bottom: 1px solid #eee; }
  .popup .adres:last-child { border-bottom: 0; }
  .popup .opm { margin: 4px 0 0; padding: 6px 8px; background: #f8f0ff; border-left: 3px solid __OPM__; border-radius: 4px; font-size: 12px; white-space: pre-wrap; overflow-wrap: anywhere; }
  .cluster div { width: 40px; height: 40px; border-radius: 50%; display: flex; align-items: center; justify-content: center; box-shadow: 0 2px 5px rgba(0,0,0,.3); color: #fff; font-weight: bold; }
  @media (max-width: 768px) { .leaflet-popup { max-width: 90vw !important; } .info { font-size: 12px; } }
</style>
</head>
<body>
<div id="map"></div>
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<script src="https://unpkg.com/leaflet.markercluster@1.5.3/dist/leaflet.markercluster.js"></script>
<script src="https://unpkg.com/leaflet.locatecontrol@0.81.0/dist/L.Control.Locate.min.js"></script>
<script>
// [lat, lon, [[adres, afgevinkt (0/1), opmerking], ...]]
const GROEPEN = __DATA__;
const BIJGEWERKT = "__BIJGEWERKT__";
const OPM = "__OPM__";
const CARTO_KEY = "__CARTO__";

function kleur(pct) {
  if (pct >= 100) return '#28a745';
  if (pct >= 75) return '#7cb342';
  if (pct >= 50) return '#ffc107';
  if (pct >= 25) return '#fd7e14';
  return '#dc3545';
}
function esc(s) {
  return String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}

const map = L.map('map', { preferCanvas: true, zoomControl: true, maxZoom: 20 });
L.tileLayer('https://basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}.png' + (CARTO_KEY ? '?key=' + CARTO_KEY : ''), {
  attribution: '&copy; OpenStreetMap contributors &copy; CARTO &middot; adressen: BAG/PDOK',
  // CARTO levert tegels t/m zoom 18 (daarboven 403 = grijs scherm).
  // Leaflet vergroot de zoom-18-tegels voor zoom 19 en 20.
  maxNativeZoom: 18,
  maxZoom: 20
}).addTo(map);
L.control.scale({ imperial: false }).addTo(map);
L.control.locate({ flyTo: true, strings: { title: 'Toon mijn locatie' } }).addTo(map);

const cluster = L.markerClusterGroup({
  chunkedLoading: true,
  maxClusterRadius: z => (z < 15 ? 60 : 30),
  disableClusteringAtZoom: 19,
  spiderfyOnMaxZoom: true,
  showCoverageOnHover: false,
  spiderfyDistanceMultiplier: 1.5,
  iconCreateFunction: function (c) {
    let tot = 0, klaar = 0, opm = false;
    c.getAllChildMarkers().forEach(m => { tot += m.options.tot; klaar += m.options.klaar; opm = opm || m.options.opm; });
    const pct = tot ? klaar / tot * 100 : 0;
    const fs = tot > 99 ? 11 : (tot > 9 ? 13 : 14);
    const rand = opm ? '4px solid ' + OPM : '3px solid #fff';
    return L.divIcon({
      html: '<div style="background:' + kleur(pct) + ';border:' + rand + ';font-size:' + fs + 'px">' + (tot > 999 ? '999+' : tot) + '</div>',
      className: 'cluster', iconSize: L.point(40, 40)
    });
  }
});

function popup(g) {
  const lijst = g[2];
  let h = '<div class="popup"><div class="kop">📍 ' + lijst.length + ' adres' + (lijst.length > 1 ? 'sen' : '') + ' op deze locatie</div><div class="lijst">';
  lijst.forEach(a => {
    h += '<div class="adres">' + (a[1] ? '✅ ' : '⬜ ') + esc(a[0]);
    if (a[2]) h += '<div class="opm"><b>💬 Opmerking:</b> ' + esc(a[2]) + '</div>';
    h += '</div>';
  });
  return h + '</div></div>';
}

let totaal = 0, totaalKlaar = 0;
const markers = GROEPEN.map(g => {
  const tot = g[2].length;
  const klaar = g[2].reduce((s, a) => s + a[1], 0);
  const opm = g[2].some(a => a[2]);
  totaal += tot; totaalKlaar += klaar;
  const m = L.circleMarker([g[0], g[1]], {
    radius: 7 + Math.min(tot - 1, 5),
    color: opm ? OPM : '#fff', weight: opm ? 3 : 1.5,
    fillColor: kleur(klaar / tot * 100), fillOpacity: 0.85,
    tot: tot, klaar: klaar, opm: opm
  });
  m.bindPopup(() => popup(g), { maxWidth: 400, autoClose: true });
  m.bindTooltip(tot + ' adres' + (tot > 1 ? 'sen' : ''));
  return m;
});
cluster.addLayers(markers);
map.addLayer(cluster);
if (markers.length) map.fitBounds(cluster.getBounds(), { maxZoom: 16 }); else map.setView([51.917, 4.468], 14);

const info = L.control({ position: 'bottomleft' });
info.onAdd = function () {
  const d = L.DomUtil.create('div', 'info');
  const pct = totaal ? (totaalKlaar / totaal * 100) : 0;
  d.innerHTML = '<b>__TITEL__</b><br>' + totaalKlaar.toLocaleString('nl-NL') + ' van ' + totaal.toLocaleString('nl-NL') +
    ' adressen afgevinkt (' + pct.toFixed(1).replace('.', ',') + '%)<div class="bar"><div style="width:' + pct + '%"></div></div>' +
    '<div class="legend"><span style="background:#dc3545"></span>&lt;25% <span style="background:#fd7e14"></span>25 <span style="background:#ffc107"></span>50 <span style="background:#7cb342"></span>75 <span style="background:#28a745"></span>100% <span style="background:#fff;border:2px solid ' + OPM + '"></span>opmerking</div>' +
    '<small>Bijgewerkt: ' + BIJGEWERKT + '</small>';
  L.DomEvent.disableClickPropagation(d);
  return d;
};
info.addTo(map);
</script>
</body>
</html>
"""


def render_html(groepen):
    data = json.dumps(groepen, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    nu = datetime.now(ZoneInfo("Europe/Amsterdam")).strftime("%d-%m-%Y %H:%M")
    return (HTML.replace("__DATA__", data)
                .replace("__TITEL__", TITEL)
                .replace("__BIJGEWERKT__", nu)
                .replace("__OPM__", OPMERKING_COLOR)
                .replace("__CARTO__", CARTO_API_KEY))


# ----------------------------
# 5. Main
# ----------------------------
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--xlsx", help="lees een lokaal Excel-bestand i.p.v. de Google Sheet")
    ap.add_argument("--output", default=OUTPUT)
    args = ap.parse_args()

    if args.xlsx:
        print(f"📂 Data lezen uit {args.xlsx}...")
        df = pd.read_excel(args.xlsx, sheet_name=0)
    else:
        print("☁️  Data ophalen uit Google Sheets...")
        try:
            df = lees_google_sheet()
        except Exception as e:
            print(f"❌ Google Sheets fout: {type(e).__name__}: {e}")
            sys.exit(1)

    print(f"📊 Totaal rijen: {len(df)}")
    groepen, overgeslagen = bouw_groepen(df)
    n_adressen = sum(len(g[2]) for g in groepen)
    n_klaar = sum(a[1] for g in groepen for a in g[2])
    n_opm = sum(1 for g in groepen for a in g[2] if a[2])

    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_html(groepen), encoding="utf-8")
    (out.parent / ".nojekyll").touch()

    print(f"📍 {n_adressen} adressen in {len(groepen)} markers, {n_klaar} afgevinkt, {n_opm} opmerkingen")
    if overgeslagen:
        print(f"⚠️  Overgeslagen adressen ({len(overgeslagen)}):")
        for a in overgeslagen[:10]:
            print(f"   - {a}")
        if len(overgeslagen) > 10:
            print(f"   ... en {len(overgeslagen) - 10} meer")
    print(f"✅ Kaart opgeslagen: {out} ({out.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
