#!/usr/bin/env python3
"""Precios de Card Kingdom y Mana Pool para la ficha de cada carta en Grimorio.

Los de TCGplayer y Cardmarket ya llegan con cada carta desde Scryfall; estos dos no, y sus listas completas pesan
decenas de MB, así que se bajan aquí una vez al día y se guardan partidas por el id de Scryfall: la app baja solo
el pedacito de la carta que abres (precios/ab.json para un id que empieza con «ab»).

    precios/meta.json  {"d": "AAAA-MM-DD", "ck": "AAAA-MM-DD", "mp": "AAAA-MM-DD", "n": cartas}
    precios/ab.json    {"<resto del id>": {"k": [normal, foil, etched], "q": [stock…], "c": [condición si no es NM…],
                                           "u": [ruta en CK…], "b": [CK te la compra a…], "m": [Mana Pool normal, foil, etched]}}

- La clave es el id sin sus 2 primeras letras, recortado a 8; si dos cartas del mismo archivo coinciden, va entero.
- Un precio que se movió poco (Card Kingdom: menos de 3 % o 5 centavos; Mana Pool: menos de 8 % o 10 centavos)
  conserva el valor anterior, y el stock va por tramos (0, pocas, 4+, 10+, 20+): así el repositorio no crece
  cada día por centavos.
- Si una tienda no responde o trae muy pocas cartas, sus precios anteriores se quedan como estaban.

Card Kingdom sale de su lista oficial (api.cardkingdom.com, con el id de Scryfall, stock y link de cada carta) y Mana Pool
del precio del día que publica MTGJSON (AllPricesToday + cardIdentifiers para pasar de su uuid al id de Scryfall).

Lo corre .github/workflows/precios.yml cada día.
Uso local: python3 scripts/update_prices.py [ck.json] [AllPricesToday.json.xz] [cardIdentifiers.csv.xz]
"""
import datetime
import json
import os
import sys
import time
import urllib.request

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
OUT = os.environ.get("PRECIOS_OUT") or os.path.join(ROOT, "precios")
UA = {"User-Agent": "Grimorio/1.0 (+https://francogylling.github.io/grimorio/)", "Accept": "application/json"}
CK_URL = "https://api.cardkingdom.com/api/v2/pricelist"
MJ_PRICES = "https://mtgjson.com/api/v5/AllPricesToday.json.xz"
MJ_IDS = "https://mtgjson.com/api/v5/csv/cardIdentifiers.csv.xz"
FIN = ("n", "f", "e")  # normal, foil, etched: posición en cada lista
KEYLEN = 8


def fetch(url, path=None, tries=3):
    """Bytes de una URL (o de un archivo local para probar), ya descomprimidos."""
    if path:
        raw = open(path, "rb").read()
    else:
        err, raw = None, None
        for i in range(tries):
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=300) as r:
                    raw = r.read()
                break
            except Exception as e:  # la tienda a veces corta: se reintenta un par de veces
                err = e
                print("  intento", i + 1, url, type(e).__name__, e)
                time.sleep(10 * (i + 1))
        if raw is None:
            raise err
    if raw[:6] == b"\xfd7zXZ\x00":
        import lzma
        raw = lzma.decompress(raw)
    elif raw[:2] == b"\x1f\x8b":
        import gzip
        raw = gzip.decompress(raw)
    return raw


def fetch_json(url, path=None):
    return json.loads(fetch(url, path))


def money(v):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return round(v, 2) if v > 0 else None


def tramo(q):
    """Stock por tramos (0, pocas = 1-3, 4+, 10+, 20+): así una venta suelta no reescribe el archivo."""
    q = int(q or 0)
    return 0 if q <= 0 else 1 if q <= 3 else 4 if q < 10 else 10 if q < 20 else 20


def ck_rows(path=None):
    """Card Kingdom: lista oficial de precios (trae el id de Scryfall de cada producto)."""
    d = fetch_json(CK_URL, path)
    rows = d.get("data") if isinstance(d, dict) else d
    out = {}
    for r in rows or []:
        sid = (r.get("scryfall_id") or "").strip().lower()
        if len(sid) != 36:
            continue
        foil = str(r.get("is_foil")).lower() in ("true", "1")
        etched = "etched" in (r.get("variation") or "").lower()
        i = 2 if etched else 1 if foil else 0
        price, qty, cond = money(r.get("price_retail")), int(r.get("qty_retail") or 0), ""
        if price is None:
            continue
        cv = r.get("condition_values") or {}
        if cv:  # price_retail es el precio NM; qty_retail suma todas las condiciones
            nm_qty = int(cv.get("nm_qty") or 0)
            if nm_qty > 0:
                qty = nm_qty
            else:  # sin NM: la mejor condición que sí tiene (EX, luego VG, luego G), y se dice cuál
                alt = [(money(cv.get(k + "_price")), int(cv.get(k + "_qty") or 0), k.upper()) for k in ("ex", "vg", "g")]
                alt = [a for a in alt if a[0] and a[1] > 0]
                price, qty, cond = alt[0] if alt else (price, 0, "")
        url = (r.get("url") or "").strip().lstrip("/")
        if url.startswith("mtg/"):
            url = url[4:]
        buy = money(r.get("price_buy")) if int(r.get("qty_buying") or 0) > 0 else None
        e = out.setdefault(sid, {})
        old = e.get(i)
        cand = (price, qty, url, buy, cond)
        # dos productos de CK con el mismo id de Scryfall: manda el que tiene stock y, si no, el más barato
        if old is None or (qty > 0) > (old[1] > 0) or ((qty > 0) == (old[1] > 0) and price < old[0]):
            e[i] = cand
    print("Card Kingdom:", len(rows or []), "productos,", len(out), "cartas con id de Scryfall")
    return out


def mp_rows(path=None, ids_path=None):
    """Mana Pool: el precio del día que publica MTGJSON (AllPricesToday), con su tabla uuid -> id de Scryfall."""
    import csv
    import io
    sid = {}
    rd = csv.reader(io.StringIO(fetch(MJ_IDS, ids_path).decode("utf-8")))
    head = next(rd)
    iu, isf = head.index("uuid"), head.index("scryfallId")
    for row in rd:
        if len(row) > isf and len(row[isf]) == 36:
            sid[row[iu]] = row[isf].lower()
    d = fetch_json(MJ_PRICES, path)
    out = {}
    for u, v in (d.get("data") or {}).items():
        mp = ((v.get("paper") or {}).get("manapool") or {}).get("retail") or {}
        x = sid.get(u)
        if not x or not mp:
            continue
        vals = []
        for k in ("normal", "foil", "etched"):
            day = mp.get(k) or {}
            vals.append(money(day[max(day)]) if day else None)
        if any(vals):
            out[x] = vals
    print("Mana Pool (MTGJSON", (d.get("meta") or {}).get("date"), "):", len(out), "cartas con precio")
    return out


# cuánto tiene que moverse un precio para reescribirlo (en dólares y en proporción): menos que eso se queda el de
# antes, para que el repositorio no crezca con cambios de centavos. Mana Pool (el más barato del mercado) se mueve más.
TOL = {"k": (0.05, 0.03), "b": (0.05, 0.05), "m": (0.10, 0.08)}


def near(a, b, tol=(0.05, 0.03)):
    """¿Cambió tan poco que no vale la pena reescribirlo?"""
    if a is None or b is None:
        return a is b
    return abs(a - b) < max(tol[0], tol[1] * b)


def keep_old(new, old, tol=(0.05, 0.03)):
    if not isinstance(old, list):
        return new
    return [o if i < len(old) and isinstance(n, (int, float)) and isinstance(o, (int, float)) and near(n, o, tol) else n
            for i, (n, o) in enumerate(zip(new, old + [None] * len(new)))]


def trim(lst):
    lst = list(lst)
    while lst and lst[-1] in (None, ""):
        lst.pop()
    return lst


def load_old():
    old = {}
    if not os.path.isdir(OUT):
        return old
    for f in os.listdir(OUT):
        if len(f) == 7 and f.endswith(".json"):
            try:
                for k, v in json.load(open(os.path.join(OUT, f))).items():
                    old[f[:2] + k] = v  # clave = comienzo del id (8 o completo)
            except Exception:
                pass
    return old


def main(ck_path=None, mp_path=None, ids_path=None):
    os.makedirs(OUT, exist_ok=True)
    today = datetime.date.today().isoformat()
    meta = {}
    try:
        meta = json.load(open(os.path.join(OUT, "meta.json")))
    except Exception:
        pass
    old = load_old()
    prev_ck = sum(1 for v in old.values() if "k" in v)
    prev_mp = sum(1 for v in old.values() if "m" in v)
    ck = mp = None
    try:
        ck = ck_rows(ck_path)
        if prev_ck and len(ck) < prev_ck * 0.5:
            print("Card Kingdom trajo muy pocas cartas (%d, antes %d): se quedan las de antes" % (len(ck), prev_ck))
            ck = None
    except Exception as e:
        print("Card Kingdom no respondió:", type(e).__name__, e)
    try:
        mp = mp_rows(mp_path, ids_path)
        if prev_mp and len(mp) < prev_mp * 0.5:
            print("Mana Pool trajo muy pocas cartas (%d, antes %d): se quedan las de antes" % (len(mp), prev_mp))
            mp = None
    except Exception as e:
        print("Mana Pool no respondió:", type(e).__name__, e)
    if ck is None and mp is None:
        # sin error rojo (llegaría un correo cada día): la app ya avisa «precios de hace N días»
        print("::warning::Ni Card Kingdom ni Mana Pool respondieron hoy: se quedan los precios de antes")
        return

    # cada carta que ya estaba (con su id completo si alguna tienda lo trae hoy) más las nuevas
    src_ids = set(ck or {}) | set(mp or {})
    known = {k[:2 + KEYLEN]: k for k in src_ids}
    ids = set(src_ids)
    for k in old:
        ids.add(k if len(k) == 36 else known.get(k, k))

    def old_of(sid):
        if len(sid) == 36:
            return old.get(sid) or old.get(sid[:2 + KEYLEN]) or {}
        return old.get(sid, {})

    entries = {}
    for sid in ids:
        o, e = old_of(sid), {}
        if ck is not None:  # Card Kingdom respondió: manda su lista de hoy (si ya no la tiene, se quita)
            c = ck.get(sid) if len(sid) == 36 else None
            if c:
                e["k"] = trim(keep_old([c[i][0] if i in c else None for i in range(3)], o.get("k"), TOL["k"]))
                e["q"] = trim([tramo(c[i][1]) if i in c else None for i in range(3)])
                cond = trim([c[i][4] if i in c else "" for i in range(3)])
                if cond:
                    e["c"] = cond
                u = [c[i][2] if i in c else "" for i in range(3)]
                if u[1] and u[0] and u[1] == u[0] + "-foil":
                    u[1] = "+"  # la ruta foil de CK casi siempre es la normal terminada en «-foil»
                e["u"] = trim(u)
                b = trim(keep_old([c[i][3] if i in c else None for i in range(2)], o.get("b"), TOL["b"]))
                if b:
                    e["b"] = b
        else:
            for f in ("k", "q", "c", "u", "b"):
                if f in o:
                    e[f] = o[f]
        if mp is not None:
            m = mp.get(sid) if len(sid) == 36 else None
            if m:
                e["m"] = trim(keep_old(m, o.get("m"), TOL["m"]))
        elif "m" in o:
            e["m"] = o["m"]
        e = {k: v for k, v in e.items() if v}
        if e:
            entries[sid] = e

    shards = {}
    for sid, e in entries.items():
        shards.setdefault(sid[:2], {})[sid] = e
    written = 0
    for p in ["%02x" % i for i in range(256)]:
        sh = shards.get(p, {})
        short = {}
        for sid in sh:
            short.setdefault(sid[2:2 + KEYLEN], []).append(sid)
        data = {}
        for k8, lst in sorted(short.items()):
            if len(lst) == 1:
                data[k8] = sh[lst[0]]
            else:  # dos ids con el mismo comienzo: van completos
                for sid in lst:
                    data[sid[2:]] = sh[sid]
        path = os.path.join(OUT, p + ".json")
        txt = json.dumps(data, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        if not os.path.exists(path) or open(path).read() != txt:
            open(path, "w").write(txt)
            written += 1
    meta.update({"d": today, "n": len(entries)})
    if ck is not None:
        meta["ck"] = today
    if mp is not None:
        meta["mp"] = today
    json.dump(meta, open(os.path.join(OUT, "meta.json"), "w"), ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    print(len(entries), "cartas con precio;", written, "archivos cambiaron")


if __name__ == "__main__":
    main(*(sys.argv[1:4]))
