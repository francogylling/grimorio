"""Baja la lista de productos preconstruidos (mazos de Commander, Secret Lair,
starter kits, challenger decks...) y la guarda compacta en precons.json para
la opción "Producto completo" de Grimorio. Fuente: datos públicos de mtg.wtf
(github.com/taw/magic-search-engine, data/decks.json)."""
import json, os, sys, urllib.request

URL = "https://raw.githubusercontent.com/taw/magic-search-engine/master/data/decks.json"
SKIP = {  # productos solo digitales o que no son cartas que alguien tenga en la mano
    "MTGO Redemption", "MTGO Theme Deck", "Arena Starter Deck", "Arena Starter Kit",
    "Arena Promotional Deck", "Shandalar Enemy Deck", "Duel Of The Planeswalkers Deck",
    "Historic Brawl Precon Deck", "Demo Deck", "Sample Deck", "MTGO Duel Deck", "MTGO Commander Deck",
}
SEC = {"Commander": "c", "Display Commander": "x", "Main Deck": "m", "Sideboard": "s",
       "Planar Deck": "m", "Scheme Deck": "m"}  # Tokens no se agregan


WUBRG = "WUBRG"
NO_GAME = {"art_series", "token", "double_faced_token", "emblem"}


def load_ci(path=None):
    """nombre de carta -> identidad de color ("WG", "" = incolora), desde los datos
    masivos de Scryfall (oracle cards). Si falla, devuelve {} y se usa la del archivo anterior."""
    try:
        if path:
            cards = json.load(open(path))
        else:
            req = lambda u: urllib.request.Request(u, headers={"User-Agent": "Grimorio/1.0", "Accept": "application/json"})
            with urllib.request.urlopen(req("https://api.scryfall.com/bulk-data"), timeout=60) as r:
                lista = json.load(r).get("data") or []
            ent = next((b for b in lista if b.get("type") == "oracle_cards"), None)
            if not ent:
                raise ValueError("Scryfall no listó oracle_cards en /bulk-data: %s" % [b.get("type") for b in lista])
            # el enlace de descarga: download_uri (o el campo que lo reemplace)
            uri = ent.get("download_uri") or next((v for k, v in ent.items() if isinstance(v, str) and "download" in k), None) \
                or next((v for v in ent.values() if isinstance(v, str) and "data.scryfall.io" in v), None)
            if not uri:
                raise ValueError("oracle_cards sin enlace de descarga: %s" % sorted(ent.keys()))
            with urllib.request.urlopen(req(uri), timeout=300) as r:
                raw = r.read()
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


def main(src=None, bulk=None):
    if src:
        data = json.load(open(src))
    else:
        with urllib.request.urlopen(URL, timeout=120) as r:
            data = json.load(r)
    ci = load_ci(bulk)
    old = {}
    if os.path.exists("precons.json"):
        try:
            old = {(p["n"], p["s"]): p.get("ci") for p in json.load(open("precons.json"))["d"]}
        except Exception:
            old = {}
    out = []
    for d in data:
        if d.get("type") in SKIP or not d.get("cards"):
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
        if not cards:
            continue
        e = {"n": d["name"], "t": d.get("type", ""), "s": ds, "sn": d.get("set_name", ""),
             "r": d.get("release_date", ""), "c": cards}
        v = deck_ci(cards, ci) if ci else old.get((e["n"], ds))
        if v is not None:
            e["ci"] = v
        out.append(e)
    out.sort(key=lambda x: (x["r"], x["n"]), reverse=True)
    json.dump({"src": "mtg.wtf", "d": out}, open("precons.json", "w"), ensure_ascii=False, separators=(",", ":"))
    print(len(out), "productos")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else None, sys.argv[2] if len(sys.argv) > 2 else None)
