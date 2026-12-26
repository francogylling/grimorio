#!/usr/bin/env python3
"""En qué productos puede salir cada carta, para la ficha de la carta en Grimorio: sobres (Play, Collector,
Draft, Set, Jumpstart…) con la probabilidad estimada por sobre, y los productos que los traen (cajas, bundles,
kits de presentación, Draft Night…), más los que traen la carta fija (promo de un bundle, Secret Lair, mazos).

Fuente: MTGJSON (AllPrintings.json): cómo se arma cada sobre (hojas de cartas con su peso) y qué trae cada
producto sellado. Precio de los productos sellados: lista oficial de Card Kingdom (si responde).

    productos/meta.json   {"d": "AAAA-MM-DD", "v": versión de MTGJSON, "n": cartas, "s": sets}
    productos/ab.json     {"<resto del id de Scryfall>": {"b": [[set, sobre, normal, foil], …], "p": [[set, i], …]}}
        b: sobres en que sale y cuántas copias trae en promedio cada sobre (normal y foil).
        p: productos que la traen fija: el producto i de productos/s/<set>.json.
    productos/s/fdn.json  {"n": nombre, "r": fecha, "b": {"play": {"n": nombre del sobre, "p": [[i, sobres, puede variar], …]}},
                           "p": [[nombre, categoría, subtipo, fecha, precio CK, ruta CK, id TCGplayer, código y nombre del set del producto], …]}
        b: cada tipo de sobre del set y los productos que lo traen (el sobre suelto, cajas, bundles, Draft Night…).

La clave de cada carta es como en precios/: el id sin sus 2 primeras letras, recortado a 8 (entero si choca).
Lo corre .github/workflows/reglas.yml cada lunes. Uso local: python3 scripts/update_products.py [AllPrintings.json(.xz)] [ck_sealed.json]
"""
import collections
import datetime
import json
import lzma
import os
import re
import shutil
import sys
import time
import urllib.request

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
OUT = os.environ.get("PRODUCTOS_OUT") or os.path.join(ROOT, "productos")
UA = {"User-Agent": "Grimorio/1.0 (+https://francogylling.github.io/grimorio/)", "Accept": "application/json"}
AP_URL = "https://mtgjson.com/api/v5/AllPrintings.json.xz"
CK_SEALED = "https://api.cardkingdom.com/api/sealed_pricelist"
KEYLEN = 8
SKIP_BOOSTER = re.compile(r"arena|mtgo|online|japanese|(^|-)jp$", re.I)  # sobres digitales o en japonés
# no se listan: cajas de cajas (case), exhibidores, "Set of N" (ya salen sus partes) y canjes digitales
NOT_LISTED = {"booster_case", "bundle_case", "case", "limited_aid_case", "deck_box", "display", "subset", "mtgo_redemption"}
CASE_NAME = re.compile(r"\b(case|display)\b", re.I)
FOREIGN = re.compile(r"\b(japanese|chinese|korean|german|french|italian|spanish|portuguese|russian)\b", re.I)
DIGITAL = re.compile(r"\b(mtgo|magic online|redemption)\b", re.I)
DECK_ZONES = ("commander", "displayCommander", "mainBoard", "sideBoard", "planes", "schemes")


def download(url, tries=3):
    err = None
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=900) as r:
                return r.read()
        except Exception as e:
            err = e
            print("  intento", i + 1, url, type(e).__name__, e)
            time.sleep(15 * (i + 1))
    raise err


def load_allprintings(path=None):
    raw = open(path, "rb").read() if path else download(AP_URL)
    if raw[:6] == b"\xfd7zXZ\x00":
        raw = lzma.decompress(raw)
    elif raw[:2] == b"\x1f\x8b":
        import gzip
        raw = gzip.decompress(raw)
    txt = raw.decode("utf-8")
    del raw  # el archivo pesa cientos de MB: no tener dos copias a la vez
    d = json.loads(txt)
    del txt
    return d.get("meta") or {}, d["data"]


def sig(x):
    return float("%.4g" % x) if x else 0


def low(s):
    return (s or "").strip().lower()


def foreign(p):
    lang = low(p.get("language"))
    return bool(lang and not lang.startswith("english")) or bool(FOREIGN.search(p.get("name") or ""))


def digital(p):
    return low(p.get("subtype")) == "mtgo_redemption" or bool(DIGITAL.search(p.get("name") or ""))


def listed(p):
    return not (low(p.get("category")) in NOT_LISTED or low(p.get("subtype")) in NOT_LISTED or CASE_NAME.search(p.get("name") or ""))


def ck_sealed(path=None):
    """id de Card Kingdom -> (precio, stock, ruta) de los productos sellados."""
    try:
        d = json.load(open(path)) if path else json.loads(download(CK_SEALED, 2))
    except Exception as e:
        print("Card Kingdom (sellado) no respondió:", type(e).__name__, e)
        return {}
    out = {}
    for r in (d.get("data") if isinstance(d, dict) else d) or []:
        try:
            price = round(float(r.get("price_retail") or 0), 2)
        except ValueError:
            price = 0
        if r.get("id") is None or price <= 0:
            continue
        url = (r.get("url") or "").strip().lstrip("/")
        out[str(r["id"])] = (price, int(r.get("qty_retail") or 0), url)
    print("Card Kingdom (sellado):", len(out), "productos con precio")
    return out


def main(ap_path=None, ck_path=None):
    meta, sets = load_allprintings(ap_path)
    print("MTGJSON", meta.get("version"), meta.get("date"), "·", len(sets), "sets")
    ck = ck_sealed(ck_path)

    # uuid de MTGJSON -> id de Scryfall (las dos caras de una carta comparten el id de Scryfall)
    sid = {}
    for code, s in sets.items():
        for c in s.get("cards") or []:
            x = (c.get("identifiers") or {}).get("scryfallId")
            if x:
                sid[c["uuid"]] = x.lower()

    # ---- 1) sobres: copias esperadas de cada carta por sobre ----
    E = collections.defaultdict(lambda: collections.defaultdict(lambda: [0.0, 0.0]))  # uuid -> (set, tipo) -> [normal, foil]
    bnames = {}  # (set, tipo) -> nombre del sobre
    for code, s in sets.items():
        if s.get("isOnlineOnly"):
            continue
        S = low(code)
        for T, cfg in (s.get("booster") or {}).items():
            if SKIP_BOOSTER.search(T) or SKIP_BOOSTER.search(cfg.get("name") or ""):
                continue
            boosters, sheets = cfg.get("boosters") or [], cfg.get("sheets") or {}
            W = cfg.get("boostersTotalWeight") or sum(b.get("weight") or 0 for b in boosters)
            if not W:
                continue
            bnames[(S, T)] = cfg.get("name") or ""
            for b in boosters:
                pv = (b.get("weight") or 0) / W
                for sh_name, count in (b.get("contents") or {}).items():
                    sh = sheets.get(sh_name) or {}
                    cards = sh.get("cards") or {}
                    tw = sh.get("totalWeight") or sum(cards.values())
                    if not tw:
                        continue
                    f = 1 if sh.get("foil") else 0
                    for u, w in cards.items():
                        # copias esperadas: sale count veces de la hoja, cada vez con su peso (en una hoja fija,
                        # como las de Jumpstart, count = totalWeight y el peso es cuántas copias trae)
                        E[u][(S, T)][f] += pv * count * w / tw
    print("sobres:", len(bnames), "tipos en", len({k[0] for k in bnames}), "sets;", len(E), "cartas")

    # ---- 2) productos sellados: qué sobres, cartas y mazos traen (abriendo cajas dentro de cajas) ----
    prods, by_name = {}, {}
    for code, s in sets.items():
        for p in s.get("sealedProduct") or []:
            p = dict(p, _set=low(code), _date=p.get("releaseDate") or s.get("releaseDate") or "")
            prods[p["uuid"]] = p
            by_name[(low(code), low(p.get("name")))] = p
    decks = {}  # (set, nombre) -> mazo
    for code, s in sets.items():
        for d in s.get("decks") or []:
            decks[(low(code), low(d.get("name")))] = dict(d, _set=low(code), _date=d.get("releaseDate") or s.get("releaseDate") or "")
    memo = {}

    def empty():
        return {"packs": collections.Counter(), "cards": [], "decks": [], "var": False}

    def resolve(p, stack=()):
        u = p["uuid"]
        if u in memo:
            return memo[u]
        if u in stack:  # un producto que se contiene a sí mismo (dato roto): nada
            return empty()
        memo[u] = r = walk(p.get("contents") or {}, stack + (u,))
        return r

    def walk(c, stack):
        out = empty()
        for x in c.get("pack") or []:
            out["packs"][(low(x.get("set")), x.get("code"))] += 1
        for x in c.get("card") or []:
            if x.get("uuid"):
                out["cards"].append((x["uuid"], bool(x.get("foil"))))
        for x in c.get("deck") or []:
            out["decks"].append((low(x.get("set")), low(x.get("name"))))
        for x in c.get("sealed") or []:  # cajas dentro de cajas: se multiplican los sobres
            q = prods.get(x.get("uuid")) or by_name.get((low(x.get("set")), low(x.get("name"))))
            if not q:
                continue
            r, n = resolve(q, stack), x.get("count") or 1
            for k, v in r["packs"].items():
                out["packs"][k] += v * n
            out["cards"] += r["cards"]
            out["decks"] += r["decks"]
            out["var"] = out["var"] or r["var"]
        for x in c.get("variable") or []:  # trae una de varias opciones: el máximo de cada sobre y todas las cartas posibles
            cfgs = x.get("configs") or []
            if not cfgs:
                continue
            out["var"] = True
            best = collections.Counter()
            for cc in cfgs:
                r = walk(cc, stack)
                for k, v in r["packs"].items():
                    best[k] = max(best[k], v)
                out["cards"] += r["cards"]
                out["decks"] += r["decks"]
            for k, v in best.items():
                out["packs"][k] += v
        return out

    # ---- 3) archivos por set y referencias de cada carta ----
    SF = {}  # set -> {"n","r","b":{tipo:{"n","p":[]}}, "p":[], "_idx":{uuid: i}}

    def set_of(S):
        return sets.get(S.upper()) or next((v for k, v in sets.items() if low(k) == S), {}) or {}

    def setfile(S):
        if S not in SF:
            s = set_of(S)
            SF[S] = {"n": s.get("name") or S.upper(), "r": s.get("releaseDate") or "", "b": {}, "p": [], "_idx": {}}
        return SF[S]

    def set_name(S):  # el set al que pertenece el producto, para mostrarlo en la ficha
        return set_of(S).get("name") or S.upper()

    def prod_row(p):
        ids = p.get("identifiers") or {}
        c = ck.get(str(ids.get("cardKingdomId") or "")) or ()
        return [p.get("name") or "", low(p.get("category")), low(p.get("subtype")), p.get("_date") or "",
                c[0] if c else None, c[2] if c else "", ids.get("tcgplayerProductId") or "", p["_set"], set_name(p["_set"])]

    def prod_ref(S, key, row):
        f = setfile(S)
        if key not in f["_idx"]:
            f["_idx"][key] = len(f["p"])
            f["p"].append(row)
        return f["_idx"][key]

    def deck_cards(d):
        return [x.get("uuid") for z in DECK_ZONES for x in d.get(z) or [] if x.get("uuid")]

    REF = collections.defaultdict(set)  # uuid -> {(set, i)}
    used_decks = set()
    for u, p in prods.items():
        if foreign(p) or digital(p) or not listed(p):
            continue
        r = resolve(p)
        for (S, T), n in r["packs"].items():
            if (S, T) not in bnames:
                continue
            i = prod_ref(S, u, prod_row(p))
            bt = setfile(S)["b"].setdefault(T, {"n": bnames[(S, T)], "p": []})
            if not any(x[0] == i for x in bt["p"]):
                bt["p"].append([i, n, 1 if r["var"] else 0])
        fixed = [cu for cu, _ in r["cards"]]
        for dk in r["decks"]:
            d = decks.get(dk)
            if d:
                used_decks.add(dk)
                fixed += deck_cards(d)
        if fixed:
            i = prod_ref(p["_set"], u, prod_row(p))
            for cu in fixed:
                REF[cu].add((p["_set"], i))
    # mazos que MTGJSON no lista como producto: el mazo mismo es el producto
    for dk, d in decks.items():
        if dk in used_decks or foreign(d) or DIGITAL.search(d.get("name") or "") or re.search(r"arena|mtgo|online", d.get("type") or "", re.I):
            continue
        cards = deck_cards(d)
        if not cards:
            continue
        i = prod_ref(d["_set"], "deck:" + dk[1], [d.get("name") or "", "deck", low(d.get("type")), d.get("_date") or "", None, "", "", d["_set"], set_name(d["_set"])])
        for cu in cards:
            REF[cu].add((d["_set"], i))

    # ---- 4) por carta (id de Scryfall): sobres y productos ----
    # solo los sobres que vienen en algún producto que se vende (no los de Arena ni hojas sueltas de MTGJSON)
    sold = {(S, T) for S, f in SF.items() for T in f["b"]}
    cards = collections.defaultdict(lambda: {"b": {}, "p": set()})
    for u, m in E.items():
        x = sid.get(u)
        if not x:
            continue
        for k, (n, f) in m.items():
            if k not in sold:
                continue
            o = cards[x]["b"].setdefault(k, [0.0, 0.0])
            o[0] = max(o[0], n)  # las dos caras de una carta: la misma carta, no se suman
            o[1] = max(o[1], f)
    for u, refs in REF.items():
        x = sid.get(u)
        if x:
            cards[x]["p"] |= refs
    print("cartas con datos:", len(cards), "· archivos de set:", len(SF))

    # ---- 5) escribir ----
    tmp = OUT + ".tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(os.path.join(tmp, "s"))
    shards = collections.defaultdict(dict)
    for x, v in cards.items():
        e = {}
        if v["b"]:
            e["b"] = sorted([[S, T, sig(n), sig(f)] for (S, T), (n, f) in v["b"].items() if n or f], key=lambda r: (-(r[2] + r[3]), r[0], r[1]))
        if v["p"]:
            e["p"] = sorted([list(r) for r in v["p"]])
        if e:
            shards[x[:2]][x] = e
    for p in ["%02x" % i for i in range(256)]:
        sh, short = shards.get(p, {}), collections.defaultdict(list)
        for x in sh:
            short[x[2:2 + KEYLEN]].append(x)
        data = {}
        for k, lst in sorted(short.items()):
            if len(lst) == 1:
                data[k] = sh[lst[0]]
            else:
                for x in lst:
                    data[x[2:]] = sh[x]
        json.dump(data, open(os.path.join(tmp, p + ".json"), "w"), ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    for S, f in SF.items():
        f = {k: v for k, v in f.items() if not k.startswith("_")}
        for T in f["b"].values():
            T["p"].sort(key=lambda r: (-r[1], f["p"][r[0]][0]))
        if not re.fullmatch(r"[a-z0-9_]+", S):
            continue
        json.dump(f, open(os.path.join(tmp, "s", S + ".json"), "w"), ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    json.dump({"d": datetime.date.today().isoformat(), "v": meta.get("version") or "", "m": meta.get("date") or "",
               "n": len(cards), "s": len(SF)}, open(os.path.join(tmp, "meta.json"), "w"), separators=(",", ":"), sort_keys=True)
    if len(cards) < int(os.environ.get("PRODUCTOS_MIN", "1000")):
        sys.exit("MTGJSON trajo muy pocas cartas con sobres o productos (%d): se queda lo de antes" % len(cards))
    old_meta = os.path.join(OUT, "meta.json")
    if os.path.exists(old_meta):  # la fecha solo cambia si cambió algo más
        try:
            om, nm = json.load(open(old_meta)), json.load(open(os.path.join(tmp, "meta.json")))
            same = all(open(os.path.join(tmp, f), "rb").read() == open(os.path.join(OUT, f), "rb").read()
                       for f in os.listdir(tmp) if f != "meta.json" and os.path.isfile(os.path.join(tmp, f)) and os.path.exists(os.path.join(OUT, f)))
            if same and {k: v for k, v in om.items() if k != "d"} == {k: v for k, v in nm.items() if k != "d"}:
                nm["d"] = om.get("d", nm["d"])
                json.dump(nm, open(os.path.join(tmp, "meta.json"), "w"), separators=(",", ":"), sort_keys=True)
        except Exception:
            pass
    shutil.rmtree(OUT, ignore_errors=True)
    os.rename(tmp, OUT)
    print("listo:", len(cards), "cartas,", len(SF), "sets")


if __name__ == "__main__":
    main(*(sys.argv[1:3]))
