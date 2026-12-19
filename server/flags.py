"""Original scenario variants using the project's bundled flag-icons (MIT)."""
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

@lru_cache(maxsize=128)
def render(cc, variant):
    if len(cc)!=2 or not cc.isascii() or not cc.isalpha():
        return None
    if variant in HISTORY:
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
