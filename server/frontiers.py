"""Scenario control and treaty lines, clipped by the original province on the map."""
from functools import lru_cache

# Approximation of the supplied campaign illustration, not a sovereignty claim.
LINE = [[38.1,50.2],[37.8,49.94],[37.63,49.78],[37.69,49.58],
        [37.53,49.45],[37.68,49.26],[37.86,49.16],[37.79,49.04],
        [37.94,48.91],[37.87,48.73],[37.7,48.59],[37.46,48.52],
        [37.34,48.37],[37.08,48.4],[37.01,48.24],[36.79,48.18],
        [36.59,48.07],[36.32,47.99],[36.15,47.82],[35.91,47.78],
        [35.69,47.68],[35.36,47.62],[35.08,47.57],[34.81,47.51],
        [34.43,47.47],[34.06,47.4],[33.74,47.25],[33.61,46.95],
        [33.36,46.76],[33.01,46.69],[32.65,46.6],[32.35,46.55],
        [32.06,46.46],[31.5,46.42],[31.5,45],[41,45],[41,50.2]]


def borders(state, world):
    result = {}
    if state.get("scenario") == "world2026":
        for i in world.zones_by_cc.get("UA", []):
            if world.zones[i]["name"].split()[0] in {"Луганская","Донецкая","Запорожская","Херсонская","Харьковская"}:
                if str(i) not in state.get("owner_changes", {}):
                    result[str(i)] = [{"cc":"RU", "ring":LINE, "scenario":True}]
    for key, part in state.get("partition", {}).items():
        result.setdefault(key, []).append(part)
    return result


@lru_cache(maxsize=256)
def sector(zone, progress, east):
    """Find a meridian enclosing the requested fraction of polygon area."""
    from .world import world
    data = world.zones[zone]
    west, south, right, north = data["bbox"]
    def area(x):
        total = 0
        for ring in data["rings"]:
            value = 0
            a,b = ring[-1]
            for c,d in ring:
                # Integrate the clipped edge relative to the cutting meridian.
                u,v = min(a-x,0),min(c-x,0)
                weight = 1 if (a-x)*(c-x)>=0 else abs((u+v)/(c-a))
                value += (u+v)*(d-b)*weight
                a,b = c,d
            total += abs(value)
        return total
    lo,hi = west,right
    target = area(right)*(100-progress if east else progress)/100
    for _ in range(20):
        mid = (lo+hi)/2
        if area(mid)<target:
            lo = mid
        else:
            hi = mid
    edge = right+0.01 if east else west-0.01
    return [[edge,south-.01],[mid,south-.01],[mid,north+.01],[edge,north+.01]]
