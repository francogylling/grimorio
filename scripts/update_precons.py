"""Baja la lista de productos preconstruidos (mazos de Commander, Secret Lair,
starter kits, challenger decks...) y la guarda compacta en precons.json para
la opción "Producto completo" de Grimorio. Fuente: datos públicos de mtg.wtf
(github.com/taw/magic-search-engine, data/decks.json)."""
import json, sys, urllib.request

URL = "https://raw.githubusercontent.com/taw/magic-search-engine/master/data/decks.json"
SKIP = {  # productos solo digitales o que no son cartas que alguien tenga en la mano
    "MTGO Redemption", "MTGO Theme Deck", "Arena Starter Deck", "Arena Starter Kit",
    "Arena Promotional Deck", "Shandalar Enemy Deck", "Duel Of The Planeswalkers Deck",
    "Historic Brawl Precon Deck", "Demo Deck", "Sample Deck", "MTGO Duel Deck", "MTGO Commander Deck",
}
SEC = {"Commander": "c", "Display Commander": "x", "Main Deck": "m", "Sideboard": "s",
       "Planar Deck": "m", "Scheme Deck": "m"}  # Tokens no se agregan


def main(src=None):
    if src:
        data = json.load(open(src))
    else:
        with urllib.request.urlopen(URL, timeout=120) as r:
            data = json.load(r)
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
        out.append({"n": d["name"], "t": d.get("type", ""), "s": ds, "sn": d.get("set_name", ""),
                    "r": d.get("release_date", ""), "c": cards})
    out.sort(key=lambda x: (x["r"], x["n"]), reverse=True)
    json.dump({"src": "mtg.wtf", "d": out}, open("precons.json", "w"), ensure_ascii=False, separators=(",", ":"))
    print(len(out), "productos")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else None)
