import json
from pathlib import Path

DATA = json.loads(Path(__file__).with_name("data").joinpath("fleet.json").read_text("utf8"))

def options(state, cc, kind):
    from .technology import owned_ids
    have = owned_ids(state, cc)
    return [dict(name=name, photo=key, requires=req, unlocked=not req or req in have)
            for name, key, req in DATA.get(cc, {}).get(kind, [])]
