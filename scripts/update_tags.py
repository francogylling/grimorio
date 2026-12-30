#!/usr/bin/env python3
"""Etiquetas de función de cada carta: rampa, robo, tutor, remoción, contrahechizo, barrido y protección.

Los barridos dicen qué barren: «Barrido» (criaturas o todo tipo de permanentes), «Barrido de tierras», «Barrido de
artefactos»… y «Negación masiva de tierras» marca lo que los brackets de Commander solo permiten en el 5.

Salen de las etiquetas que la comunidad de Scryfall revisa carta por carta (Tagger, búsqueda «otag:»),
en vez de adivinarlas por palabras sueltas del texto (así Assault Formation ya no sale como barrido).
Esas etiquetas son amplias (para Scryfall «ramp» también es meter permanentes gratis o robarlos), así que
cada grupo se afina con el texto de la carta para quedarse con lo que un jugador de Commander llama así.
Genera tags.json en la raíz del repo:

    {"d": "AAAA-MM-DD", "t": ["Rampa", "Robo", ...], "c": {"Sol Ring": 1, ...}}

"c" guarda para cada carta una máscara de bits según el orden de "t". Una carta que no aparece no
tiene ninguna de esas funciones. Lo corre cada lunes .github/workflows/reglas.yml.

Desde la fase 40 hay además "t2" / "c2" (mismo formato, aparte para que las versiones viejas de la app no se
confundan): qué clase de rampa es (roca, criatura de maná, tierras, ritual, abarata hechizos), robo repetido,
recursión (recupera OTRAS cartas del cementerio), reanimar, contra cementerios, qué puede quitar cada remoción o
barrido (criaturas, artefactos, encantamientos, planeswalkers, tierras) y barridos que solo tocan a los rivales.
Las que abaratan hechizos (otag:cost-reducer) cuentan también como Rampa.
"""
import datetime
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

UA = {"User-Agent": "Grimorio/1.0", "Accept": "application/json"}
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tags.json")
TAGS = ["Rampa", "Robo", "Tutor", "Remoción", "Contrahechizo", "Barrido", "Protección",
        "Barrido de tierras", "Barrido de artefactos", "Barrido de encantamientos", "Barrido de artefactos y encantamientos",
        "Barrido de planeswalkers", "Barrido de artefactos, encantamientos y tierras", "Negación masiva de tierras"]
OTAGS = ["ramp", "draw", "card-advantage", "tutor", "tutor-land", "removal", "spot-removal", "sweeper", "counterspell",
         "protection", "mass-land-denial",
         # fase 40: detalle de cada función (van en "t2")
         "cost-reducer", "mana-rock", "mana-dork", "land-ramp", "extra-land", "ritual", "repeatable-draw",
         "recursion", "reanimate", "graveyard-hate", "creature-removal", "artifact-removal", "enchantment-removal",
         "planeswalker-removal", "land-removal", "sweeper-one-sided"]
# Las que empiezan con «@» son datos para el Análisis, no etiquetas que se muestren: qué puede quitar cada remoción o
# barrido (@nocre = remoción puntual que NO quita criaturas, que son pocas; @art, @enc, @pw, @land) y @1side = barrido
# que solo toca a los rivales.
TAGS2 = ["Roca de maná", "Criatura de maná", "Rampa de tierras", "Ritual", "Abarata hechizos", "Robo repetido",
         "Recursión", "Reanimar", "Contra cementerios", "@nocre", "@art", "@enc", "@pw", "@land", "@1side"]


def rx(*parts):
    return re.compile("|".join(parts), re.I)


# Rampa que solo le sirve al rival: Path to Exile le da una tierra a él, Utopia Vow le da maná a su criatura.
OPP_RAMP = rx(
    r"(its|that (creature|permanent)'s) controller (may )?(search|create|put)|that player may search",
    r"enchanted (creature|permanent) (has|is)[^.]{0,80}add (\{|one mana|mana)",
)
# Rampa de verdad: maná, tesoros, tierras extra, desenderezar tierras, abaratar hechizos.
# Lo que queda afuera es meter permanentes gratis, revivirlos, copiarlos o robarlos (Eureka, Sun Titan…).
RAMP_TEXT = rx(
    r"add (\{|one|two|three|four|five|six|seven|eight|ten|x\b|an amount|that much|mana|\w+ mana|an additional|\w+ \{)",
    r"adds? (\{|one|two|three|x\b|an amount|that much|mana|\w+ mana|an additional)",
    r"mana of any|mana in any combination|any combination of colors",
    r"treasure|gold token|powerstone|lander token|\bscions?\b|\bspawn\b|firebending|earthbend",
    r"search (your|their) library for [^.]{0,80}\b(lands?|forests?|plains|islands?|swamps?|mountains?|deserts?|caves?|gates?|spheres?|locus|urza's)\b",
    r"\b(lands?|forests?|plains|islands?|swamps?|mountains?|deserts?|caves?|gates?)\b [^.]{0,40}\bcards?\b[^.]{0,80}onto the battlefield",
    r"put [^.]{0,60}\blands?\b[^.]{0,60}onto the battlefield",
    r"return [^.]{0,60}\bland cards?\b[^.]{0,60}to the battlefield",
    r"until you (reveal|exile) a land card",
    r"\bland (creature )?tokens?\b|copy of (any|target) land|\bforest lands?\b",
    r"additional lands?|play (any number of|two|an additional) lands?",
    r"untaps? [^.]{0,60}\b(lands?|forests?|permanents?|artifacts?|plains|islands?|swamps?|mountains?|gates?)\b",
    r"costs? (\{\d+\}|\{[wubrgcx]\}|\d+|x) less|reduce[sd]? (the|its) cost|cost (\{\d\}|\d) less",
    r"mana abilit|tapped for mana|for mana\b|double[sd]? the (amount|mana)|produces? (an additional|twice|three)",
    r"lose unspent|unspent mana|\bconvoke\b|\bimprovise\b",
    r"(is|are|become|becomes) (a |an )?(forest|land|lands)\b|lands? in addition to (their|its) other types",
    r"gain control of [^.]{0,40}\blands?\b|control enchanted land",
)
# Robo de verdad: el ciclo (Akroma's Vengeance, tierras con ciclo) y las fichas de Sangre (descarta y roba) solo
# cambian una carta por otra, no dan cartas de más; si es lo único que roba, no cuenta como robo.
REMINDER = re.compile(r"\([^)]*\)")
CYCLING_LINE = re.compile(r"^.*\b\w*cycling\b.*$", re.I | re.M)
REAL_DRAW = rx(r"\bdraws?\b", r"investigate|\bclues?\b", r"into (your|their) hand", r"you may (play|cast)", r"connive", r"conjure",
               r"exile the top", r"look at the top", r"\bmonarch\b", r"\bseek\b", r"\bdiscover\b", r"\bcascade\b", r"\bimpulse\b",
               r"map tokens?", r"\bcase\b", r"return [^.]{0,60}to (your|its owner's) hand", r"from (your|their|a) graveyard to (your|their) hand")


# Ventaja de cartas que no dice «draw» pero saca cartas de tu biblioteca: Fact or Fiction, Sea Gate Oracle, Impulse,
# jugar la de arriba (impulse draw). La que solo recupera del cementerio (Eternal Witness) no cuenta como robo.
LIB_TOP = rx(r"top (\w+ ){0,3}cards? of your library", r"top of your library")
TO_HAND = rx(r"(into|to) your hand", r"you may (play|cast)", r"\bdraws?\b")


def library_advantage(t):
    t = REMINDER.sub(" ", t)
    return bool(LIB_TOP.search(t) and TO_HAND.search(t))


SELF_SEARCH = rx(r"search your library")


def swaps_only(t):
    return re.search(r"cycling|blood token", t, re.I) and not REAL_DRAW.search(CYCLING_LINE.sub(" ", REMINDER.sub(" ", t)))


# Tutor de verdad: busca en TU biblioteca. Fuera: los «Partner with» (solo traen a su pareja) y los que
# buscan en la biblioteca del rival para robarle (Bribery, Acquire).
PARTNER_REMINDER = re.compile(r"Partner with [^\n(]*(\([^)]*\))?", re.I)
TUTOR_SELF = rx(
    r"search(es)? (your|their|its owner's|target player's) library", r"look at the top",
    r"reveal (the top|cards from the top)", r"outside the game", r"transmute", r"\bconjure", r"\bseek",
    r"\bdiscover", r"\bdredge", r"on top of (your|their) library", r"draft a card|spellbook",
)
# Abaratan TUS hechizos (Starnheim Aspirant, Herald's Horn, Etherium Sculptor…): eso es rampa. No cuentan las que solo
# se abaratan a sí mismas (Blasphemous Act, affinity) ni las que abaratan a todos por igual (Helm of Awakening).
COST_REDUCER = rx(r"\byou cast\b[^.]{0,80}\bcosts? [^.]{0,30}\bless\b", r"\bspells? you cast cost\b")


# Recursión = recupera OTRAS cartas de un cementerio (a la mano, al campo o lanzarlas desde ahí). Scryfall también
# marca así a las que solo se recuperan a sí mismas (Bloodghast, Arclight Phoenix, unearth, escape, auras que vuelven
# a la mano): esas son resistentes, no recursión, y quedan afuera.
SELF_KW = re.compile(r"^\s*(flashback|escape|unearth|embalm|eternalize|disturb|retrace|jump-start|aftermath|encore|"
                     r"scavenge|dredge|recover|haunt|persist|undying|reinforce|channel|blitz|mayhem|harmonize)\b.*$", re.I | re.M)
RECUR_OTHER = rx(
    r"\b(return|put|cast|play)s?\b[^.]{0,90}\b(cards?|permanents?|creatures?|artifacts?|enchantments?|instants?|sorcer(y|ies)|lands?|spells?)\b"
    r"[^.]{0,60}\bfrom (your|a|an|any|target player's|their|each player's|all|its owner's|that player's|an opponent's) graveyards?",
    r"\b(target|another|other|each|all|up to \w+|any number of|that|those)\b[^.]{0,50}\bcards?\b[^.]{0,40}\b(in|from) (your|a|their|its owner's|any|all) graveyards?",
    r"graveyards?\b[^.]{0,60}\b(onto|to) the battlefield",
    r"\bcards? in your graveyard (gains?|has|have)\b",
    r"\bfrom (your|their|a) graveyard (to|onto|into) (your|their|its owner's|the)",
    r"exiles? all creature cards from (their|all) graveyards?",
)
RECUR_SELF = rx(r"\b(return|put|cast|play)s?\s+(CARDNAME|this card|this creature|this permanent|it)\b[^.]{0,40}\bfrom (your|a) graveyard",
                r"\bCARDNAME\b[^.]{0,30}from your graveyard")


def self_named(name, t):
    t = REMINDER.sub(" ", t)
    for nm in [name] + name.split(" // "):
        if nm:
            t = t.replace(nm, "CARDNAME")
        short = nm.split(",")[0]
        if len(short) > 3:
            t = t.replace(short, "CARDNAME")
    return t


def recurs_others(name, t):
    x = RECUR_SELF.sub(" ", SELF_KW.sub(" ", self_named(name, t)))
    return bool(RECUR_OTHER.search(x))


# Remoción que solo obliga a bloquear (provoke, Lure): no saca nada de la mesa.
FORCED_BLOCK = rx(r"\bprovoke\b", r"blocks? (it|this creature|target creature)[^.]{0,30}if able", r"all creatures able to block")
REAL_REMOVAL = rx(
    r"destroy|exile|damage|sacrifice|fights?\b|[-−]\d+/[-−]\d+|[-−]x/[-−]x|\+\d+/[-−]\d+",
    r"owner'?s'? hand|owners' hands|librar|gain control|can't (attack|block|untap)|doesn't untap|loses all abilities",
)
# Barrido = destruye, exilia, devuelve o hace sacrificar todos los permanentes de un tipo (definición de MTG Wiki).
# «Barrido» a secas = mata criaturas (o todo tipo de permanentes), que es lo que en Commander se cuenta como barrido
# (EDHREC). Si solo barre tierras, artefactos, encantamientos o planeswalkers, la etiqueta lo dice («Barrido de tierras»).
# No es barrido el daño a cada rival «y a cada planeswalker que controla» (Omnath, Kumano Faces Kakkazan): desde
# Dominaria (2018) el daño ya no se redirige a los planeswalkers, por eso el daño directo se escribe así.
BURN_TPL = rx(r"each (opponent|player) and each planeswalker (they control|you don't control|your opponents control|that player controls)",
              r"each (opponent|player) and each planeswalker\b", r"any number of target players?,? (and/or|or) planeswalkers?",
              r"target (player|opponent) or planeswalker", r"any target")
SELF_REF = rx(r"\b(this|that|enchanted|equipped|attached) (creature|enchantment|artifact|land|planeswalker|permanent|aura|equipment|vehicle|token)s?\b")
NOUNS = [("C", rx(r"\b(creatures?|tokens?|permanents?|nonland permanents?|nontoken permanents?)\b")),
         ("L", rx(r"\b(lands?|forests?|islands?|swamps?|mountains?|plains|deserts?|gates?)\b")),
         ("A", rx(r"\b(artifacts?|equipment|vehicles?)\b")),
         ("E", rx(r"\b(enchantments?|auras?)\b")),
         ("P", rx(r"\b(planeswalkers?)\b"))]
MASS = rx(r"\b(all|each|every|the rest|any number of target|those)\b")
REST = rx(r"(sacrifices?|destroy|exile|return) the rest")
GENERAL = rx(r"sacrifices? (\w+ ){0,3}creatures\b", r"creatures? ([\w'-]+ ){0,7}gets? [-−](\d|x)", r"creature tokens get", r"-x/-x",
             r"divided as you choose among any number")
OVERLOAD_T = rx(r"target ([\w'-]+ ){0,3}?(creature|nonland permanent|permanent|artifact|enchantment|land|planeswalker)")
KIND = {"creature": "C", "nonland permanent": "C", "permanent": "C", "artifact": "A", "enchantment": "E", "land": "L", "planeswalker": "P"}
KIND_ES = {"A": "artefactos", "E": "encantamientos", "P": "planeswalkers", "L": "tierras"}
ALL_LANDS = rx(r"(destroy|exile|return|sacrifices?) [^.]{0,40}\ball (other )?([\w'-]+ ){0,3}lands?\b")


CARDS_PHRASE = re.compile(r"\b([\w-]+ ){0,2}cards?\b", re.I)
# «Exile all creatures you control» (Synthetic Destiny, Mass Polymorph) no es un barrido: solo toca lo tuyo. Ojo: «each
# creature except for tokens you control» (Ajani Unrelenting) o «where X is the number of Gates you control» sí barren.
ONLY_MINE = re.compile(r"^(all|each|every)\s+(?:(?!except\b|for\b|but\b|and\b|or\b|with\b|without\b|that\b|where\b|the\b|"
                       r"number\b|of\b|to\b|in\b)[\w'-]+\s+){0,2}(creatures?|permanents?|artifacts?|enchantments?|lands?|tokens?|"
                       r"planeswalkers?|forests?|islands?|swamps?|mountains?|plains)\s+you control\b", re.I)


def wipe_scope(text, mine=None):
    """Qué tipos de permanentes barre: C (criaturas o de todo), L, A, E, P. Si recibe una lista en mine, anota ahí
    las frases «todas … que controlas» que se saltó (solo tocan lo tuyo)."""
    t = SELF_REF.sub(" ", BURN_TPL.sub(" ", text))
    found = set()
    for m in MASS.finditer(t):
        clause = re.split(r"[.;\n]", t[m.start():m.start() + 140])[0]
        if ONLY_MINE.search(clause):
            if mine is not None:
                mine.append(clause)
            continue
        # «todas las cartas de criatura reveladas / de tu cementerio» son cartas, no permanentes en la mesa
        clause = CARDS_PHRASE.sub(" ", clause)
        found |= {k for k, r in NOUNS if r.search(clause)}
    for m in REST.finditer(t):  # «elige una criatura y destruye el resto»: barre lo que se eligió
        found |= {k for k, r in NOUNS if r.search(t[max(0, m.start() - 170):m.start()])}
    if re.search(r"\boverload\b", t, re.I):  # con sobrecarga, "target" pasa a "each"
        found |= {KIND[m.group(2).lower()] for m in OVERLOAD_T.finditer(t)}
    if GENERAL.search(t):
        found.add("C")
    return found


WIPE_VERB = rx(r"\b(destroy|exile|return|sacrifices?|damage|phase out|shuffles?)\b", r"gets? [-−]", r"[-−]\w/[-−]\w")
LOYALTY_LINE = re.compile(r"^([+−-])(\d+|X):\s*(.*)$", re.M)


def ultimate_only(name, text):
    """Planeswalker cuyo único barrido es una habilidad que no puede usar al entrar (Liliana of the Veil −6 con 3 de
    lealtad): eso no es un barrido que el deck use seguido, así que no se cuenta. Ugin −X o Elspeth −3 sí cuentan."""
    lo = LOYALTY.get(name)
    if lo is None:
        return False
    lines = [(s, c) for s, c, body in LOYALTY_LINE.findall(text) if WIPE_VERB.search(body) and wipe_scope(body)]
    return bool(lines) and all(s in "−-" and c != "X" and int(c) > lo for s, c in lines)


def wipe_tag(text):
    mine = []
    found = wipe_scope(text, mine)
    if not found and mine:  # solo barre tus propias cosas
        return None
    if "C" in found:
        return "Barrido"
    kinds = [KIND_ES[k] for k in ("A", "E", "P", "L") if k in found]
    if kinds:
        return "Barrido de " + (" y ".join(kinds) if len(kinds) <= 2 else ", ".join(kinds[:-1]) + " y " + kinds[-1])
    return None if BURN_TPL.search(text) else "Barrido"


def get(url):
    for i in range(6):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return {"data": [], "has_more": False}
            if e.code == 429 or e.code >= 500:
                time.sleep(2 + 3 * i)
                continue
            raise
        except (urllib.error.URLError, TimeoutError):
            time.sleep(2 + 3 * i)
    raise SystemExit("Scryfall no respondió: " + url)


def text_of(card):
    if card.get("oracle_text") is not None:
        return card["oracle_text"]
    return "\n".join(f.get("oracle_text", "") for f in card.get("card_faces", []))


TYPES, LOYALTY = {}, {}
NOT_MLD = {"Number Crunch"}  # devuelve un permanente; no toca tierras


def pull(tag):
    """Todas las cartas de papel con esa etiqueta: {nombre: texto}. Guarda el tipo en TYPES."""
    q = urllib.parse.urlencode({"q": f"otag:{tag} game:paper", "unique": "cards", "order": "name"})
    url, out = "https://api.scryfall.com/cards/search?" + q, {}
    while url:
        j = get(url)
        for c in j.get("data", []):
            out[c["name"]] = text_of(c)
            TYPES[c["name"]] = c.get("type_line") or " // ".join(f.get("type_line", "") for f in c.get("card_faces", []))
            lo = c.get("loyalty") or next((f.get("loyalty") for f in c.get("card_faces", []) if f.get("loyalty")), None)
            if lo and str(lo).isdigit():
                LOYALTY[c["name"]] = int(lo)
        url = j.get("next_page") if j.get("has_more") else None
        time.sleep(0.1)  # Scryfall pide 50 a 100 ms entre pedidos
    print(f"otag:{tag}: {len(out)} cartas", flush=True)
    return out


def main():
    data = {t: pull(t) for t in OTAGS}
    s = {t: set(v) for t, v in data.items()}
    text = {}
    for v in data.values():
        text.update(v)
    opp = {n for n in s["ramp"] & (s["spot-removal"] | s["sweeper"]) if OPP_RAMP.search(text[n])}
    removal = s["spot-removal"] | (s["removal"] - s["sweeper"] - s["counterspell"])
    ramp = {n for n in s["ramp"] - opp if RAMP_TEXT.search(text[n])}
    # fase 40: las que abaratan tus hechizos también aceleran tu maná (Starnheim Aspirant en un mazo de ángeles)
    cost_red = {n for n in s["cost-reducer"] - opp if COST_REDUCER.search(REMINDER.sub(" ", text[n]))}
    ramp |= cost_red
    # buscar una tierra y ponerla en juego es rampa, no tutor (Cultivate); las tierras que buscan tierras tampoco
    # (Evolving Wilds). Expedition Map o Sylvan Scrying sí son tutores (de tierras).
    land_ramp = s["tutor-land"] & (ramp | {n for n in s["tutor-land"] if "Land" in TYPES.get(n, "").split(" // ")[0]})
    groups = {
        "Rampa": ramp,
        "Robo": {n for n in s["draw"] if not swaps_only(text[n])}
                | {n for n in s["card-advantage"] - s["tutor"] if library_advantage(text[n])},
        # de tierras: solo si TÚ buscas, y no con ciclo de tierras (Zog, Mental Journey solo cambian una carta por otra)
        "Tutor": {n for n in s["tutor"] - land_ramp if TUTOR_SELF.search(PARTNER_REMINDER.sub("", text[n]))
                  and (n not in s["tutor-land"] or SELF_SEARCH.search(CYCLING_LINE.sub(" ", REMINDER.sub(" ", text[n]))))},
        "Remoción": {n for n in removal
                     if not (FORCED_BLOCK.search(text[n]) and not REAL_REMOVAL.search(FORCED_BLOCK.sub("", text[n])))},
        "Contrahechizo": s["counterspell"],
        "Protección": s["protection"],
        # Blood Moon, Winter Orb, Armageddon…: la etiqueta de la comunidad para «Mass Land Denial» de los brackets.
        # Wizards la define como cartas que «regularly» destruyen, exilian o devuelven tierras, las dejan giradas o
        # cambian el maná de 4 o más tierras por jugador: la habilidad final de un planeswalker no es eso.
        "Negación masiva de tierras": {n for n in s["mass-land-denial"] if "Planeswalker" not in TYPES.get(n, "") and n not in NOT_MLD},
    }
    for t in TAGS:
        groups.setdefault(t, set())
    for n in s["sweeper"] | {n for n in groups["Negación masiva de tierras"] if ALL_LANDS.search(text[n])}:
        if ultimate_only(n, text[n]):
            continue
        w = wipe_tag(text[n])
        if w and w not in groups:  # otra combinación (p. ej. «Barrido de encantamientos y tierras»)
            TAGS.append(w)
            groups[w] = set()
        if w:
            groups[w].add(n)
    # fase 40: el detalle de cada función ("t2"). Cada una se cruza con su función, para que diga lo mismo que el reparto.
    wipes = set().union(*(groups[t] for t in TAGS if t == "Barrido" or t.startswith("Barrido de")))
    kill = groups["Remoción"] | wipes
    recur = {n for n in s["recursion"] if recurs_others(n, text[n])}
    groups2 = {
        "Roca de maná": s["mana-rock"] & ramp,
        "Criatura de maná": s["mana-dork"] & ramp,
        "Rampa de tierras": (s["land-ramp"] | s["extra-land"]) & ramp,
        "Ritual": s["ritual"] & ramp,
        "Abarata hechizos": cost_red,
        "Robo repetido": s["repeatable-draw"] & groups["Robo"],
        "Recursión": recur,
        "Reanimar": s["reanimate"] & recur,
        "Contra cementerios": s["graveyard-hate"],
        "@nocre": groups["Remoción"] - s["creature-removal"],
        "@art": s["artifact-removal"] & kill,
        "@enc": s["enchantment-removal"] & kill,
        "@pw": s["planeswalker-removal"] & kill,
        "@land": s["land-removal"] & kill,
        "@1side": s["sweeper-one-sided"] & wipes,
    }
    # Si Scryfall devolvió mucho menos que la última vez, mejor no tocar el archivo.
    try:
        old = json.load(open(OUT, encoding="utf-8"))
        before = {t: sum(1 for m in old["c"].values() if m & (1 << i)) for i, t in enumerate(old["t"])}
        before.update({t: sum(1 for m in old.get("c2", {}).values() if m & (1 << i)) for i, t in enumerate(old.get("t2", []))})
        for t, names in [*groups.items(), *groups2.items()]:
            if before.get(t, 0) >= 50 and len(names) < before[t] * 0.8:
                raise SystemExit(f"{t}: {len(names)} cartas, antes {before[t]}. No actualizo tags.json.")
    except (FileNotFoundError, KeyError, ValueError):
        pass
    masks, masks2 = {}, {}
    for i, t in enumerate(TAGS):
        for n in groups[t]:
            masks[n] = masks.get(n, 0) | (1 << i)
    for i, t in enumerate(TAGS2):
        for n in groups2[t]:
            masks2[n] = masks2.get(n, 0) | (1 << i)
    out = {"d": datetime.date.today().isoformat(), "t": TAGS, "c": dict(sorted(masks.items())),
           "t2": TAGS2, "c2": dict(sorted(masks2.items()))}
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    print(f"tags.json: {len(masks)} cartas · " + ", ".join(f"{t} {len(groups[t])}" for t in TAGS if groups[t])
          + f" · rampa solo del rival quitada: {', '.join(sorted(opp)) or 'ninguna'}")
    print("detalle (t2): " + ", ".join(f"{t} {len(groups2[t])}" for t in TAGS2) + f" · {len(masks2)} cartas")


if __name__ == "__main__":
    sys.exit(main())
