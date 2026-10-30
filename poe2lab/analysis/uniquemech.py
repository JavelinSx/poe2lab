"""The unique items' lines PoB does not read, gone through for the dummy: what each one does in a fight and how the
dummy counts it (poe2lab.analysis.dummy).

Each line PoB leaves unread (its ml.extra) is matched against RULES; a rule says what kind of thing the line is:
- "state": it puts a state on the enemies (armour break, exposure, maim, blind...) when something happens - a hit, a
  crit, an ignite, a shock, the armour fully broken; the dummy gives it to the dummies the skill hits while the
  skill makes it happen often enough (DOT_WINDOW);
- "trigger": the item sets off a skill it grants on an event (casting a spell, a crit, a hit): the dummy's rate for
  that skill is the event's rate;
- "charges": it gains charges (on hit, on crit) or doubles them: the dummy's charge gains (charge cycles, crits by
  charge);
- "repeat": it hits more (another aftershock of a slam, splash of a strike): the dummy's hits;
- "crit", "flight": the dummy's own rules count it (a crit by a charge; a line of a projectile's flight);
- "rewrite": PoB reads it without its condition (in an animal form, with mace skills): the dummy gives the line to
  the skills it holds for;
- "stacks": a count PoB has in its Configuration (Fragile Regrowth, Tailwind, Withered) the dummy works out from its
  rates (a crit a second, the spells' hits, the dummy not hitting back);
- "spread": an ailment spreads to the enemies around the one it is on (Loreweave's ignites);
- "presence": it holds against the enemies in the character's Presence: the dummy gives it to the dummies within it;
- "manual": it does something the dummy cannot know by itself (stacks over time, shrines, the rare monsters killed,
  parries, moving): listed, the player ticks it on the skills canvas;
- "defence": recovery, defence, loot, flasks: nothing the dummy counts.
A line no rule knows is "unknown" - the list of what is left to go through (catalogue()).

The catalogue (catalogue(), data/unique_mechanics.json by build()) is every unique with its lines, the unread ones
and the rule of each - what the dummy counts of the uniques, and what not yet."""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CATALOGUE = ROOT / "data" / "unique_mechanics.json"
NUM = r"\(?(\d+(?:\.\d+)?)(?:-(\d+(?:\.\d+)?))?\)?"  # "25" or "(15-25)": the top of a range


def _n(m: re.Match, i: int = 1) -> float:
    """A number of a line, the top of its range."""
    return float(m.group(i + 1) or m.group(i))


ELEMENTAL_EXPOSURE = ["fireExposure", "coldExposure", "lightningExposure"]

# (kind, pattern, effect): effect is a dict, or a function of the match making one
RULES = [
    # ---- states on the enemies ----
    ("state", r"^Hits Break " + NUM + r" Armour$", {"states": ["armourBreak"], "when": "hit"}),
    ("state", r"^Breaks Armour equal to " + NUM + r"% of damage from Hits with this weapon$", {"states": ["armourBreak"], "when": "hit"}),
    ("state", r"^Inflicts Elemental Exposure when this Weapon Fully Breaks Armour$", {"states": ELEMENTAL_EXPOSURE, "when": "armourBreak"}),
    ("state", r"^Inflict Cold Exposure on Igniting an Enemy$", {"states": ["coldExposure"], "when": "ignite"}),
    ("state", r"^Inflict Fire Exposure on Shocking an Enemy$", {"states": ["fireExposure"], "when": "shock"}),
    ("state", r"^Inflict Lightning Exposure on Critical Hit$", {"states": ["lightningExposure"], "when": "crit"}),
    ("state", r"^Maim on Critical Hit$", {"states": ["maim"], "when": "crit"}),
    ("state", r"^" + NUM + r"% chance to Maim on Hit$", lambda m: {"states": ["maim"], "when": "hit", "chance": _n(m)}),
    ("state", r"^" + NUM + r"% chance to Intimidate Enemies for \d+ seconds on Hit$", lambda m: {"states": ["intimidate"], "when": "hit", "chance": _n(m)}),
    ("state", r"^Blind Chilled enemies on Hit$", {"states": ["blind"], "when": "chill"}),
    ("state", r"^Blind Targets when you Poison them$", {"states": ["blind"], "when": "poison"}),
    ("state", r"^Critical Hits with Spells apply " + NUM + r" Stacks? of Critical Weakness$", {"states": ["critWeakness"], "when": "crit", "spells": True}),
    ("state", r"^Aggravate Bleeding on targets you Critically Hit with Attacks$", {"states": ["aggravate"], "when": "crit", "attacks": True}),
    ("state", r"^" + NUM + r"% chance to Aggravate Bleeding on (?:Hit|targets you Hit with Attacks)$", lambda m: {"states": ["aggravate"], "when": "hit", "chance": _n(m)}),
    ("state", r"^Aggravate Bleeding on Enemies when they Enter your Presence$", {"states": ["aggravate"], "when": "always"}),
    ("state", r"^Enemies in your Presence are Ignited as though dealt \d+ Base Fire Damage$", {"states": ["ignite"], "when": "always"}),
    # ---- skills the item sets off ----
    ("trigger", r"^Trigger (.+?) Skill on casting a Spell$", lambda m: {"skill": m.group(1), "event": "spell"}),
    ("trigger", r"^Trigger (.+?) Skill on Critical Hit$", lambda m: {"skill": m.group(1), "event": "crit"}),
    ("trigger", r"^Trigger (.+?) Skill on killing a Shocked Enemy$", lambda m: {"skill": m.group(1), "event": "kill"}),
    ("trigger", r"^Hits with this Weapon have " + NUM + r"% chance to Trigger (.+?) per (\d+) Strength$",
     lambda m: {"skill": m.group(3), "event": "hit", "chance": _n(m), "perStrength": float(m.group(4))}),
    ("trigger", r"^Trigger (.+?) every [\d.]+ metres travelled$", lambda m: {"skill": m.group(1), "event": "move"}),
    ("trigger", r"^When you Consume a Charge Trigger (.+?) to gain", lambda m: {"skill": m.group(1), "event": "charge"}),
    # ---- charges ----
    ("charges", r"^" + NUM + r"% chance to gain an? (Power|Frenzy|Endurance) Charge on (Hit|Critical Hit)$",
     lambda m: {"charge": m.group(3).title(), "chance": _n(m), "when": "crit" if m.group(4) == "Critical Hit" else "hit"}),
    ("charges", r"^Gain an additional Charge when you gain a Charge$", {"double": True}),
    # ---- what the dummy counts by its own rules (poe2lab.analysis.dummy) ----
    ("crit", r"^Attacks consume an? (Power|Frenzy|Endurance) Charge to Critically Hit$", lambda m: {"charge": m.group(1).title()}),
    ("flight", r"for each time they have Pierced$|if they Pierced at least", {}),
    ("presence", r"^" + NUM + r"% increased Damage with Hits against targets in your Presence$",
     lambda m: {"mod": f"{_n(m):g}% increased Damage with Hits"}),
    # ---- a line PoB reads once its condition is the dummy's to say: the line without it, and when it holds ----
    ("rewrite", r"^Every second Slam Skill you use while Shapeshifted is Ancestrally Boosted$",
     {"mod": "Every second Slam Skill you use yourself is Ancestrally Boosted", "need": "form"}),
    ("rewrite", r"^Convert 100% of Fire Damage with Mace Skills to Cold Damage$",
     {"mod": "100% of Fire Damage Converted to Cold Damage", "need": "attack"}),
    # ---- stacks the dummy works out from its rates (PoB's Configuration counts) ----
    ("stacks", r"^Gain 1 Fragile Regrowth each second$", {"var": "multiplierFragileRegrowth", "max": 10, "how": "unhit"}),
    ("stacks", r"^Gain Tailwind on Critical Hit, no more than once per second$", {"var": "multiplierTailwind", "max": 10, "how": "crit"}),
    ("stacks", r"^Spells have a " + NUM + r"% chance to inflict Withered for (\d+) seconds on Hit$",
     lambda m: {"var": "multiplierWitheredStackCount", "max": 10, "how": "spellHit", "chance": _n(m), "duration": float(m.group(3))}),
    ("stacks", r"^Withered you inflict has infinite Duration$", {"var": "multiplierWitheredStackCount", "max": 10, "how": "forever"}),
    # ---- an ailment that spreads to the enemies around ----
    ("spread", r"^Ignites you inflict spread to other Enemies that stay within ([\d.]+) metres for \d+ seconds?$",
     lambda m: {"ailment": "ignite", "radius": float(m.group(1))}),
    # ---- more hits ----
    ("repeat", r"^Slam Skills you use yourself cause an additional Aftershock$", {"types": "Slam", "extra": 1}),
    ("repeat", r"^Strikes deal Splash Damage$", {"types": "Strike", "splash": True}),
]
# things the dummy cannot know by itself: the player ticks them on the canvas (a condition, a state)
MANUAL = [r"Explosive Rhythm|Explosive Fervour", r"Druidic Prowess", r"Glory", r"Shrine", r"you kill a Rare monster",
          r"Tailwind", r"Gruelling Madness", r"Runefather", r"Fragment of Divinity", r"Dark Whisper", r"Surges?\b",
          r"Ancestrally Boosted", r"Parr(?:y|ied|ying)", r"on Block|Blocking", r"while raised|when raised",
          r"Withered", r"Impale", r"Spectral Fire", r"Bloodstone Lance", r"Abyssal Wasting", r"Fear Incarnate",
          r"Repeat \+\d+ times", r"Chain \+\d+ times", r"Overkill", r"Ground while moving", r"Corpses?",
          r"Enemies in your Presence have", r"Power equal|double Power", r"Shapeshift", r"Companions?", r"Banners?",
          r"Rage spent|Maximum Rage", r"Elemental Ground Surfaces|Elemental Ground", r"Thorns", r"Remnants?",
          r"Energy (?:Generation|spent)", r"Combo expended", r"maximum added Lightning damage", r"Culled|Cull",
          r"Convert 100% of Fire Damage", r"Rolls only the minimum or maximum", r"Projectiles Pierce all",
          r"Projectiles in a circle", r"Critical Hit Chance cannot be Rerolled", r"Lucky", r"Bodach", r"Ignites you inflict spread",
          r"Curses you inflict spread", r"Knocks Back", r"Decimating Strike", r"Divine Flight", r"Smoke Cloud",
          r"load a bolt|consume the last bolt|reload", r"Projectile Range", r"Splash", r"Aggravat", r"Exposure", r"Return",
          r"when you kill an enemy|On-Kill|killed by", r"on use|during effect", r"Fragile Regrowth|Runic Binding",
          r"Lose all Power Charges", r"Undead Minion", r"Copy a random Modifier|the enemy's Power", r"Arrow fired is",
          r"as being boosted by", r"Shattered as though Frozen", r"Recently", r"Blood Loss", r"Empower an Attack",
          r"Perfect Timing", r"Spirit Of The Cat", r"Inherent loss of Rage"]
# recovery, defence, loot, flasks, movement: nothing the dummy counts
DEFENCE = [r"\bLife\b", r"\bMana\b", r"Energy Shield", r"Guard", r"Resistances?", r"Stun", r"Deflection", r"Evasion",
           r"Armour", r"Block", r"Dodge Roll", r"Flasks?", r"Charms?", r"Rarity|Quantity|Gold|Experience", r"Light Radius",
           r"Movement Speed|Sprint", r"Augment Sockets?", r"Damage taken|taken from Hits|take (?:\d+%|Fire)", r"Slow",
           r"Chill(?:ed)? on you|inflicted on you|Chill on you", r"you(?: are)? (?:be )?(?:Chilled|Frozen|Ignited|Shocked|Poisoned|Bleeding)",
           r"Curses on you|on you\b", r"Recoup", r"Leech", r"Effect is not removed|Cannot be Used|Used when", r"Divinity",
           r"Allies in your Presence", r"Party Member", r"Unlucky", r"Avoid Death", r"Overencumbrance", r"Intimidate Enemies on Block",
           r"reflected", r"Rage when", r"Minions cannot Die", r"Life Recharges", r"chance to be (?:inflicted|Poisoned)",
           r"afflicted by Ailments", r"You cannot be", r"Shocks you", r"Bleeding doesn't", r"Alternating every"]
_RULES = [(k, re.compile(p, re.I), e) for k, p, e in RULES]
DUMMY_KINDS = ("state", "trigger", "charges", "repeat", "presence", "crit", "flight", "rewrite", "stacks", "spread")  # what the dummy counts
_MANUAL = re.compile("|".join(MANUAL), re.I)
_DEFENCE = re.compile("|".join(DEFENCE), re.I)


def classify(line: str) -> dict:
    """What a line PoB does not read is for the dummy: {"kind", ...its effect}; "unknown" when nothing knows it."""
    text = line.strip()
    for kind, rx, effect in _RULES:
        m = rx.search(text)
        if m:
            return {"kind": kind, **(effect(m) if callable(effect) else effect)}
    if _MANUAL.search(text):
        return {"kind": "manual"}
    if _DEFENCE.search(text):
        return {"kind": "defence"}
    return {"kind": "unknown"}


def catalogue(engine) -> list[dict]:
    """Every unique PoB knows with its unread lines and what each is for the dummy."""
    out = []
    for u in engine.unique_catalog():
        unread = [{"line": line, **classify(line)} for line in u["unread"]]
        out.append({"name": u["name"], "base": u["base"], "kind": u["kind"], "lines": len(u["lines"]), "unread": unread})
    out.sort(key=lambda u: (u["kind"], u["name"]))
    return out


def summary(cat: list[dict]) -> dict:
    kinds: dict[str, int] = {}
    for u in cat:
        for x in u["unread"]:
            kinds[x["kind"]] = kinds.get(x["kind"], 0) + 1
    return {"uniques": len(cat), "lines": sum(u["lines"] for u in cat),
            "unread": sum(len(u["unread"]) for u in cat), "byKind": dict(sorted(kinds.items(), key=lambda kv: -kv[1]))}


def build(engine) -> dict:
    cat = catalogue(engine)
    doc = {"summary": summary(cat), "uniques": [u for u in cat if u["unread"]]}
    CATALOGUE.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    return doc


if __name__ == "__main__":
    import sys
    from ..engine import PobEngine
    sys.stdout.reconfigure(encoding="utf-8")
    d = build(PobEngine())
    print(d["summary"])
    for u in d["uniques"]:
        for x in u["unread"]:
            if x["kind"] == "unknown":
                print("unknown |", u["name"], "|", x["line"])
