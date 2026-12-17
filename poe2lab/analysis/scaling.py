"""How the build's damage grows: what kind of damage it is (attacks with a weapon, spells, minions, damage over time),
the parts it is made of (the weapon's own damage for attacks, the gem's level for spells and minions, increases,
speed, critical hits) and which kind of mod adds the most - the gradients' "one mod of X" (poe2lab.analysis.gradients)
grouped by kind, the best of each, with what PoB's numbers say of the build now: the increases it already has (one
more 20% weighs less the more there are), its crit chance and bonus, its speed.

For the Overview: short, every number PoB's."""
import re

from .. import keywords
from .gradients import Gradient
from .stats import mod_line

ELEMENTS = ("Physical", "Fire", "Cold", "Lightning", "Chaos")
AILMENTS = {"ignite": "IgniteDPS", "bleed": "BleedDPS", "poison": "PoisonDPS"}
DOT_SHARE = 0.5  # damage over time this share of the whole: a damage-over-time build
# the kinds of mods, each a few probed stats (poe2lab.analysis.stats); the build's best of each kind is shown
GROUPS = [
    ("levels", ("melee_levels", "spell_levels", "projectile_levels", "minion_levels")),
    ("added", ("added_phys_attacks", "added_fire_attacks", "added_cold_attacks", "added_lightning_attacks")),
    ("increased", ("inc_damage", "inc_attack_damage", "inc_melee_damage", "inc_area_damage", "inc_phys",
                   "inc_elemental", "inc_fire", "inc_cold", "inc_lightning", "inc_spell", "inc_projectile", "inc_chaos",
                   "inc_dot", "minion_damage")),
    ("extra", ("gain_fire",)),
    ("speed", ("attack_speed", "cast_speed", "minion_speed")),
    ("critChance", ("crit_chance", "spell_crit")),
    ("critBonus", ("crit_damage",)),
    ("charges", ("power_charges", "frenzy_charges", "max_rage")),
    ("area", ("aoe",)),
]
MIN_GAIN = 0.3  # % of damage: a kind adding less does not grow this build
# an increase of `unit`% adding gain% of damage: the increases of that kind the build already has, about (damage
# goes as 1 + the sum of increases); shown only while it reads as a sum of increases (not for a capped stat)
MAX_IMPLIED = 2000


# PoB's Calcs breakdown lines of one damage type's hit (PobEngine.damage_breakdown), what each step is
_STEPS = [
    ("source", re.compile(r"^(\d+) to (\d+) \(damage from (weapon|skill)\)$")),
    ("added", re.compile(r"^\+?(\d+) to (\d+) \(added damage\)$")),
    ("addedMult", re.compile(r"^x ([\d.]+) \(added damage multiplier\)$")),
    ("skillMult", re.compile(r"^x ([\d.]+) \(base damage multiplier\)$")),
    ("convertedAway", re.compile(r"^x ([\d.]+) \((\d+)% converted to other damage types\)$")),
    ("convertedIn", re.compile(r"^\+ (\d+) to (\d+) \(damage converted from other damage types\)$")),
    ("gained", re.compile(r"^\+ (\d+) to (\d+) \(damage gained from other damage types\)$")),
    ("enemy", re.compile(r"^x ([\d.]+) \(effective DPS modifier\)$")),
    ("share", re.compile(r"^Portion of total damage: (\d+)%$")),
]
_RANGE = re.compile(r"^([\d.]+) to ([\d.]+)$")


def _range(text) -> list[float] | None:
    m = _RANGE.match(str(text or ""))
    return [round(float(m.group(1))), round(float(m.group(2)))] if m else None


def _mult(text) -> float | None:
    m = re.match(r"^x ([\d.]+)$", str(text or ""))
    return float(m.group(1)) if m else None


def formula(bd: dict | None) -> dict | None:
    """One hit of the main skill step by step, for each damage type it deals (the biggest share first): flat damage
    (the weapon's or the skill's, added), the skill's multiplier, damage moved from other types, the base, the
    increases summed (x 4.39 = +339%), the "more" multiplied, the hit, the enemy's mitigation; then crit and speed."""
    if not bd or not bd.get("types"):
        return None
    types = []
    for t in bd["types"]:
        if not t.get("total"):
            continue
        row = {"type": t["type"], "base": _range(t.get("base")), "inc": _mult(t.get("inc")) or 1.0,
               "more": _mult(t.get("more")) or 1.0, "hit": _range(t.get("total"))}
        for line in t["lines"]:
            for key, rx in _STEPS:
                m = rx.match(line.strip())
                if not m:
                    continue
                if key in ("source", "added", "convertedIn", "gained"):
                    row[key] = [int(m.group(1)), int(m.group(2))]
                    if key == "source":
                        row["from"] = m.group(3)
                elif key == "convertedAway":
                    row[key] = int(m.group(2))
                elif key == "share":
                    row[key] = int(m.group(1))
                else:
                    row[key] = float(m.group(1))
        types.append(row)
    types.sort(key=lambda r: -(r.get("share") or 0))
    if not types:  # no hit of its own (a skill PoB shows no breakdown for)
        return None
    return {"hand": bd.get("hand") or "", "types": types, "critChance": round(bd["critChance"], 1),
            "critMultiplier": round(bd["critMultiplier"], 2), "critEffect": round(bd["critEffect"], 2),
            "speed": round(bd["speed"], 2), "averageHit": round(bd["averageHit"]), "hitChance": round(bd["hitChance"])}


def _num(o: dict, k: str) -> float:
    v = o.get(k)
    return float(v) if isinstance(v, (int, float)) else 0.0


def kind_of(out: dict, types: set[str]) -> str:
    """attack / spell / minion / dot: what the build's main damage is."""
    total = _num(out, "CombinedDPS")
    if out.get("DpsFromMinions"):
        return "minion"
    dot = sum(_num(out, k) for k in AILMENTS.values()) + _num(out, "TotalDot")
    if total and dot >= DOT_SHARE * total:
        return "dot"
    return "attack" if "Attack" in types else "spell"


def element_of(out: dict) -> str | None:
    """The ailment that deals most of the damage, else the element of the biggest hit (either hand)."""
    total = _num(out, "CombinedDPS")
    ail = max(AILMENTS, key=lambda k: _num(out, AILMENTS[k]))
    if total and _num(out, AILMENTS[ail]) >= DOT_SHARE * total:
        return ail
    hits = {el: max(_num(out, f"{el}HitAverage"), _num(out, f"MainHand.{el}HitAverage"),
                    _num(out, f"OffHand.{el}HitAverage")) for el in ELEMENTS}
    best = max(hits, key=hits.get)
    return best.lower() if hits[best] > 0 else None


def _weapon(engine, out: dict) -> dict | None:
    """The weapon (or shield) the main attack hits with: its base and its own damage lines."""
    hand = "OffHand" if any(_num(out, f"OffHand.{el}HitAverage") for el in ELEMENTS) and not any(
        _num(out, f"MainHand.{el}HitAverage") for el in ELEMENTS) else "MainHand"
    slot = ("Weapon 2" if hand == "OffHand" else "Weapon 1") + (" Swap" if engine.second_weapon_set() else "")
    it = next((i for i in engine.equipped_item_details() if i["slot"] == slot), None)
    if not it:
        return None
    lines = [m["line"] for k in ("implicit", "explicit", "runes") for m in it.get(k) or []
             if any(w in m["line"] for w in ("Damage", "Attack Speed", "Critical"))]
    return {"slot": slot, "name": it["name"], "base": it["baseName"], "type": it.get("type"), "lines": lines}


def scaling(engine, out: dict, grads: list[Gradient], types: set[str]) -> dict:
    """The Overview's card: the build's kind, element, weapon, its numbers now and the kinds of mods by what one of
    each adds (each relevant stat; the increases already there read from the increase's own gain)."""
    by_key = {g.stat.key: g for g in grads}
    kind = kind_of(out, types)
    rows = []
    for name, keys in GROUPS:
        cands = [by_key[k] for k in keys if k in by_key]
        if name == "added" and kind != "attack":
            continue
        for candidate in cands:
            gain = candidate.one["dps"]
            if gain < MIN_GAIN:
                continue
            row = {"group": name, "mod": mod_line(candidate.stat), "gain": round(gain, 1),
                   "second": round(candidate.two["dps"] - gain, 1)}
            if name in ("increased", "speed"):
                implied = candidate.stat.unit / gain * 100 - 100
                if 0 <= implied <= MAX_IMPLIED:
                    row["already"] = round(implied / 10) * 10
            rows.append(row)
    rows.sort(key=lambda r: -r["gain"])
    crit = _num(out, "CritChance")
    tags = ["Attack", "Spell", "Minion", "Melee", "Strike", "Slam", "Projectile", "Area", "Grenade",
            "CrossbowSkill", "Chains", "Totem", "Trap", "Warcry", "Channel", *ELEMENTS]
    aliases = {"CrossbowSkill": "Ammunition", "Chains": "Chain", "Channel": "Channelling"}
    keys = list(dict.fromkeys(aliases.get(tag, tag) for tag in tags if tag in types))
    terms = keywords.entries(keys)
    return {"kind": kind, "element": element_of(out), "tags": keys, "terms": terms,
            "weapon": _weapon(engine, out) if kind == "attack" else None,
            "now": {"critChance": round(crit, 1), "critBonus": round((_num(out, "CritMultiplier") - 1) * 100) if crit else None,
                    "speed": round(_num(out, "Speed"), 2), "hit": round(_num(out, "AverageHit") or max(
                        _num(out, "MainHand.AverageHit"), _num(out, "OffHand.AverageHit")))},
            "mods": rows,
            "formula": None if kind == "minion" else formula(engine.damage_breakdown())}
