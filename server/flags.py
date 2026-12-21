"""Scenario and procedural party flags using bundled flag-icons (MIT)."""
from base64 import b64encode
from pathlib import Path
from functools import lru_cache

# Plain historical tricolours, top stripe first.
HISTORY = {"empire": ("000000","ffcc00","ffffff"),  # Russian Empire 1858
           "reich1871": ("000000","ffffff","ce1126"),
           "nlPrince": ("ef8122","ffffff","234990")}
STYLES = {"crown": ("192746","e7bc64","M101 50L114 65L128 44L142 65L155 50L148 81H108Z"),
          "union": ("205841","f8eed2","M128 35L135 56H157L139 69L146 90L128 77L110 90L117 69L99 56H121Z"),
          "civic": ("852e40","fff4ce","M128 35L157 60L128 85L99 60Z")}
PARTY_STYLES = {
    "communist": ("b3212b", "f5d96b", "star"),
    "socialist": ("b94345", "f7e8d0", "star"),
    "social-democratic": ("bd3947", "ffffff", "circle"),
    "liberal": ("d6b83f", "183f68", "bars"),
    "conservative": ("284b78", "f2f1e8", "bars"),
    "nationalist": ("9a3e32", "f4ddaa", "diamond"),
    "monarchist": ("3c426f", "e5c668", "crown"),
    "green": ("43834c", "f3e8b3", "leaf"),
    "islamist": ("26714c", "f3f0d7", "crescent"),
    "fascist": ("493d34", "ddc7a2", "circle"),
    "centrist": ("48869a", "f4f0dc", "circle"),
    "other": ("69757d", "f3f0dc", "circle"),
}
PARTY_SYMBOLS = {
    "star": '<path d="M128 43l6 18 19 0-15 11 6 18-16-11-16 11 6-18-15-11h19z"/>',
    "circle": '<circle cx="128" cy="68" r="15"/>',
    "bars": '<path d="M110 51h8v34h-8zm14 0h8v34h-8zm14 0h8v34h-8z"/>',
    "diamond": '<path d="M128 47l20 21-20 21-20-21z"/>',
    "crown": '<path d="M108 54l12 10 8-17 8 17 12-10-4 27h-32z"/>',
    "leaf": '<path d="M146 49c-25 0-37 11-37 29 0 9 6 14 14 14 18 0 23-19 23-43zm-34 40 28-30"/>',
    "crescent": '<path d="M137 47a22 22 0 1 0 17 37 19 19 0 1 1-17-37z"/>',
}

@lru_cache(maxsize=128)
def render(cc, variant):
    if variant == "civic" and cc.startswith("R") and cc[1:].isascii() and cc[1:].isdigit():
        hue = int(cc[1:6])*137 % 360
        return (f'<svg xmlns="http://www.w3.org/2000/svg" width="180" height="120">'
                f'<rect width="180" height="120" fill="hsl({hue},48%,35%)"/>'
                '<path d="M0 0L90 60L0 120Z" fill="#ece6d5"/><circle cx="42" cy="60" r="15" fill="#b98a35"/></svg>')
    if len(cc)!=2 or not cc.isascii() or not cc.isalpha():
        return None
    if variant == "ru-cprf" and cc.upper() == "RU":
        body = ('<rect width="180" height="120" fill="#b3212b"/>'
                '<g fill="#f5d96b" stroke="#f5d96b" stroke-linecap="round">'
                '<path d="M50 32h34v9H50zm12 9h10v37H62z"/>'
                '<path d="M69 51c2 19-9 34-24 28 9-2 13-9 10-17-2-8-9-14-19-17 22-4 40 10 40 33" fill="none" stroke-width="7"/>'
                '<path d="M128 14l4 12h13l-10 8 4 12-11-7-11 7 4-12-10-8h13z" stroke="none"/>'
                '</g>')
    elif variant == "ru-ldpr" and cc.upper() == "RU":
        body = ''.join(f'<rect y="{i*40}" width="180" height="40" fill="#{color}"/>' for i,color in enumerate(HISTORY["empire"]))
    elif variant.startswith("party-") and variant[6:] in PARTY_STYLES:
        file = Path(__file__).resolve().parents[1]/"src"/"flags"/(cc.lower()+".svg")
        if not file.is_file():
            return None
        field, accent, symbol = PARTY_STYLES[variant[6:]]
        image = b64encode(file.read_bytes()).decode()
        body = (
            f'<image width="180" height="120" href="data:image/svg+xml;base64,{image}"/>'
            f'<path fill="#{field}" fill-opacity=".72" d="M0 0h65v120H0z"/>'
            f'<g fill="#{accent}" stroke="#{accent}" stroke-width="2">{PARTY_SYMBOLS[symbol]}</g>'
        )
    elif variant in HISTORY:
        body = ''.join(f'<rect y="{i*40}" width="180" height="40" fill="#{color}"/>' for i,color in enumerate(HISTORY[variant]))
    elif variant in STYLES:
        file = Path(__file__).resolve().parents[1]/"src"/"flags"/(cc.lower()+".svg")
        if not file.is_file(): return None
        field, accent, path = STYLES[variant]
        image = b64encode(file.read_bytes()).decode()
        body = f'<rect width="180" height="120" fill="#{field}"/><path fill="#{accent}" d="{path}"/><rect y="104" width="180" height="5" fill="#{accent}"/><image width="80" height="60" href="data:image/svg+xml;base64,{image}"/>'
    else:
        return None
    return '<svg xmlns="http://www.w3.org/2000/svg" width="180" height="120">'+body+'</svg>'
