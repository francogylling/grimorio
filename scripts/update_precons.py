"""Baja la lista de productos preconstruidos (mazos de Commander, starter kits, Beginner Box,
Jumpstart, Welcome Decks, challenger decks, Secret Lair...) y la guarda compacta en precons.json
para "Producto completo" (Colección) e "Importar decks → Precons" (Decks) de Grimorio.

Fuentes, en este orden (la primera que tenga un mazo manda):
  1. mtg.wtf (github.com/taw/magic-search-engine, data/decks.json): la más completa y al día.
  2. MTGJSON (DeckList.json + decks/<archivo>.json): suma los mazos que a mtg.wtf le falten.
  3. precons_extra.json en la raíz del repo: mazos agregados a mano (mismo formato que precons.json)
     cuando ninguna de las dos fuentes los tiene todavía. La app también lo lee directo.
Identidad de color de cada producto: datos masivos de Scryfall (oracle cards).

Uso local: python3 scripts/update_precons.py [decks.json de mtg.wtf] [oracle cards de Scryfall]
  (MTGJSON_DECKLIST=DeckList.json y MTGJSON_DECKS=carpeta con los .json de cada mazo para probar sin red)
"""
import collections, json, os, re, sys, time, unicodedata, urllib.parse, urllib.request

URL = "https://raw.githubusercontent.com/taw/magic-search-engine/master/data/decks.json"
MTGJSON = "https://mtgjson.com/api/v5/"
UA = {"User-Agent": "Grimorio/1.0 (+https://francogylling.github.io/grimorio/)", "Accept": "application/json"}
SKIP = {  # productos solo digitales o que no son cartas que alguien tenga en la mano
    "MTGO Redemption", "MTGO Theme Deck", "Arena Starter Deck", "Arena Promotional Deck",
    "Shandalar Enemy Deck", "Historic Brawl Precon Deck", "Demo Deck", "MTGO Duel Deck", "MTGO Commander Deck",
}
# de papel aunque el nombre diga Arena o Sample: Arena Starter Kit (2020 y 2021, dos mazos de 60 en caja),
# Sample Decks (mazos de 30 que regalaban las tiendas, 10E a Magic Origins) y Duels of the Planeswalkers (DPA, 2010)
KEEP = {"Arena Starter Kit", "Sample Deck", "Duel Of The Planeswalkers Deck"}
SKIP_RE = re.compile(r"\b(arena|mtgo|magic online|online|digital|shandalar|historic brawl|demo)\b", re.I)


def skip_type(t):
    return t not in KEEP and (t in SKIP or bool(SKIP_RE.search(t or "")))


def fix_date(r):
    """2023-11-3 → 2023-11-03 (para que el orden por fecha salga bien)"""
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})$", r or "")
    return "%s-%02d-%02d" % (m.group(1), int(m.group(2)), int(m.group(3))) if m else (r or "")
SEC = {"Commander": "c", "Display Commander": "x", "Main Deck": "m", "Sideboard": "s",
       "Planar Deck": "m", "Scheme Deck": "m"}  # Tokens no se agregan
SEC_JSON = {"commander": "c", "displayCommander": "x", "mainBoard": "m", "sideBoard": "s",
            "planes": "m", "schemes": "m"}  # MTGJSON: tokens tampoco
WUBRG = "WUBRG"
NO_GAME = {"art_series", "token", "double_faced_token", "emblem"}


def download(url, tries=3, timeout=120):
    err = None
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
                return r.read()
        except Exception as e:
            err = e
            time.sleep(3 * (i + 1))
    raise err


def norm(s):
    s = unicodedata.normalize("NFD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def load_ci(path=None):
    """nombre de carta -> identidad de color ("WG", "" = incolora), desde los datos
    masivos de Scryfall (oracle cards). Si falla, devuelve {} y se usa la del archivo anterior."""
    try:
        if path:
            cards = json.load(open(path))
        else:
            lista = json.loads(download("https://api.scryfall.com/bulk-data", timeout=60)).get("data") or []
            ent = next((b for b in lista if b.get("type") == "oracle_cards"), None)
            if not ent:
                raise ValueError("Scryfall no listó oracle_cards en /bulk-data: %s" % [b.get("type") for b in lista])
            # el enlace de descarga: download_uri (o el campo que lo reemplace)
            uri = ent.get("download_uri") or next((v for k, v in ent.items() if isinstance(v, str) and "download" in k), None) \
                or next((v for v in ent.values() if isinstance(v, str) and "data.scryfall.io" in v), None)
            if not uri:
                raise ValueError("oracle_cards sin enlace de descarga: %s" % sorted(ent.keys()))
            raw = download(uri, timeout=300)
            if raw[:2] == b"\x1f\x8b":  # viene comprimido
                import gzip
                raw = gzip.decompress(raw)
            try:
                cards = json.loads(raw)
            except ValueError:  # JSON Lines: una carta por línea
                cards = [json.loads(x) for x in raw.splitlines() if x.strip() and x.strip() not in (b"[", b"]")]
                cards = [c for c in cards if isinstance(c, dict)]
            print("identidad de color desde", uri, "(%d cartas)" % len(cards))
    except Exception as e:  # sin colores esta semana: no es grave
        print("sin identidad de color:", type(e).__name__, e)
        return {}
    exact, faces = {}, {}
    for c in cards:
        if c.get("layout") in NO_GAME:  # las cartas de arte y las fichas no cuentan (Satya de arte saldría incolora)
            continue
        v = "".join(k for k in WUBRG if k in (c.get("color_identity") or []))
        n = c.get("name") or ""
        exact.setdefault(n, v)
        if " // " in n:
            for f in n.split(" // "):
                faces.setdefault(f, v)
    faces.update(exact)  # el nombre completo de una carta manda sobre la cara de otra
    return faces


def deck_ci(cards, ci):
    """identidad del producto: la de sus comandantes; si no tiene, la de todo el mazo"""
    cmd = [c[4] for c in cards if c[5] == "c"]
    names = cmd or [c[4] for c in cards if c[5] == "m"]
    got = [ci.get(n, ci.get(n.split(" // ")[0])) for n in names]
    if cmd and any(g is None for g in got):  # sin todos los comandantes no se sabe
        return None
    got = [g for g in got if g is not None]
    if not got:
        return None
    u = set("".join(got))
    return "".join(k for k in WUBRG if k in u)


def from_mtgwtf(data):
    out = []
    for d in data:
        if skip_type(d.get("type")) or not d.get("cards"):
            continue
        cards, ds = [], (d.get("set_code") or "").lower()
        for sec, lst in d["cards"].items():
            k = SEC.get(sec)
            if not k:
                continue
            for e in lst:
                if e.get("token"):
                    continue
                cn = e.get("number") or ""
                if cn == "*":
                    cn = ""
                f = 2 if e.get("etched") else 1 if e.get("foil") else 0
                st = (e.get("set") or "").lower()
                cards.append([e.get("count", 1), "" if st == ds else st, cn, f, e["name"], k])  # "" = el set del producto
        if cards:
            out.append({"n": d["name"], "t": d.get("type", ""), "s": ds, "sn": d.get("set_name", ""),
                        "r": fix_date(d.get("release_date", "")), "c": cards})
    return out


def content(cards):
    """las cartas del mazo (nombre y si es foil), para reconocer el mismo producto con otro nombre"""
    m = collections.Counter()
    for c in cards:
        if c[5] in ("m", "c"):
            m[(norm(c[4].split(" // ")[0]), 1 if c[3] else 0)] += c[0]
    return m


def same(a, b):
    tot = max(sum(a.values()), sum(b.values()))
    return tot > 0 and sum((a & b).values()) / tot >= 0.8


class Catalog:
    """los productos ya juntados, para no repetir uno que otra fuente llama distinto"""

    def __init__(self, items):
        self.by_set = collections.defaultdict(list)
        for p in items:
            self.add(p)

    def add(self, p):
        self.by_set[p["s"]].append((norm(p["n"]), content(p["c"])))

    def has_name(self, s, n):
        nn = norm(n)
        return any(x == nn for x, _ in self.by_set.get(s, []))

    def has(self, p):
        if self.has_name(p["s"], p["n"]):
            return True
        c = content(p["c"])
        return any(same(c, g) for _, g in self.by_set.get(p["s"], []))


def mtgjson_deck_cards(deck, ds):
    cards = []
    for zone, k in SEC_JSON.items():
        for c in deck.get(zone) or []:
            name = c.get("name") or ""
            if not name:
                continue
            st = (c.get("setCode") or "").lower()
            f = 2 if c.get("isEtched") else 1 if c.get("isFoil") else 0
            cards.append([c.get("count", 1), "" if st == ds else st, c.get("number") or "", f, name, k])
    return cards


def from_mtgjson(cat, set_names):
    """mazos de MTGJSON que mtg.wtf no tiene (solo baja el detalle de los que faltan)"""
    local_list, local_dir = os.environ.get("MTGJSON_DECKLIST"), os.environ.get("MTGJSON_DECKS")
    try:
        raw = open(local_list, "rb").read() if local_list else download(MTGJSON + "DeckList.json")
        lst = json.loads(raw).get("data") or []
    except Exception as e:
        print("MTGJSON: sin lista de mazos:", type(e).__name__, e)
        return []
    if not local_list:  # nombres de los sets que mtg.wtf no trae
        try:
            for s in json.loads(download(MTGJSON + "SetList.json")).get("data") or []:
                set_names.setdefault((s.get("code") or "").lower(), s.get("name") or "")
        except Exception as e:
            print("MTGJSON: sin lista de sets:", type(e).__name__, e)
    out, bajados, fallos = [], 0, 0
    for e in lst:
        t, fn = e.get("type") or "", e.get("fileName") or ""
        ds = (e.get("code") or "").lower()
        if not fn or skip_type(t) or (t not in KEEP and SKIP_RE.search(e.get("name") or "")):
            continue
        if cat.has_name(ds, e.get("name")):
            continue
        try:
            if local_dir:
                p = os.path.join(local_dir, fn + ".json")
                if not os.path.exists(p):
                    continue
                deck = json.load(open(p)).get("data") or {}
            else:
                deck = json.loads(download(MTGJSON + "decks/" + urllib.parse.quote(fn, safe="") + ".json", timeout=60)).get("data") or {}
                bajados += 1
                time.sleep(0.05)
        except Exception as err:
            fallos += 1
            if fallos <= 5:
                print("MTGJSON: no pude bajar", fn, type(err).__name__, err)
            continue
        cards = mtgjson_deck_cards(deck, ds)
        if not cards:
            continue
        p = {"n": e.get("name") or deck.get("name") or fn, "t": t, "s": ds, "sn": set_names.get(ds, ""),
             "r": fix_date(e.get("releaseDate") or deck.get("releaseDate") or ""), "c": cards}
        if cat.has(p):
            continue
        cat.add(p)
        out.append(p)
    print("MTGJSON: %d mazos en la lista, %d revisados, %d nuevos" % (len(lst), bajados, len(out)))
    return out


def from_extra(cat, path="precons_extra.json"):
    if not os.path.exists(path):
        return []
    try:
        items = json.load(open(path)).get("d") or []
    except Exception as e:
        print("precons_extra.json no se pudo leer:", e)
        return []
    out = []
    for p in items:
        if not (p.get("n") and p.get("s") is not None and p.get("c")):
            continue
        p = {k: p[k] for k in ("n", "t", "s", "sn", "r", "c", "ci") if k in p}
        p.setdefault("t", "")
        p.setdefault("sn", "")
        p["r"] = fix_date(p.get("r", ""))
        if cat.has(p):
            print("  extra ya está en las fuentes (se puede borrar de precons_extra.json):", p["s"], p["n"])
            continue
        cat.add(p)
        out.append(p)
    return out


def main(src=None, bulk=None):
    data = json.load(open(src)) if src else json.loads(download(URL))
    out = from_mtgwtf(data)
    print("mtg.wtf:", len(out), "productos")
    set_names = {p["s"]: p["sn"] for p in out if p["sn"]}
    cat = Catalog(out)
    nuevos = from_mtgjson(cat, set_names)
    extra = from_extra(cat)
    for p in nuevos:
        print("  + MTGJSON  %s  %-5s %-24s %s (%d cartas)" % (p["r"], p["s"], p["t"], p["n"], sum(c[0] for c in p["c"] if c[5] in "mc")))
    for p in extra:
        print("  + a mano   %s  %-5s %-24s %s" % (p["r"], p["s"], p["t"], p["n"]))
    out += nuevos + extra
    ci = load_ci(bulk)
    old = {}
    if os.path.exists("precons.json"):
        try:
            old = {(p["n"], p["s"]): p.get("ci") for p in json.load(open("precons.json"))["d"]}
        except Exception:
            old = {}
    for e in out:
        v = deck_ci(e["c"], ci) if ci else None
        if v is None:  # sin datos de Scryfall: la que traía (a mano) o la de la semana pasada
            v = e.get("ci", old.get((e["n"], e["s"])))
        if v is not None:
            e["ci"] = v
    out.sort(key=lambda x: (x["r"], x["n"]), reverse=True)
    src_names = "mtg.wtf" + (" + MTGJSON" if nuevos else "") + (" + a mano" if extra else "")
    json.dump({"src": src_names, "d": out}, open("precons.json", "w"), ensure_ascii=False, separators=(",", ":"))
    print(len(out), "productos")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else None, sys.argv[2] if len(sys.argv) > 2 else None)
