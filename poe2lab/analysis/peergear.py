"""Ladder frequencies and independent PoB equipment previews."""
import re
from collections import Counter, defaultdict
from itertools import combinations

from ..economy import ladder
from ..engine import PobError
from .gradients import metric_changes
from .uniques import SLOTS, WEAPON_SLOTS, offhand_types


def sample(found, league, order, weapon_bases):
    """Only loaded profiles count in the denominator, once per character."""
    def rank(c):
        value = str(c.get(order) or 0).replace(",", "").strip().lower()
        match = re.fullmatch(r"([0-9.]+)([kmb]?)", value)
        return float(match[1]) * {"":1, "k":1e3, "m":1e6, "b":1e9}[match[2]] if match else 0

    profiles, counts, pairs, bases, mods = [], Counter(), Counter(), Counter(), Counter()
    seen = set()
    for c in sorted(found["characters"], key=rank, reverse=True)[:10]:
        key = (c["account"], c["name"])
        if key in seen:
            continue
        seen.add(key)
        try:
            data = ladder.character(*key, league)
        except (OSError, ValueError, StopIteration):
            continue
        gear = [x.get("itemData") or {} for x in data.get("items") or []]
        gear = [x for x in gear if x.get("inventoryId") in ladder.GEAR_SLOTS]
        if not gear or (weapon_bases is not None and not any(
                x.get("inventoryId") in ("Weapon","Weapon2") and x.get("baseType") in weapon_bases for x in gear)):
            continue
        profiles.append({k:c[k] for k in ("name","url","level","skill")})
        names = {x["name"] for x in gear if x.get("frameType")==ladder.UNIQUE and x.get("name")}
        counts.update(names)
        pairs.update(combinations(sorted(names), 2))
        rare = [x for x in gear if x.get("frameType")==ladder.RARE]
        bases.update({x["baseType"] for x in rare if x.get("baseType")})
        mods.update({re.sub(r"\d+(?:\.\d+)?", "#", line) for x in rare for line in x.get("explicitMods") or []})
    return dict(total=len(profiles), items=dict(counts), profiles=profiles,
                pairs=[(list(names),n) for names,n in pairs.most_common(12) if n>=2],
                bases=bases.most_common(8), mods=mods.most_common(10))


def evaluate(engine, cfg, catalog, group, prices, budget):
    equipped = engine.equipped_item_details()
    worn = {i["name"].split(",")[0] for i in equipped if i["rarity"]=="UNIQUE"}
    weapons = {i["type"] for i in equipped if i["slot"] in WEAPON_SLOTS}
    offhand = offhand_types(equipped)
    base = engine.what_if(config=cfg)
    level = engine.info()["level"]
    options = defaultdict(list)
    for u in catalog:
        if not group["items"].get(u["name"]):
            continue
        slots = SLOTS.get(u["type"]) or (WEAPON_SLOTS if u["type"] in weapons else [])
        if slots == ["Weapon 2"] and u["type"] not in offhand:
            continue
        if slots:
            options[u["name"]].append((u,slots))

    def preview(out):
        changes = metric_changes(out, base)
        unmet = [k for k in ("Str","Dex","Int") if out.get("Req"+k,0)-out.get(k,0)>max(
            0,base.get("Req"+k,0)-base.get(k,0))]
        unmet.extend(k for k in ("SpiritUnreserved","ManaUnreserved") if out.get(k,0)<min(0,base.get(k,0)))
        return dict(changes=changes,unmet=unmet,score=changes["dps"]+changes["ehp"])

    rows, fits = [], defaultdict(list)
    for name in sorted(options,key=lambda k:-group["items"][k]):
        price = prices.get(name)
        if budget is not None and (price is None or price>budget):
            continue
        if len(rows)>=24:
            break
        u,slots = options[name][0]
        row = dict(name=name, count=group["items"][name], price=price, level=u["level"],
                   lines=u["lines"], unread=u["unread"], worn=name in worn, base=u["base"])
        rows.append(row)
        if name in worn or u["level"]>level or len(options[name])!=1:
            continue
        for slot in slots:
            try:
                if not engine.item_fits(slot,u["raw"]):
                    continue
                out = engine.what_if(config=cfg,replace_item=(slot,u["raw"]))
            except PobError:
                continue
            result = preview(out)
            fits[name].append((slot,u["raw"]))
            if "slot" not in row or (not result["unmet"],result["score"]) > (not row["unmet"],row["score"]):
                row.update(result,slot=slot)
    combos=[]
    for (a,b),count in group.get("pairs",[]):
        if not fits[a] or not fits[b] or (budget is not None and prices[a]+prices[b]>budget):
            continue
        best=None
        for sa,ta in fits[a]:
            for sb,tb in fits[b]:
                if sa==sb or {sa,sb}==set(WEAPON_SLOTS):
                    continue
                try:
                    with engine.swapped_items({sa:ta,sb:tb}):
                        result=preview(engine.what_if(config=cfg))
                except PobError:
                    continue
                if best is None or (not result["unmet"],result["score"])>(not best["unmet"],best["score"]):
                    best=dict(result,names=[a,b],slots=[sa,sb],count=count,
                              unread=options[a][0][0]["unread"]+options[b][0][0]["unread"])
        if best:
            combos.append(best)
        if len(combos)>=5:
            break
    return dict(rows=rows,combos=combos)
