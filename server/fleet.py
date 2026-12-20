import json
from pathlib import Path

DATA = json.loads(Path(__file__).with_name("data").joinpath("fleet.json").read_text("utf8"))


CATALOG_PHOTOS = json.loads(Path(__file__).with_name("data").joinpath("catalog_photos.json").read_text("utf8"))


def catalog_photo(kind, name, fallback):
    entry = CATALOG_PHOTOS.get(name)
    return entry["photo"] if entry and entry["category"] == kind else fallback

def options(state, cc, kind):
    from .technology import owned_ids
    have = owned_ids(state, cc)
    return [dict(name=name, pace=pace(kind,name), photo=catalog_photo(kind, name, key), family_photo=key, requires=req, unlocked=not req or req in have)
            for name, key, req in DATA.get(cc, {}).get(kind, [])]

# Representative offshore assembly points, not real ship positions.
PORTS = {"RU":(132.0,42.8),"US":(-75.7,36.9),"CN":(122.6,30.8),"DE":(10.3,54.6),
         "FR":(-4.9,48.3),"GB":(-1.1,50.6),"JP":(139.8,35.2),"IN":(72.5,18.8),
         "IT":(9.8,43.9),"KR":(129.2,35.0)}

# Abstract campaign movement per day. Uncalibrated models inherit their class.
def pace(kind, model):
    from .units import SPEED
    return {"Т-72":55, "Т-72Б":57, "Т-72Б3":59, "Т-72Б3М":60,
            "Т-80":66,"Т-80БВ":67,"Т-80У":69,"Т-80БВМ":70,
            "Т-90":62,"Т-90А":63,"Т-90М":65,"Leopard 1":60,"Leopard 2":64,
            "Leopard 2A4":65,"Leopard 2A5":64,"Leopard 2A6":63,"Leopard 2A7":62,
            "БМП-2":77,"БТР-80":84,"БТР-82А":88,"Ми-8":245,"Ми-24":275,
            "Су-25":480,"Су-27":650,"Су-30":660,"Су-35":680,"Су-57":700
            }.get(model,SPEED.get(kind,40.0))
