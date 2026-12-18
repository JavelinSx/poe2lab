"""The dummy: the build's damage per second on target dummies laid out by hand - one boss or a pack - from all its
skills at once, each used the way the player sets it up (spammed for a share of the time, on its cooldown, every
N seconds, at a rate of its own when something triggers it).

Where things are is the player's: the dummies, each skill's target point, the zones of its curses, the Mirrors of
Refraction. Which dummy a skill hits comes from the skill's own numbers in PoB: an area skill hits the dummies within
its radius (metres) of its target point; a projectile skill flies from the character towards its target point,
piercing or stopping at the first dummy, coming back when it returns, and is copied by a mirror it passes (the
copies fly out from the mirror in a nova). A dummy's state - its rarity, the curses whose zone it is in, the
ailments the skills set to apply them put on it - is a PoB Configuration for that dummy: what PoB counts for each
skill on it. A skill's damage on one dummy is PoB's own (its DPS over its use rate: one use's damage on one target),
damage over time added while the skill keeps hitting it.

A rough estimate on purpose: positions, mirror copies and trigger rates are the player's guesses; PoB does every
number it can."""
import math
import random
import re
from dataclasses import dataclass

from .. import knowledge
from . import uniquemech
from ..engine.luahost import lua_string
from .unmodeled import _times

# a dummy's kind -> PoB's Configuration (enemyIsBoss; rares by their own condition)
KINDS = {"normal": {"enemyIsBoss": "None"}, "rare": {"enemyIsBoss": "None", "conditionEnemyRareOrUnique": True},
         "boss": {"enemyIsBoss": "Boss"}, "pinnacle": {"enemyIsBoss": "Pinnacle"}, "uber": {"enemyIsBoss": "Uber"}}
# what a skill can be set to put on the dummies in its area -> PoB's Configuration box
STATES = {"shock": "conditionEnemyShocked", "freeze": "conditionEnemyFrozen", "chill": "conditionEnemyChilled",
          "ignite": "conditionEnemyIgnited", "armourBreak": "conditionEnemyArmourBroken",
          "coldExposure": "conditionEnemyColdExposure", "fireExposure": "conditionEnemyFireExposure",
          "lightningExposure": "conditionEnemyLightningExposure", "electrocute": "conditionEnemyElectrocuted",
          "bleed": "conditionEnemyBleeding", "maim": "conditionEnemyMaimed", "intimidate": "conditionEnemyIntimidated",
          "blind": "conditionEnemyBlinded", "critWeakness": "conditionEnemyCriticalWeakness",
          "aggravate": "conditionBleedAggravated", "pinned": "conditionEnemyPinned",
          "immobilised": "conditionEnemyImmobilised", "crushed": "conditionEnemyCrushed",
          "ash": "conditionEnemyCoveredInAsh", "frost": "conditionEnemyCoveredInFrost",
          "heavyStun": "conditionEnemyHeavyStunned", "unnerved": "conditionEnemyUnnerved"}
# What happened "recently" (the game's 4 seconds) PoB asks in its Configuration, decided by the layout's rates: a crit,
# a hit that did not crit, an enemy frozen, a Power Charge gained; a kill (and of a shocked enemy) on a pack - the
# lone boss is not killed while it is fought
RECENT = 4.0
# Uniques' lines PoB does not read (poe2lab.analysis.uniquemech): a state a skill puts on the dummies it hits counts
# while the skill makes it happen at least once in STATE_WINDOW seconds; strikes' splash reaches SPLASH_RADIUS around
# a target hit (an estimate: the game does not say it); the triggers a unique grants go off at their event's rate
STATE_WINDOW = 4.0
SPLASH_RADIUS = 1.5
# Where the character stands: by hand (scenario "char"), or - its main skill hitting in melee - beside its target,
# STAND_OFF metres before it; else at 0,0. From there PoB's distance to each dummy (enemyDistance: the Presence, close
# range, the accuracy over distance) and being Surrounded (enough dummies within its radius) count. Close range is
# CLOSE_RANGE metres (an estimate: the game does not say it); the distance is counted in whole metres (PoB once per
# metre), up to FAR.
STAND_OFF = 1.0
CLOSE_RANGE = 2.0
FAR = 15
# what a skill puts on what it hits, read from PoB: an ailment its hits all but always inflict (its chance, %); what
# the build can do at all (PoB's flags: breaking armour, exposures) - the default states of its area on the dummy
APPLIES_CHANCE = 50
APPLY_FLAGS = {"armourBreak": "Condition:CanArmourBreak", "fireExposure": "Condition:CanApplyFireExposure",
               "coldExposure": "Condition:CanApplyColdExposure", "lightningExposure": "Condition:CanApplyLightningExposure"}
# Warcries: how many the build used in the last 4 seconds and how many different ones - what "for each time you've
# Warcried Recently" (PoB's multiplier) and "for each different Warcry" (a line PoB does not read) count; a corpse
# exploded by each warcry (Warcaller's Bellow) is PoB's monster explosion, used once per warcry on a pack
WARCRY_RECENT = 4.0
CORPSE_SKILL = "On Kill Monster Explosion"
_PER_DIFFERENT_WARCRY = re.compile(r"^(\d+)% increased Damage for each different Warcry you've used Recently$", re.I)
_WARCRY_CORPSES = re.compile(r"Warcries Explode Corpses", re.I)
# Charges: a skill that spends them on use (Flicker Strike: a strike more for each Power Charge) is used in bursts -
# all its charges at once, then the skill that gains them (Ice Strike with Ailith's Chimes) until they are full
# again. Its burst is PoB's (AverageBurstHits), how many the generator gains a use read from its lines: a chance per
# Combo expended counts COMBO_EXPENDED (the player: two or three Ice Strikes refill six charges)
CONSUMES = {"SkillConsumesPowerChargesOnUse": "Power", "SkillConsumesFrenzyChargesOnUse": "Frenzy",
            "SkillConsumesEnduranceChargesOnUse": "Endurance"}
_GAINS_CHARGE = re.compile(r"(\d+(?:\.\d+)?)% (?:Surpassing )?chance to gain an? (Power|Frenzy|Endurance) Charge"
                           r"(?=.*?(per Combo expended))?", re.I)
_RANDOM_CHARGE = re.compile(r"(\d+(?:\.\d+)?)% chance to grant an additional random Charge", re.I)
COMBO_EXPENDED = 10
# a weapon whose attacks spend a charge to crit (Nebuloch: "Attacks consume an Endurance Charge to Critically Hit",
# a line PoB does not read): the attacks crit as often as the build gains that charge - the gains of its skills used
# a second over the attacks a second of the skills on that weapon's set
_CRIT_BY_CHARGE = re.compile(r"^Attacks consume an? (Power|Frenzy|Endurance) Charge to Critically Hit$", re.I)
ALWAYS_CRIT = "Your Hits are always Critical Hits"
# a skill triggered when its shield is fully imbued (Magma Barrier's Magma Spray): once per imbuing
_IMBUES = re.compile(r"Fully imbues Shield in (\d+(?:\.\d+)?) seconds", re.I)
_GAIN_ON_BLOCK = re.compile(r"gain_(power|frenzy|endurance)_charge_on_block", re.I)
# a wall's segments deal more when the character's own skills shatter them (Shield Wall: slams, warcries, Shield
# Charge) - the build has one of them, so they do
_SHATTERED = re.compile(r"^(\d+)% more Damage if destroyed by your Skills$", re.I)
NOT_DAMAGE = {"Buff", "Persistent", "Aura", "Herald"}  # a damaging movement skill (a warp), a warcry still count
DUMMY_RADIUS = 0.6  # metres: how wide a dummy is for a projectile to touch it
# how wide each kind is by default (a pinnacle boss is a big target; the player sets it on the field)
KIND_RADIUS = {"normal": 0.6, "rare": 0.8, "boss": 2.0, "pinnacle": 2.5, "uber": 2.5}
PROJECTILE_RADIUS = 0.5  # metres: how wide a flown projectile is (not in PoB; a Frostbolt touches two monsters side by side)
PROJECTILE_RANGE = 15.0  # metres a projectile flies before it is gone or comes back (the player: Frostbolt, 15 m)
MIRROR_SPREAD = 4.0  # metres around the character the mirrors appear in, at random (the player: in the Presence)
MIRROR_TOUCH = 0.8  # metres: a projectile this close to a mirror shatters it
MIRROR_COPIES = 7  # Mirror of Refraction: "Projectiles which shatter Mirrors are copied 7 times"
FAN_STEP = math.radians(8)  # the angle between the projectiles of one use
DOT_KEYS = ("TotalDot", "IgniteDPS", "PoisonDPS", "BleedDPS", "BurningGroundDPS", "CausticGroundDPS")
# how long each lasts after a hit (PoB's): a skill used seldom keeps it up only that share of the time
DOT_DURATIONS = {"IgniteDPS": "IgniteDuration", "PoisonDPS": "PoisonDuration", "BleedDPS": "BleedDuration",
                 "TotalDot": "Duration", "BurningGroundDPS": "Duration", "CausticGroundDPS": "Duration"}
# What PoB does not count, gone through for every skill: its gem's and supports' stats PoB leaves out and the gear
# lines of its weapon set PoB cannot read (poe2lab.knowledge). A line that holds at some point of a projectile's
# flight - for each pierce, after a pierce, returning - is read without its condition (PoB parses the rest) and
# applied by the flight; the rest is listed on the skill as not counted.
_WHEN = [
    ("perPierce", re.compile(r",?\s+for each (?:time (?:they|it) ha(?:ve|s) Pierced|enemy (?:they|it) ha(?:ve|s) "
                             r"Pierced|enemy Pierced)$", re.I)),
    ("afterPierce", re.compile(r",?\s+(?:after Piercing an Enemy|if (?:they|it) ha(?:ve|s) Pierced(?: an Enemy)?|"
                               r"against Pierced (?:targets|enemies)|to targets (?:they|it) Pierces?)$", re.I)),
]
_RETURN = re.compile(r"^(?:(Attack|Spell) )?Projectiles(?: from Supported Skills)? Return(?: to you)?"
                     r"(?: if they(?: have)? Pierced at least (\d+) times?)?$", re.I)
_PROJ_SUBJECT = re.compile(r"^(?:(Attack|Spell) )?Projectiles(?: from Supported Skills)? (?:deal|have|gain) ", re.I)
_QUIVER_BONUS = re.compile(r"(\d+)% increased bonuses gained from Equipped Quiver", re.I)
# skill stats the dummy uses by itself: the mirrors' limit and rate, one storm at a time
HANDLED = {"base_mirror_of_refraction_limit", "cooldown_recovery_modifiers_also_apply_to_repeat_interval",
           "lightning_storm_max_number_of_storms"}
# how a skill is aimed and moved with while used: nothing to count
_AIM = re.compile(r"performing_action|^console_|precise_cursor|contact_(?:position|direction)|show_cull_range|"
                  r"desired_amount|^base_is_projectile$|modular_projectiles|check_for_targets|hit_frequency_variance",
                  re.I)
# a gear line that may move a skill's damage (charges on kill, flask effects are the character's, not the skill's)
_DAMAGE_LINE = re.compile(r"\b(?:damage|critical(?:ly)?|projectiles?|pierce|chain|fork|return|spells?|attacks?|cast|area)\b",
                          re.I)
_NUMBER = re.compile(r"\d+(?:\.\d+)?")


def _scaled(line: str, k: float) -> str:
    """The line's numbers k times, whole (PoB reads most lines in whole numbers)."""
    if k == 1:
        return line
    return _NUMBER.sub(lambda m: str(int(float(m.group()) * k + 0.5)), line)


def flight_line(text: str, can_parse) -> dict | None:
    """A line that holds at some point of a projectile's flight, as PoB reads it then: {"when": "perPierce" |
    "afterPierce", "line", "kind"} or {"when": "returns", "kind", "after": pierces needed}; "kind": the skills it is
    for (Attack, Spell) or None. None when it is no such line or PoB cannot read the rest."""
    text = " ".join(text.split())
    m = _RETURN.match(text)
    if m:
        return {"when": "returns", "kind": m.group(1) and m.group(1).capitalize(), "after": int(m.group(2) or 0)}
    for when, cond in _WHEN:
        if not cond.search(text):
            continue
        rest = cond.sub("", text)
        sm = _PROJ_SUBJECT.match(rest)
        kind = sm.group(1).capitalize() if sm and sm.group(1) else None
        tries = [rest] + ([rest[sm.end():]] if sm else [])
        for t in tries:
            t = t[:1].upper() + t[1:]
            if can_parse(t):
                return {"when": when, "line": t, "kind": kind}
    return None


def _worn(slot: str, weapon_set: int) -> bool:
    return not slot.startswith("Weapon") or ("Swap" in slot) == (weapon_set == 2)


def beyond_pob(gaps, group: dict, name: str, supports, items: dict, weapon_set: int, types, can_parse) -> dict:
    """What PoB leaves out for one skill, gone through line by line: its gem's and supports' stats (its group's) and
    the gear lines of the weapon set it is used with - a quiver's grown by the same set's "increased bonuses gained
    from Equipped Quiver". {"flight": [lines the flight applies], "returns", "returnAfter": pierces before a return,
    "notCounted": [the rest that may matter]}."""
    gems = {name, *supports}
    tag = f"(группа {group['index']})"
    quiver = 1 + sum(int(m.group(1)) for slot, it in items.items() if _worn(slot, weapon_set)
                     for line in _lines(it) if (m := _QUIVER_BONUS.search(line))) / 100
    out = {"flight": [], "returns": False, "returnAfter": 0, "notCounted": []}
    for gap in gaps:
        if gap.source == "skill":
            gem = gap.where[:-len(tag)].strip() if gap.where.endswith(tag) else None
            if gem not in gems or gap.what in HANDLED or _AIM.search(gap.what):
                continue
            src, from_item, scale = gem, False, 1.0
        else:
            m = re.match(r"^(.*) \((.+)\)$", gap.where)
            if not m or not _worn(m.group(2), weapon_set):
                continue
            it = items.get(m.group(2)) or {}
            src, from_item, scale = m.group(1), True, quiver if it.get("type") == "Quiver" else 1.0
        f = flight_line(gap.text, can_parse)
        if f:
            if "Projectile" not in types or (f["kind"] and f["kind"] not in types):
                continue  # another kind of skill's line
            if f["when"] == "returns":
                if f["after"]:
                    out["returnAfter"] = min(out["returnAfter"] or f["after"], f["after"])
                else:
                    out["returns"] = True
            else:
                out["flight"].append({"when": f["when"], "line": _scaled(f["line"], scale), "text": gap.text,
                                      "local": gap.text_local, "from": src, "item": from_item,
                                      "scale": round(scale, 2)})
            continue
        # a gear line kept when it may move damage, or when the uniques' rules know it (an aftershock, more charges)
        known = from_item and uniquemech.classify(gap.text)["kind"] in uniquemech.DUMMY_KINDS
        if from_item and not known and not _DAMAGE_LINE.search(gap.text):
            continue
        if gap.likely_impact or known:
            out["notCounted"].append({"text": " ".join(gap.text.split()), "local": " ".join(gap.text_local.split()),
                                      "from": src, "item": from_item})
    return out


def _lines(it: dict) -> list[str]:
    return [m["line"] for k in ("implicit", "explicit", "enchant", "runes") for m in it.get(k) or []]


# Ice crystals (Frost Wall, Grim Pillars): objects the projectiles fly through - a pierce each - and break; a broken
# crystal explodes on the dummies around it. Their sizes are not in PoB: these are the dummy's.
CRYSTAL_RADIUS = 0.35  # metres: how wide a crystal is
CRYSTAL_SPACING = 0.7  # metres between the crystals of a wall
FISSURE_SPREAD = math.radians(12)  # the angle between a slam's fissures (a wall along a fissure follows it)
CASCADE_STEP = 2.0  # metres a cascade is put to either side of the targeted area
WALL_FROM = 1.0  # metres from the character a wall along a fissure starts
WALL_CRYSTALS_MAX = 30  # crystals of one use of a wall at most, all its fissures and cascades (the player, in game)


def crystal_spots(c: dict, tx: float, ty: float, use: int = 0, origin=(0., 0.)) -> list[tuple[float, float]]:
    """Where one use of an ice-crystal skill puts its crystals. A wall: across the aim at its target point, or with
    "along a fissure" (Ahn's Citadel) from the character along each fissure (Kaom's Madness: more of them, fanned) -
    a crystal every CRYSTAL_SPACING of its length; pillars: around the character within the skill's radius, turned
    each use. Spell Cascade puts the same to either side."""
    if origin != (0., 0.):
        x, y = origin
        return [(a + x, b + y) for a, b in crystal_spots(c, tx - x, ty - y, use)]
    base = math.atan2(ty, tx)
    px, py = -math.sin(base), math.cos(base)  # across the aim
    sides = int(c.get("cascades") or 0)
    shifts = [k * CASCADE_STEP for k in range(-sides, sides + 1)]
    out = []
    if c.get("wall"):
        length, lines = c["wall"], 1 + int(c.get("fissures") or 0)
        # a crystal every CRYSTAL_SPACING, but no more than WALL_CRYSTALS_MAX in one use (the player: even the
        # biggest wall has 30): with more walls (fissures, cascades) each one's crystals stand further apart
        n = max(1, min(int(length / CRYSTAL_SPACING) + 1, WALL_CRYSTALS_MAX // (lines * len(shifts))))
        for sh in shifts:
            for f in range(lines):
                ang = base + (f - (lines - 1) / 2) * FISSURE_SPREAD
                dx, dy = math.cos(ang), math.sin(ang)
                for k in range(n):
                    if c.get("alongFissure"):
                        along = WALL_FROM + k * length / max(n - 1, 1)
                        out.append((sh * px + dx * along, sh * py + dy * along))
                    else:  # across the aim at the target point
                        off = -length / 2 + k * length / max(n - 1, 1)
                        out.append((tx + sh * px - dy * off, ty + sh * py + dx * off))
    elif c.get("pillars"):
        r = c.get("spread") or 4.0
        for sh in shifts:
            for i in range(int(c["pillars"])):
                a = 2 * math.pi * i / c["pillars"] + use * 0.7
                d = r * (0.35 + 0.65 * ((i * 0.618 + use * 0.31) % 1))
                out.append((sh * px + d * math.cos(a), sh * py + d * math.sin(a)))
    return [(round(x, 2), round(y, 2)) for x, y in out]


def _flag(engine, name: str) -> bool:
    """A flag of the build's main calculation (what the build can do: break armour, apply exposure)."""
    return bool(engine._json(f"""
local env = build.calcsTab.mainEnv
return _poe2lab_json(env ~= nil and env.player.modDB:Flag(nil, {lua_string(name)}) == true)"""))


def _build_lines(engine, items: dict | None = None) -> list[str]:
    """The lines of the build's passives and gear (what a build-wide rule reads)."""
    lines = [line for ls in engine.node_lines().values() for line in ls]
    for it in (items or {}).values():
        lines += [m["line"] for k in ("implicit", "explicit", "enchant", "runes") for m in it.get(k) or []]
    return lines


def warcry_corpses(engine, items: dict | None = None) -> bool:
    """Whether the build's warcries explode corpses (Warcaller's Bellow)."""
    return any(_WARCRY_CORPSES.search(line) for line in _build_lines(engine, items))


def per_different_warcry(engine) -> float:
    """"N% increased Damage for each different Warcry you've used Recently" of the build (PoB does not read it)."""
    return sum(float(m.group(1)) for line in _build_lines(engine) if (m := _PER_DIFFERENT_WARCRY.match(line.strip())))


def charge_gains(lines: list[str]) -> dict[str, float]:
    """Charges a use of the skill gains, by kind, from its lines PoB leaves out ("25% Surpassing chance to gain a
    Power Charge when expending Combo ... per Combo expended"; "15% chance to grant an additional random Charge")."""
    out: dict[str, float] = {}
    for line in lines:
        for m in _GAINS_CHARGE.finditer(line):
            out[m.group(2).title()] = out.get(m.group(2).title(), 0.0) + float(m.group(1)) / 100 * (
                COMBO_EXPENDED if m.group(3) else 1)
    extra = sum(float(m.group(1)) / 100 for line in lines for m in _RANDOM_CHARGE.finditer(line))
    return {k: round(v * (1 + extra / 3), 3) for k, v in out.items()}  # a random charge: one kind of three


def charge_cycle(consumer: dict, generator: dict, gain: float | None = None) -> dict:
    """A burst of the consumer (all its charges) and the generator's uses that refill them: uses per second of each
    (the consumer's in its strikes, the unit PoB's damage of one is in), and the cycle's length."""
    kind = consumer["consumes"]
    per = max(float(gain if gain is not None else (generator.get("gains") or {}).get(kind, 0)), 0.01)
    refill = math.ceil(max(consumer["charges"], 1) / per)
    burst = max(consumer["burst"], 1.0)
    t = refill / max(generator["speed"], 0.01) + burst / max(consumer["speed"], 0.01)
    return {"consumer": burst / t, "generator": refill / t, "refill": refill, "burst": burst, "time": round(t, 2),
            "gain": round(per, 2)}


def use_hit(o: dict) -> float:
    """One use's hit on one target as PoB has it: its damage per second over its uses per second; a skill PoB has
    no rate for (triggered: a shield's wave a warcry sets off) by its hit - its own, its weapon's - or, failing
    those, its whole damage less what goes over time."""
    speed = _num(o, "Speed")
    if speed and _num(o, "TotalDPS"):
        return _num(o, "TotalDPS") / speed
    hit = _num(o, "AverageHit") or _num(o, "MainHand.AverageHit") or _num(o, "OffHand.AverageHit")
    if hit:
        return hit
    return max(0.0, _num(o, "CombinedDPS") - sum(_num(o, k) for k in DOT_KEYS))


def _num(o: dict, key: str) -> float:
    v = o.get(key)
    return float(v) if isinstance(v, (int, float)) else 0.0


def keep_main(engine):
    """Puts the build's skills back as they were picked after the dummy has made each skill the main one in turn."""
    return engine.kept_main()


def skills(engine, statdesc_dir=None, mods: tuple = ()) -> list[dict]:
    """The build's skills as the dummy uses them: each active skill of an enabled group with PoB's numbers for it as
    the main skill - one use's damage on one target, uses per second, cooldown, duration, its area and projectiles -
    and what it is (damage, curse, mirrors, meta, buff). Curses socketed into Blasphemy are an aura around the
    character. What PoB leaves out of each skill is gone through (beyond_pob)."""
    out = []
    groups = engine.skill_groups()
    items = {it["slot"]: it for it in engine.equipped_item_details()}
    gaps = knowledge.collect(engine, statdesc_dir).gaps
    parsed: dict[str, bool] = {}
    can_parse = lambda line: parsed.setdefault(line, engine.can_parse_mod(line))  # noqa: E731
    shown = 2 if engine.second_weapon_set() else 1
    surround_min = max(1, int(engine._json("""
local env = build.calcsTab.mainEnv
return _poe2lab_json(env and env.player.modDB:Sum("BASE", nil, "SurroundedMinimum") or 5)""") or 5))
    build_applies = [k for k, flag in APPLY_FLAGS.items() if _flag(engine, flag)]
    corpses = warcry_corpses(engine, items)
    for g in groups:
        if not g["enabled"]:
            continue
        supports = [x["name"] for x in g["gems"] if x["support"] and x["enabled"]]
        owners = [x["name"].removeprefix("Load ") for x in g["gems"] if not x["support"]]
        aura = any(a["name"] == "Blasphemy" for a in g["actives"])
        minion_sources = set()
        for i, a in enumerate(g["actives"], 1):
            types = set(a["types"])
            engine.set_main_skill(g["index"], i)
            o = engine.what_if(mods=list(mods))
            speed = _num(o, "Speed")
            total = _num(o, "TotalDPS")
            kind = ("mirror" if a["name"] == "Mirror of Refraction" else "curse" if "AppliesCurse" in types
                    else "meta" if "Meta" in types or a["name"].startswith("Cast on") or a["name"] == "Blasphemy"
                    else "damage" if (total or use_hit(o) or any(_num(o, k) for k in DOT_KEYS))
                    and not types & NOT_DAMAGE else "warcry" if "Warcry" in types else "other")
            # PoB exposes both proxy actions and the parent summon with minion damage already included.
            proxy = "SkillGrantedBySupport" in types and "UsedByProxy" in types
            summon = "SkillGrantedBySupport" in types and o.get("DpsFromMinions")
            if summon and a["name"] in minion_sources:
                kind = "component"
            if summon:
                minion_sources.add(a["name"])
            action_rate = speed
            if speed and _num(o, "Cooldown") and abs(speed * o["Cooldown"] - 1) < .01:
                uncapped = engine.what_if(mods=[*mods, "100000% increased Cooldown Recovery Rate"])
                action_rate = max(speed, _num(uncapped, "Speed"))
            applies = [st for st, key in (("ignite", "IgniteChance"), ("bleed", "BleedChance")) if _num(o, key) >= APPLIES_CHANCE]
            ws = g.get("weaponSet") or shown  # the set the skill is used with (both: the one the build shows)
            beyond = beyond_pob(gaps, g, a["name"], supports, items, ws, types, can_parse)
            consumes = next((k for t, k in CONSUMES.items() if t in types), None)
            # the unique lines of its weapon set PoB does not read, each as uniquemech has it
            gear_rules = [uniquemech.classify(n["text"]) | {"line": n["text"], "from": n.get("from", "")}
                          for n in beyond["notCounted"] if n.get("item")]
            own = [n["text"] for n in beyond["notCounted"] if not n.get("item")]
            out.append({
                "id": f"{g['index']}:{i}", "group": g["index"], "index": i, "name": a["name"], "kind": kind,
                "effectId": a.get("effectId"), "proxy": proxy, "actionRate": action_rate,
                "owner": a["name"] if a["name"] in owners else (owners or [g["actives"][0]["name"]])[0],
                "weaponSet": ws, "boundSet": g.get("weaponSet") or 0, "fixedSet": bool(g.get("fixedSet")),
                "flight": beyond["flight"], "notCounted": beyond["notCounted"],
                "returnAfter": beyond["returnAfter"],
                "sustained": "Sustained" in types and "Projectile" not in types,  # a storm that stands and strikes
                "travel": bool(types & {"Travel", "Movement"}),
                "hitParts": {el: _num(o, el + "HitAverage") or sum(
                    _num(o, hand + el + "HitAverage") for hand in ("MainHand.", "OffHand."))
                    for el in ("Physical", "Fire", "Cold", "Lightning", "Chaos")},
                "damageTypes": [
                    el for el, dots in (("Physical", ("BleedDPS",)), ("Fire", ("IgniteDPS", "BurningGroundDPS")),
                                     ("Cold", ()), ("Lightning", ()), ("Chaos", ("PoisonDPS", "CausticGroundDPS")))
                    if any(_num(o, hand + el + "HitAverage") > 0 for hand in ("", "MainHand.", "OffHand."))
                    or any(_num(o, key) > 0 for key in dots)
                    or _num(o, el + "Dot") > 0
                ],
                "types": sorted(types), "supports": supports, "inAura": aura and kind == "curse",
                "warcry": "Warcry" in types, "applies": applies + (build_applies if kind == "damage" else []),
                "corpses": corpses and a["name"] == CORPSE_SKILL,  # exploded by each warcry, on a pack
                "projectile": "Projectile" in types, "speed": speed,
                "mana": _num(o, "ManaCost"), "pool": o.get("ManaUnreserved"), "regen": _num(o, "ManaRegenRecovery"),
                "fireRate": _num(o, "FiringRate"), "clip": _num(o, "EffectiveBoltCount") or _num(o, "BoltCount"),
                "reload": o.get("EffectiveReloadTime", _num(o, "ReloadTime")),
                "perUse": use_hit(o), "dps": total or _num(o, "CombinedDPS"),
                "dot": sum(_num(o, k) for k in DOT_KEYS),
                "cooldown": _num(o, "Cooldown"), "duration": _num(o, "Duration"),
                "radius": _num(o, "AreaOfEffectRadiusMetres"), "radius2": _num(o, "AreaOfEffectRadiusSecondaryMetres"),
                "projectiles": max(1, int(round(_num(o, "ProjectileCount") or 1))),
                "pierce": int(_num(o, "PierceCount")),  # how many dummies a projectile goes through (100: all)
                "returns": beyond["returns"],
                "triggered": "Triggered" in types or (kind != "meta" and any(x["name"].startswith("Cast on") for x in g["actives"])),
                "speedMod": _num(o, "ProjectileSpeedMod") or 1.0,
                # charges: what it spends a use (its burst of strikes) and what a use of it gains
                "consumes": consumes, "charges": _num(o, f"Removable{consumes}Charges") if consumes else 0,
                "burst": _num(o, "AverageBurstHits") or 1.0, "gains": charge_gains(own),
                "imbue": next((float(m.group(1)) for line in own if (m := _IMBUES.search(line))), None),
                "shattered": next((float(m.group(1)) for line in own if (m := _SHATTERED.match(line))), None),
                "critCharge": next((m.group(1).title() for n in beyond["notCounted"] if n.get("item") and "Attack" in types
                                    and (m := _CRIT_BY_CHARGE.match(n["text"]))), None),
                "crit": _num(o, "CritChance"), "str": _num(o, "Str"), "presence": _num(o, "PresenceRadiusMetres"),
                "surround": _num(o, "SurroundedRadius") / 10, "surroundMin": surround_min,
                "gearRules": [r for r in gear_rules if r["kind"] in uniquemech.DUMMY_KINDS and r["kind"] not in ("crit", "flight")],
                "form": bool(types & {"Bear", "Wolf", "Wyvern"}),  # used in an animal form (a druid's)
            })
            desc = (a.get("description") or "").lower()
            if "lightning beams" in desc and "detonator" in desc:
                sets = engine._stat_set(g["index"], a["name"], None)
                if [x["label"] for x in sets[:2]] == ["Impact", "Explosion"]:
                    out[-1]["detonationSet"] = sets[1]["index"]
            elif "Detonator" in types or ("lightning beams" in desc and "emit" in desc):
                out[-1]["detonator"] = True
            _gear_effects(out[-1], types)
            if "IceCrystal" in types and kind == "damage":
                out[-1]["crystal"] = c = _crystals(engine, g, i, a["name"], supports, o)
                c["perUse"] = len(crystal_spots(c, 9.0, 0.0))
            if kind == "mirror":  # how many copies a shattered mirror makes, how many mirrors at once
                out[-1]["copies"] = int(round(_num(o, "ProjectileCount"))) or MIRROR_COPIES
                out[-1]["limit"] = int(_gem_stat(engine, g, a["name"], "base_mirror_of_refraction_limit")) or MIRROR_LIMIT
        if minion_sources:
            for component in out:
                if component["group"] == g["index"] and component.get("proxy"):
                    component["kind"] = "component"
    # a skill its group's buff sets off once the shield is imbued (Magma Barrier -> Magma Spray): once per imbuing
    for s in out:
        if s["triggered"] and not s["imbue"]:
            mate = next((x for x in out if x["group"] == s["group"] and x["imbue"]), None)
            if mate:
                s["imbue"] = mate["imbue"]
                # what the imbued block grants besides ("... and grant you an Endurance Charge": the buff's stat)
                for kind in {m.group(1).title() for n in mate["notCounted"] if not n.get("item")
                             for m in [_GAIN_ON_BLOCK.search(n["text"])] if m}:
                    s["gains"][kind] = s["gains"].get(kind, 0) + 1
    return out


def char_position(scenario: dict, places: dict, by_id: dict) -> tuple[float, float, bool]:
    """(x, y, auto): the player's spot, else beside the main melee skill's target, else 0,0."""
    own = scenario.get("char")
    if isinstance(own, dict) and "x" in own and "y" in own:
        return float(own["x"]), float(own["y"]), False
    # the skill used most: spammed (by its share), or one used in bursts on charges
    spam = [(i, p if p.get("mode") != "charges" else {**p, "share": 100}) for i, p in places.items()
            if (p.get("mode", "spam") == "spam" and float(p.get("share", 100) or 0) > 0 or p.get("mode") == "charges")
            and by_id[i]["kind"] == "damage"]
    if not spam:
        return 0.0, 0.0, True
    i, p = max(spam, key=lambda ip: float(ip[1].get("share", 100) or 0))
    if "Melee" not in by_id[i]["types"]:
        return 0.0, 0.0, True
    tx, ty = float(p.get("x", 0)), float(p.get("y", 0))
    d = math.hypot(tx, ty)
    if d <= STAND_OFF:
        return 0.0, 0.0, True
    return tx - tx / d * STAND_OFF, ty - ty / d * STAND_OFF, True


def _gear_effects(s: dict, types: set):
    """What the uniques' rules make of one skill: charges a use gains (on hit, on crit, all doubled), more hits (a
    slam's aftershock, a strike's splash), the event a unique sets it off on."""
    hits_skill = s["kind"] == "damage" and not s["triggered"]
    double = any(r["kind"] == "charges" and r.get("double") for r in s["gearRules"])
    for r in s["gearRules"]:
        if r["kind"] == "charges" and r.get("charge") and hits_skill:
            per = r["chance"] / 100 * (s["crit"] / 100 if r["when"] == "crit" else 1)
            s["gains"][r["charge"]] = round(s["gains"].get(r["charge"], 0) + per, 3)
        elif r["kind"] == "repeat" and r.get("types") == "Slam" and "Slam" in types:
            s["aftershock"] = s.get("aftershock", 0) + r["extra"]
        elif r["kind"] == "repeat" and r.get("splash") and "Melee" in types and "Attack" in types and "Slam" not in types:
            s["splash"] = True
        elif r["kind"] == "trigger" and s["triggered"] and r["skill"] == s["name"]:
            s["event"] = {k: r[k] for k in ("event", "chance", "perStrength") if k in r}
    if double:
        s["gains"] = {k: v * 2 for k, v in s["gains"].items()}


def _crystals(engine, g: dict, i: int, name: str, supports, o: dict) -> dict:
    """An ice-crystal skill's crystals from its gem and supports: their life (PoB), how many and where (a wall's length,
    fissures, cascades; pillars and their limit), and the explosion a broken one makes (its own stat set, if any)."""
    stat = lambda st: _gem_stat(engine, g, name, st)  # noqa: E731
    sup = lambda st: sum(_gem_stat(engine, g, x, st) for x in supports)  # noqa: E731
    sets = engine._stat_set(g["index"], name, None)
    explosion = next((st["index"] for st in sets if "xplosion" in st["label"]), 1)
    radius = _num(o, "AreaOfEffectRadiusMetres")
    if explosion != 1:
        with engine.shown_stat_set(g["index"], name, explosion):
            engine.set_main_skill(g["index"], i)
            radius = _num(engine.what_if(), "AreaOfEffectRadiusMetres") or radius
        engine.set_main_skill(g["index"], i)
    wall = stat("wall_maximum_length") / 10 * (1 + sup("wall_maximum_length_+%") / 100)
    return {"life": _num(o, "IceCrystalLife"), "explosionSet": explosion, "explosionRadius": radius or 1.0,
            "duration": _num(o, "Duration"), "wall": round(wall, 2),
            "alongFissure": bool(sup("wall_is_created_along_a_fissure_instead")),
            "fissures": int(sup("base_number_of_additional_fissures")),
            "cascades": int(sup("support_spell_cascade_number_of_cascades_per_side")),
            "pillars": int(stat("grim_pillars_number_of_pillars_to_create")),
            "limit": int(stat("base_number_of_grim_pillars_allowed")), "spread": _num(o, "AreaOfEffectRadiusMetres")}


def _gem_stat(engine, group: dict, name: str, stat: str) -> float:
    """A stat of the build's own gem (its level and quality counted): what the gem says, whether PoB uses it or not."""
    gem = next((x for x in sorted(group["gems"], key=lambda x: x["support"]) if x["name"] == name), None)
    if not gem:
        return 0.0
    v = engine._json(f"""
local g = build.skillsTab.socketGroupList[{int(group["index"])}]
local gem = g and g.gemList[{int(gem["index"])}]
local total = 0
if gem and gem.gemData then
  local ge = gem.gemData.grantedEffect
  for _, set in ipairs(ge.statSets or {{}}) do
    local ok, stats = pcall(calcLib.buildSkillInstanceStats, gem, ge, set, false)
    if ok and stats and stats["{stat}"] then total = math.max(total, stats["{stat}"]) end
  end
end
return _poe2lab_json({{ v = total }})""")
    return float(v.get("v") or 0)


@dataclass
class Dummy:
    id: str
    x: float
    y: float
    kind: str = "normal"
    r: float = DUMMY_RADIUS  # metres: how wide it is


CRYSTAL = Dummy("_crystal", 0.0, 0.0)  # what a projectile's hit on an ice crystal is counted against


def _dist(ax, ay, bx, by) -> float:
    return math.hypot(ax - bx, ay - by)


def _along(px, py, ang, x, y) -> tuple[float, float]:
    """(how far along a ray from (px, py) at angle ang the point is, how far off the ray)."""
    dx, dy = math.cos(ang), math.sin(ang)
    t = (x - px) * dx + (y - py) * dy
    return t, abs(-(x - px) * dy + (y - py) * dx)


def _ray_hits(px, py, ang, dummies: list[Dummy], pierce: int, reach: float) -> list[str]:
    """The dummies a projectile from (px, py) at angle ang hits: the first and as many after it as it pierces."""
    on = sorted(((t, d.id) for d in dummies for t, off in [_along(px, py, ang, d.x, d.y)]
                 if 0 < t <= reach and off <= d.r), key=lambda x: x[0])
    return [i for _, i in on[:1 + max(pierce, 0)]]


def hits_per_use(skill: dict, place: dict, dummies: list[Dummy], mirrors: list[tuple[float, float]],
                 mirror_share: float = 1.0, origin=(0., 0.)) -> dict[str, float]:
    """How many times one use of the skill hits each dummy: an area at its target point, or its projectiles flying
    from the character towards it (a fan when there are several, back again when they return), and the copies the
    mirrors it passes make. mirror_share: the part of the uses that find a mirror there (mirrors appear at a rate)."""
    tx, ty = place.get("x", 0.0), place.get("y", 0.0)
    hits = {d.id: 0.0 for d in dummies}
    if not skill["projectile"]:
        r = skill["radius"] or skill["radius2"] or 1.0
        for d in dummies:
            if _dist(d.x, d.y, tx, ty) <= r + d.r:
                hits[d.id] += 1
        if skill.get("splash"):  # a strike's splash: the dummies around the ones it hits
            struck = [d for d in dummies if hits[d.id]]
            for d in dummies:
                if not hits[d.id] and any(_dist(d.x, d.y, o.x, o.y) <= SPLASH_RADIUS + d.r for o in struck):
                    hits[d.id] += 1
        if skill.get("aftershock"):  # a slam's aftershocks: its hits again where it landed
            hits = {i: n * (1 + skill["aftershock"]) for i, n in hits.items()}
        return hits
    base = math.atan2(ty - origin[1], tx - origin[0])
    n = skill["projectiles"]
    passes = 2 if skill["returns"] else 1
    for k in range(n):
        ang = base + (k - (n - 1) / 2) * FAN_STEP
        seen = set()
        for i in _ray_hits(*origin, ang, dummies, skill["pierce"], PROJECTILE_RANGE):
            seen.add(i)
        for i in seen:  # only one projectile of a use hits a dummy (the game's rule), each pass
            hits[i] = max(hits[i], passes)
        # mirrors this projectile passes: each makes a nova of copies around itself
        for mx, my in mirrors:
            t, off = _along(*origin, ang, mx, my)
            if 0 < t <= PROJECTILE_RANGE and off <= MIRROR_TOUCH:
                for c in range(MIRROR_COPIES):
                    cang = ang + 2 * math.pi * c / MIRROR_COPIES
                    for i in _ray_hits(mx, my, cang, dummies, skill["pierce"], PROJECTILE_RANGE):
                        hits[i] += passes * mirror_share / n  # the copies of one use, shared by its projectiles
    return hits


def rotation(by_id, places):
    """Manual actions share a clock. Passive and triggered effects keep their own rates."""
    active = {i: p for i, p in places.items() if p.get("mode") in ("spam", "interval", "cooldown", "charges", "generator")
              and by_id[i].get("speed") and not by_id[i].get("triggered")}
    for p in active.values():
        p["_casts"] = set()
        p["_wait"] = dict(mana=0, charges=0, recovery=0, reload=0)
    events, ready, ammo, charges, bursts = [], {}, {}, {}, {}
    pool = next((by_id[i]["pool"] for i in active if by_id[i].get("pool") is not None), None)
    mana = max(0, pool or 0)
    regen = max((by_id[i].get("regen", 0) for i in active), default=0)
    busy = 0
    for step in range(round(SIM_TIME / SIM_TICK)):
        now = step * SIM_TICK
        if step and pool is not None:
            mana = max(0, min(pool, mana + regen * SIM_TICK))
        if now + 1e-8 < busy:
            continue
        for i in sorted(active, key=lambda x: (active[x]["mode"] in ("spam", "generator"), ready.get(x, 0))):
            p, s = active[i], by_id[i]
            if ready.get(i, 0) > now:
                p["_wait"]["recovery"] += SIM_TICK
                continue
            rate = s.get("fireRate") or s.get("actionRate") or s["speed"]
            share = float(p.get("share", 100)) / 100 if p["mode"] == "spam" else 1
            if share <= 0 or rate <= 0:
                continue
            if p["mode"] == "charges" and not bursts.get(i):
                if p.get("generator") not in active or charges.get(i, 0) < max(1, s["charges"]):
                    p["_wait"]["charges"] += SIM_TICK
                    continue
                bursts[i] = max(1, round(s["burst"]))
                charges[i] = 0
            clip = s.get("clip", 0)
            if clip and ammo.get(i, clip) < 1:
                ammo[i] += clip
                if s["reload"] > 0:
                    busy = now + s["reload"]
                    p["_wait"]["reload"] += min(SIM_TIME, busy) - now
                    events.append([step, i, "reload", round(mana)])
                    break
            cost = max(0, s.get("mana", 0))
            if pool is not None and mana < cost:
                p["_wait"]["mana"] += SIM_TICK
                continue
            if pool is not None:
                mana -= cost
            if clip:
                ammo[i] = ammo.get(i, clip) - 1
            if bursts.get(i):
                bursts[i] -= 1
            for j, other in active.items():
                if other.get("generator") == i:
                    gain = other.get("gain") or s.get("gains", {}).get(by_id[j].get("consumes"), 0)
                    charges[j] = charges.get(j, 0) + float(gain)
            busy = now + 1 / rate
            interval = float(p.get("interval") or 1) if p["mode"] == "interval" else 0
            ready[i] = now + max(interval, s["cooldown"], 1 / (rate * share)) - 1e-8
            p["_casts"].add(step)
            events.append([step, i, "cast", round(mana) if pool is not None else None])
            break
    return events


def uses_per_second(skill: dict, place: dict) -> float:
    """How often the skill hits: spammed for a share of the time, on its cooldown, every N seconds, at a rate of its
    own (a trigger), or all the time while it stands (a storm, a ground effect: PoB's rate)."""
    if "_casts" in place:
        return sum(t * SIM_TICK >= SIM_WARMUP for t in place["_casts"]) / (SIM_TIME - SIM_WARMUP)
    mode = place.get("mode", "spam")
    if mode == "sustain":  # a storm, a wall that keeps hitting while it stands: its own rate (PoB's)
        return skill["speed"]
    if mode == "cooldown":
        return 1 / skill["cooldown"] if skill["cooldown"] else skill["speed"]
    if mode == "interval":
        return 1 / max(float(place.get("interval") or 1), 0.05)
    if mode == "rate":
        return max(float(place.get("rate") or 0), 0.0)
    rate = skill["speed"] * max(min(float(place.get("share", 100)), 100), 0) / 100
    return min(rate, 1 / skill["cooldown"]) if skill["cooldown"] else rate


def calc(engine, scenario: dict, catalogue: list[dict] | None = None) -> dict:
    """The build's damage per second on the dummies of the scenario: per skill, per dummy and in all.
    scenario: {"level": enemy level, "dummies": [{"id", "x", "y", "kind"}], "skills": {skill id: {"on", "mode",
    "share", "interval", "rate", "x", "y", "split" (its hits shared by the dummies it reaches), "states": [STATES keys]}}, "curses": {skill id: {"on", "x", "y"}},
    "mirrors": [{"x", "y"}], "always": [STATES keys every dummy has]}."""
    catalogue = catalogue if catalogue is not None else skills(engine)
    by_id = {s["id"]: s for s in catalogue}
    dummies = []
    for d in scenario.get("dummies") or []:
        kind = d.get("kind") if d.get("kind") in KINDS else "normal"
        r = float(d.get("r") or KIND_RADIUS[kind])
        dummies.append(Dummy(str(d["id"]), float(d["x"]), float(d["y"]), kind, max(0.2, min(r, 10.0))))
    mirrors = [(float(m["x"]), float(m["y"])) for m in scenario.get("mirrors") or []]
    level = int(scenario.get("level") or 83)
    excluded = set(scenario.get("excluded") or [])
    places = {k: v for k, v in (scenario.get("skills") or {}).items() if k in by_id and by_id[k]["kind"] != "component" and k not in excluded and v.get("on", True)}
    curse_places = {k: v for k, v in (scenario.get("curses") or {}).items() if k in by_id}
    # mirrors: they appear at the Mirror of Refraction's rate; the uses that pass one share them
    mirror_skill = next((s for s in catalogue if s["kind"] == "mirror"), None)
    mirror_rate = 1 / mirror_skill["cooldown"] if mirror_skill and mirror_skill["cooldown"] else 0.0
    if mirror_skill and mirror_skill["id"] in excluded:
        mirror_skill, mirrors, mirror_rate = None, [], 0.0
    if mirror_skill and scenario.get("mirrorCopies"):  # what the player sees come out of one mirror
        mirror_skill = {**mirror_skill, "copies": max(1, min(int(scenario["mirrorCopies"]), 20))}

    places = {i: {k: v for k, v in p.items() if k != "_casts"} for i, p in places.items()}
    events = rotation(by_id, places) if scenario.get("rotation") else []
    # warcries: how often the build uses them - each explodes the pack's corpses (Warcaller's Bellow), and the
    # damage "for each (different) warcry used recently" counts them
    warcry_rate = sum(uses_per_second(by_id[i], p) for i, p in places.items() if by_id[i].get("warcry"))
    different = sum(1 for i, p in places.items() if by_id[i].get("warcry") and uses_per_second(by_id[i], p) > 0)
    recent = min(100, round(warcry_rate * WARCRY_RECENT))
    warcry_cfg = {"conditionUsedWarcryRecently": True, "multiplierWarcryUsedRecently": recent} if recent else {}
    per_different = per_different_warcry(engine) if different else 0.0

    # charges: a consumer's bursts and its generator's refills share the time (charge_cycle)
    cycles: dict[str, dict] = {}
    for i, p in places.items():
        g = p.get("generator")
        if p.get("mode") == "charges" and by_id[i].get("consumes") and g in by_id and g not in excluded:
            cycles[i] = charge_cycle(by_id[i], by_id[g], p.get("gain"))
            cycles[i]["generatorId"] = g
    fed = {c["generatorId"]: c for c in cycles.values()}

    def rate_of(s: dict, p: dict, seen: frozenset = frozenset()) -> float:
        if "_casts" in p:
            return uses_per_second(s, p)
        if p.get("mode") == "warcry":  # with each warcry, where there are corpses: a pack, not a lone boss
            return warcry_rate if len(dummies) > 1 else 0.0
        if p.get("mode") == "event" and s.get("event"):  # a unique sets it off: its event's rate
            return event_rate(s["id"], s["event"], seen | {s["id"]})
        if p.get("mode") == "trigger":  # set off by another skill (the canvas' arrow): its uses times "per"
            src = p.get("by")
            if src not in places or src in seen or s["id"] in seen:
                return 0.0
            return rate_of(by_id[src], places[src], seen | {s["id"]}) * float(p.get("per") or 1)
        if p.get("mode") == "charges" and p.get("generator") in excluded:
            return 0.0
        if s["id"] in cycles:
            return cycles[s["id"]]["consumer"]
        if p.get("mode") == "generator":  # refilling a consumer's charges: its share of the cycle
            return fed[s["id"]]["generator"] if s["id"] in fed else uses_per_second(s, p | {"mode": "spam"})
        return uses_per_second(s, p)
    def event_rate(sid: str, ev: dict, seen: frozenset) -> float:
        """How often an event happens: spells cast, crits, hits of the weapon (times the chance, per Strength)."""
        rows = [(by_id[i], p) for i, p in places.items() if i not in seen and by_id[i]["kind"] == "damage"
                and not by_id[i]["triggered"]]
        kind = ev["event"]
        if kind == "spell":
            return sum(rate_of(s, p, seen) for s, p in rows if "Spell" in s["types"])
        if kind == "crit":
            return sum(rate_of(s, p, seen) * s["crit"] / 100 for s, p in rows)
        if kind == "hit":  # "N% chance per 25 Strength": the chance times the Strength's steps
            steps = (rows[0][0]["str"] // ev["perStrength"]) if ev.get("perStrength") and rows else 1
            chance = min(1.0, ev.get("chance", 100) / 100 * steps)
            return sum(rate_of(s, p, seen) for s, p in rows if "Attack" in s["types"]) * chance
        return float(places[sid].get("rate") or 1)  # a kill, a step, a charge: the player's rate
    # attacks that spend a charge to crit (critCharge): the charges the build gains a second over the attacks spending
    # them; the player's own share (critShare, %) when set
    def gained(kind: str) -> float:
        return sum((by_id[i].get("gains") or {}).get(kind, 0) * rate_of(by_id[i], p) for i, p in places.items())
    spenders = {i: by_id[i]["critCharge"] for i, p in places.items() if by_id[i].get("critCharge")}
    crit_share = {}
    for kind in set(spenders.values()):
        attacks = sum(rate_of(by_id[i], places[i]) for i, k in spenders.items() if k == kind)
        for i, k in spenders.items():
            if k == kind:
                own = places[i].get("critShare")
                crit_share[i] = (max(0.0, min(float(own), 100.0)) / 100 if own not in (None, "")
                                 else min(1.0, gained(kind) / attacks) if attacks else 0.0)
    # a wall shattered by the character's own skills (a warcry, a slam, Shield Charge) deals its "more"
    shatters = any(s.get("warcry") or "Slam" in s["types"] or s["name"] == "Shield Charge"
                   for s in catalogue if s["id"] not in excluded)

    # each dummy's state: the ailments the skills put on it, the curses whose zone it is in
    states: dict[str, set] = {d.id: set(scenario.get("always") or []) for d in dummies}
    gear_states = {}  # what the uniques' lines add to each skill's states (shown with the result)
    cx, cy, auto = char_position(scenario, places, by_id)
    origin = (cx, cy)
    for sid, p in places.items():
        s = by_id[sid]
        put = set(p.get("states") or [])
        for r in s.get("gearRules") or []:
            if r["kind"] != "state" or (r.get("spells") and "Spell" not in s["types"]) or (r.get("attacks") and "Attack" not in s["types"]):
                continue
            when, often = r["when"], rate_of(s, p) * STATE_WINDOW * r.get("chance", 100) / 100
            if when == "always":
                for d in dummies:  # enemies in the Presence: every dummy
                    states[d.id] |= set(r["states"])
                gear_states.setdefault(sid, set()).update(r["states"])
            elif (when == "hit" and often >= 1) or (when == "crit" and often * s["crit"] / 100 >= 1) or when in put:
                put |= set(r["states"])
                gear_states.setdefault(sid, set()).update(r["states"])
        if not put:
            continue
        for i, n in hits_per_use(s, p, dummies, mirrors, origin=origin).items():
            if n:
                states[i] |= {x for x in put if x in STATES}
    # ignites that spread: the dummies near a burning one burn too
    rules = {r["line"]: r for sk in catalogue if sk["id"] not in excluded for r in sk.get("gearRules") or []}.values()
    spreads = [r for r in rules if r["kind"] == "spread" and r["ailment"] == "ignite"]
    if spreads:
        reach = max(r["radius"] for r in spreads)
        burning = [d for d in dummies if "ignite" in states[d.id]]
        for d in dummies:
            if any(_dist(d.x, d.y, o.x, o.y) <= reach + d.r for o in burning):
                states[d.id].add("ignite")
    # counts PoB keeps in its Configuration, worked out from the rates (Tailwind, Withered, Fragile Regrowth)
    stack_cfg: dict[str, float] = {}
    hit_rows = [(by_id[i], p) for i, p in places.items() if by_id[i]["kind"] == "damage" and not by_id[i].get("triggered")]
    crits = sum(rate_of(s, p) * s.get("crit", 0) / 100 for s, p in hit_rows) if any(
        r["kind"] == "stacks" for r in rules) else 0.0
    spells = sum(rate_of(s, p) for s, p in hit_rows if "Spell" in s["types"])
    for r in rules:
        if r["kind"] != "stacks":
            continue
        how = r["how"]
        n = (r["max"] if how in ("unhit", "forever") else
             r["max"] if how == "crit" and crits >= 1 else r["max"] * crits if how == "crit" else
             spells * r.get("chance", 100) / 100 * r.get("duration", 4) if how == "spellHit" else 0)
        stack_cfg[r["var"]] = max(stack_cfg.get(r["var"], 0), min(r["max"], round(n)))
    noncrits = sum(rate_of(s, p) * (1 - s.get("crit", 0) / 100) for s, p in hit_rows)
    crit_rate = sum(rate_of(s, p) * s.get("crit", 0) / 100 for s, p in hit_rows)
    power = sum((s.get("gains") or {}).get("Power", 0) * rate_of(s, p) for s, p in hit_rows)
    pack = len(dummies) > 1
    recent_cfg = {"conditionCritRecently": crit_rate * RECENT >= 1, "conditionNonCritRecently": noncrits * RECENT >= 1,
                  "conditionFrozenEnemyRecently": any("freeze" in states[d.id] for d in dummies),
                  "conditionGainedPowerChargeRecently": power * RECENT >= 1,
                  "conditionKilledRecently": pack,
                  "conditionKilledShockedLast3Seconds": pack and any("shock" in states[d.id] for d in dummies)}
    curses: dict[str, set] = {d.id: set() for d in dummies}
    states[CRYSTAL.id], curses[CRYSTAL.id] = set(), set()
    curse_gems = []
    for s in catalogue:
        if s["kind"] != "curse":
            continue
        curse_gems.append(s)
        p = curse_places.get(s["id"], {})
        if s["id"] in excluded or not p.get("on", True):
            continue
        ax, ay = origin if s["inAura"] else (float(p.get("x", 6)), float(p.get("y", 0)))
        r = s["radius"] or 2.0
        for d in dummies:
            if _dist(d.x, d.y, ax, ay) <= r + d.r:
                curses[d.id].add(s["id"])

    # where the character stands, how far each dummy is from it, and whether enough of them surround it
    far = {d.id: min(FAR, round(max(0.0, _dist(d.x, d.y, cx, cy) - d.r))) for d in dummies}
    far[CRYSTAL.id] = 0
    some = next(iter(catalogue), {})
    around = sum(1 for d in dummies if _dist(d.x, d.y, cx, cy) <= (some.get("surround") or 3.0) + d.r)
    surrounded = around >= (some.get("surroundMin") or 5)

    # PoB once per skill and dummy state (dummies alike share it)
    cache: dict[tuple, dict] = {}

    extra = tuple(scenario.get("mods") or ())  # a candidate's lines on the whole build (check_on_dummy)
    if per_different:
        extra += (f"{per_different * different:g}% increased Damage",)

    def damage(s: dict, d: Dummy, mods: tuple = ()) -> tuple[float, float]:
        # a unique's line for the enemies in the Presence: the dummies within it
        near = [r["mod"] for r in s.get("gearRules") or [] if r["kind"] == "presence"]
        # a unique's line PoB reads without its condition, given to the skills it holds for
        own = tuple(dict.fromkeys(r["mod"] for r in s.get("gearRules") or [] if r["kind"] == "rewrite"
                                  and (r["need"] != "form" or s.get("form")) and (r["need"] != "attack" or "Attack" in s["types"])))
        if own:
            mods = mods + own
        if near and _dist(d.x, d.y, cx, cy) <= (s.get("presence") or 0) + d.r:
            mods = mods + tuple(near)
        if s.get("shattered") and shatters:
            mods = mods + (f"{s['shattered']:g}% more Damage",)
        dist = far.get(d.id, 0)
        key = (s["id"], d.kind, tuple(sorted(states[d.id])), tuple(sorted(curses[d.id])), mods, dist)
        if key not in cache:
            # the build's Configuration, what the layout decides, then the canvas' own conditions for this skill
            cfg = {**(scenario.get("config") or {}), **recent_cfg,
                   **(places.get(":".join(s["id"].split(":")[:2]), {}).get("config") or {}),
                   "enemyLevel": level, **KINDS[d.kind], **warcry_cfg, **stack_cfg,
                   **{STATES[x]: True for x in states[d.id]},
                   "enemyDistance": dist * 10, **({"conditionAtCloseRange": True} if dist <= CLOSE_RANGE else {}),
                   **({"conditionSurrounded": True} if surrounded else {})}
            off = [(c["group"], c["index"]) for c in curse_gems if c["id"] not in curses[d.id]]
            if s.get("statSet"):  # a crystal's explosion: the skill's own stat set for it
                with engine.shown_stat_set(s["group"], s["name"], s["statSet"]):
                    engine.set_main_skill(s["group"], s["index"])
                    o = engine.what_if(config=cfg, disable_gems=_gem_pairs(engine, off), mods=list(extra + mods))
            else:
                engine.set_main_skill(s["group"], s["index"])
                o = engine.what_if(config=cfg, disable_gems=_gem_pairs(engine, off), mods=list(extra + mods))
            cache[key] = (use_hit(o), [(k, _num(o, k), _num(o, DOT_DURATIONS[k])) for k in DOT_KEYS if _num(o, k)])
        return cache[key]

    def dot_of(s: dict, d: Dummy, ups: float) -> float:
        """The skill's damage over time on the dummy, each kept up as long as the skill's uses renew it."""
        return dot_of_mods(s, d, ups, ())

    def dot_of_mods(s: dict, d: Dummy, ups: float, mods: tuple) -> float:
        return sum(v * (min(1.0, ups * dur) if dur else 1.0) for _, v, dur in damage(s, d, mods)[1])

    def ignite_of(s: dict, d: Dummy, ups: float) -> float:
        """The skill's ignite alone on a dummy (spread to it from one the skill hit)."""
        return sum(v * (min(1.0, ups * dur) if dur else 1.0) for k, v, dur in damage(s, d)[1] if k == "IgniteDPS")

    rows, per_dummy = [], {d.id: 0.0 for d in dummies}
    hit_rates = {d.id: 0. for d in dummies}
    # the projectile skills flown tick by tick (mirrors, piercing, returning); the rest by the layout alone
    flown = [(by_id[i], p) for i, p in places.items() if by_id[i]["kind"] == "damage" and by_id[i]["projectile"]
             and not by_id[i]["sustained"] and p.get("sim", True)]
    if flown:
        def at(s, d, n):
            # the lines PoB leaves out that hold at this point of the flight (beyond_pob), and the player's own crit
            mods = [f["line"] if f["when"] == "afterPierce" else _times(f["line"], n)
                    for f in s.get("flight") or [] if n]
            extra = float(places[s["id"]].get("critPerPierce") or 0)
            if extra and n:
                mods.append(f"{extra * n:g}% increased Critical Hit Chance")
            return damage(s, d, tuple(mods))[0]

        def hit_damage(s, d, pierced):
            n = min(pierced, MAX_PIERCE_STEPS)
            if n in PIERCE_POINTS:
                return at(s, d, n)
            lo = max(p for p in PIERCE_POINTS if p < n)
            hi = min(p for p in PIERCE_POINTS if p > n)
            a, b = at(s, d, lo), at(s, d, hi)
            return a + (b - a) * (n - lo) / (hi - lo)
        # the ice crystals the projectiles fly through: their skills used as set, broken by the projectiles
        crystal_skills = [(by_id[i], p) for i, p in places.items() if by_id[i].get("crystal")]

        def explode(s, d):
            return damage({**s, "id": s["id"] + ":x", "statSet": s["crystal"]["explosionSet"]}, d)[0]
        by_hand = scenario.get("mirrorPlace") == "fixed"
        run = simulate(flown, dummies, mirrors if by_hand else [], mirror_skill, hit_damage, crystal_skills, explode,
                       random_radius=0.0 if by_hand else MIRROR_SPREAD, origin=origin, record=scenario.get("_record", False))
        hit_rates.update({i: n / run["time"] for i, n in run["hitCounts"].items()})
        for s, p in crystal_skills:
            got, st = run["explosions"][s["id"]], run["crystalStats"][s["id"]]
            on = {i: round(v / run["time"]) for i, v in got.items() if v}
            for i, v in got.items():
                per_dummy[i] += v / run["time"]
            rows.append({"id": s["id"] + ":x", "name": s["name"], "explosions": True,
                         "uses": round(st["uses"] / run["time"], 3), "dps": round(sum(got.values()) / run["time"]),
                         "dummies": on, "hit": len(on),
                         "crystals": {"perUse": st["perUse"], "broken": round(st["broken"] / run["time"], 1),
                                      "alive": st["alive"], "life": round(s["crystal"]["life"])}})
        for s, p in flown:
            st, on, total = run["stats"][s["id"]], {}, 0.0
            for d in dummies:
                got = run["damage"][s["id"]][d.id]
                if not got:
                    continue
                v = got / run["time"] + dot_of(s, d, st["casts"] / run["time"])
                on[d.id] = round(v)
                total += v
                per_dummy[d.id] += v
            casts = st["casts"] or 1
            rows.append({"id": s["id"], "name": s["name"], "uses": round(st["casts"] / run["time"], 3), "dps": round(total),
                         "dummies": on, "hit": len(on), "sim": {"shattered": round(st["shattered"] / run["time"], 2),
                                                                "copiesPerCast": round(st["copies"] / casts, 1),
                                                                "hitsPerCast": round(st["hits"] / casts, 1),
                                                                # how far the pierces grow: what the per-pierce lines scale with
                                                                "avgPierced": round(st["pierced"] / st["hits"], 1) if st["hits"] else 0,
                                                                "maxPierced": st["maxPierced"],
                                                                "crystalsPierced": round(st["crystals"] / casts, 1),
                                                                "inAir": st.get("inAir", [])}})
    flown_ids = {s["id"] for s, _ in flown}
    if flown:
        flown_ids |= {i for i in places if by_id[i].get("crystal") and by_id[i]["crystal"].get("wall")}
    timed = run["replay"]["timed"] if flown else {}
    uses_through_mirrors = sum(uses_per_second(by_id[i], p) for i, p in places.items()
                               if by_id[i]["projectile"] and by_id[i]["kind"] == "damage" and i not in flown_ids)
    share = min(1.0, mirror_rate / uses_through_mirrors) if uses_through_mirrors and mirror_rate else (1.0 if not mirror_rate else 0.0)
    for sid, p in places.items():
        s = by_id[sid]
        if s["kind"] != "damage" or sid in flown_ids:
            continue
        ups = rate_of(s, p)
        timeline = [0.] * int(SIM_TIME)
        if scenario.get("_record"):
            timed[sid] = timeline
        hits = hits_per_use(s, p, dummies, mirrors, share if mirror_rate else 1.0, origin)
        if p.get("split"):  # one target a hit (a storm's strikes): its hits shared by the dummies in its area
            inside = sum(1 for n in hits.values() if n)
            hits = {i: n / inside for i, n in hits.items()} if inside else hits
        total, on = 0.0, {}
        # Approximation: a beam aimed at the same spot triggers one lodged bolt per impact.
        # A lightning hit without a beam or a detonator never qualifies.
        blasts = []
        if s.get("detonationSet") and scenario.get("rotation") and p.get("detonate", True):
            sources = sorted(t for j, source in places.items() if by_id[j].get("detonator")
                             and _dist(p.get("x", 9), p.get("y", 0), source.get("x", 9), source.get("y", 0))
                             <= max(0.5, s.get("radius") or 0) for t in source.get("_casts", ()))
            for cast in sorted(p.get("_casts", ())):
                trigger = next((t for t in sources if cast < t and (t-cast)*SIM_TICK <= s["duration"]), None)
                if trigger is not None:
                    blasts.append(trigger)
            events.extend([t, sid, "detonate", None] for t in blasts)
        # an ignite that spreads (Loreweave): the dummies around the ones hit burn too
        reach = max((r["radius"] for r in spreads), default=0)
        struck = [x for x in dummies if hits[x.id]]
        for d in dummies:
            n = hits[d.id]
            if n and scenario.get("_record") and p.get("_casts") and not crit_share.get(sid):
                direct = damage(s, d)[0] * n
                for tick in p["_casts"]:
                    timeline[int(tick * SIM_TICK)] += direct
            if not ups and not blasts:
                continue
            if not n:
                if reach and any(_dist(d.x, d.y, o.x, o.y) <= reach + d.r for o in struck):
                    v = ignite_of(s, d, ups)
                    if v:
                        on[d.id] = round(v)
                        total += v
                        per_dummy[d.id] += v
                continue
            hit_rates[d.id] += n * ups
            v = damage(s, d)[0] * n * ups + dot_of(s, d, ups) if ups else 0.
            if ups and crit_share.get(sid):  # the attacks a charge makes crit
                k = crit_share[sid]
                crit = {**s, "id": sid + ":crit"}
                v = (1 - k) * v + k * (damage(crit, d, (ALWAYS_CRIT,))[0] * n * ups + dot_of_mods(crit, d, ups, (ALWAYS_CRIT,)))
            if blasts:
                blast = damage({**s, "id": sid + ":blast", "statSet": s["detonationSet"]}, d)[0] * n
                for tick in blasts:
                    timeline[int(tick * SIM_TICK)] += blast
                    if tick * SIM_TICK >= SIM_WARMUP:
                        v += blast / (SIM_TIME - SIM_WARMUP)
            on[d.id] = round(v)
            total += v
            per_dummy[d.id] += v
        rows.append({"id": sid, "name": s["name"], "uses": round(ups, 3), "dps": round(total), "dummies": on,
                     "hit": sum(1 for n in hits.values() if n),
                     **({"critShare": round(crit_share[sid], 3), "critCharge": s["critCharge"]} if sid in crit_share else {}),
                     **({"cycle": {k: v for k, v in cycles[sid].items() if k != "generatorId"}} if sid in cycles else {}),
                     **({"feeds": next(c for c, v in cycles.items() if v["generatorId"] == sid)} if sid in fed else {})})
    rows.sort(key=lambda r: -r["dps"])
    crystal_spots_shown = {i: crystal_spots(by_id[i]["crystal"], float(p.get("x", 0)), float(p.get("y", 0)), origin=origin)
                           for i, p in places.items() if by_id[i].get("crystal")}
    for row in rows:
        if row["id"] in gear_states:
            row["gearStates"] = sorted(gear_states[row["id"]])
    replay = run["replay"] if flown else {"frames": [], "bins": [0.] * int(SIM_TIME)}
    if scenario.get("_record"):
        events.sort(key=lambda event: event[0])
        totals = {}
        for row in rows:
            sid = row["id"].removesuffix(":x")
            totals[sid] = totals.get(sid, 0) + row["dps"]
        series = {}
        bins = [0.] * int(SIM_TIME)
        baseline = 0.
        for sid, total in totals.items():
            samples = timed.get(sid, [0.] * len(bins))
            steady = sum(samples[int(SIM_WARMUP):]) / (SIM_TIME - SIM_WARMUP)
            # DoT and rate-only effects have no individual timestamps.
            constant = max(0., total - steady)
            baseline += constant
            values = [v + constant for v in samples]
            series[sid] = dict(bins=list(map(round, values)), baseline=round(constant))
            bins = [a + b for a, b in zip(bins, values)]
        replay.pop("timed", None)
        waits = {i: {k: round(v, 2) for k, v in p["_wait"].items() if v}
                 for i, p in places.items() if "_wait" in p}
        replay.update(events=events, tick=SIM_TICK, warmup=SIM_WARMUP, baseline=round(baseline),
                      bins=list(map(round, bins)), series=series, waits=waits)
    return {"total": round(sum(per_dummy.values())), "skills": rows,
            **({"replay": replay} if scenario.get("_record") else {}),
            "char": {"x": round(cx, 2), "y": round(cy, 2), "auto": auto}, "surrounded": surrounded, "around": around,
            "stacks": stack_cfg, "recent": {k: v for k, v in recent_cfg.items()}, "crystalSpots": crystal_spots_shown,
            "dummies": [{"id": d.id, "kind": d.kind, "hitsPerSecond": round(hit_rates[d.id], 2), "dps": round(per_dummy[d.id]), "states": sorted(states[d.id]),
                         "curses": sorted(curses[d.id])} for d in dummies],
            "best": round(max(per_dummy.values(), default=0)),
            # the layout's estimate of mirrors only for projectiles not flown (the flown ones count theirs)
            "mirrorShare": round(share, 2) if mirror_rate and uses_through_mirrors and mirrors else None}


def _gem_pairs(engine, groups: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """(socket group, active skill index) of a curse -> (socket group, gem index) to disable it."""
    out = []
    by_index = {g["index"]: g for g in engine.skill_groups()}
    for gi, ai in groups:
        g = by_index.get(gi)
        if not g:
            continue
        name = g["actives"][ai - 1]["name"] if ai - 1 < len(g["actives"]) else None
        gem = next((x for x in g["gems"] if x["name"] == name and not x["support"]), None)
        if gem:
            out.append((gi, gem["index"]))
    return out


# ---------- the projectiles flown tick by tick: mirrors, piercing, returning ----------
SIM_TIME = 20.0  # seconds of fight
SIM_WARMUP = 10.0  # the first seconds the mirrors' swarm grows in: the damage is counted after them
SIM_TICK = 1 / 30  # the game's server tick
BASE_SPEED = 4.0  # metres a second of a projectile before its speed modifiers (PoB does not know the skill's base)
MIRROR_LIMIT = 4  # "Limit 4 Mirrors of Refraction"
MAX_PROJECTILES = 4000  # a safety bound for a chain gone wild
MAX_PIERCE_STEPS = 100  # PoB's "pierces all"; a copy flying through a pack and back pierces 40-50 times
# the pierce counts PoB counts a hit at; between two of them the damage is drawn on a straight line (each pierce adds
# the same increased damage and crit chance: the line bends only where crit chance caps)
PIERCE_POINTS = (*range(0, 11), 12, 14, 16, 18, 20, 25, 30, 40, 50, 65, 80, 100)


def simulate(sim: list[tuple[dict, dict]], dummies: list[Dummy], spots: list[tuple[float, float]], mirror: dict | None,
             hit_damage, crystal_skills: list[tuple[dict, dict]] = (), explode=None,
             random_radius: float = 0.0, origin=(0., 0.), record=False) -> dict:
    """The projectile skills flown for SIM_TIME seconds, counted after SIM_WARMUP (the swarm grown). sim: (skill, its placement) pairs; spots: where mirrors
    appear (in turn, at the Mirror of Refraction's rate, up to its limit, each lasting its duration; the spots are
    all filled at the start - the fight is in its steady state); hit_damage(skill, dummy, pierced) -> one hit's
    damage. Each use fires its projectiles at its target point; a projectile pierces the dummies on its way as far as
    its pierce count lets it, shatters every live mirror it passes - the mirror copies it MIRROR_COPIES times all
    around, the copies keep its pierce count, live their own full time and can shatter other mirrors - and, when it
    returns, flies back to the character at the end of its flight, hitting again. A skill with a duration (Frostbolt:
    4 s) flies for its duration, PoB's; one without it for its range. {"damage": {skill id: {dummy id: total}}, "stats": {skill id:
    {"casts", "shattered", "copies", "hits"}}, "time"}. `random_radius`: the mirrors appear at random spots within it
    around the character (the game's way) instead of at `spots`; the same spots every run (a fixed seed).
    A projectile flies its range (no further than its duration lets it) and, when it returns, comes back to where it
    started: the character for a cast, the mirror for its copies."""
    interval = mirror["cooldown"] if mirror and mirror["cooldown"] else 0.0
    limit = (mirror or {}).get("limit") or MIRROR_LIMIT
    copies = max(1, int((mirror or {}).get("copies") or MIRROR_COPIES))
    lifetime = mirror["duration"] if mirror and mirror["duration"] else 8.0
    live: dict[int, float] = {}  # spot index -> when the mirror there disappears
    luck = random.Random(7)

    def random_spot():
        a, r = luck.uniform(0, 2 * math.pi), random_radius * math.sqrt(luck.random())
        return (origin[0] + r * math.cos(a), origin[1] + r * math.sin(a))
    if random_radius and interval:
        spots = [random_spot() for _ in range(limit)]
    if interval:
        for i in range(min(limit, len(spots))):
            live[i] = lifetime
    next_spot, next_mirror = (min(limit, len(spots)) % len(spots)) if spots else 0, interval
    damage = {s["id"]: {d.id: 0.0 for d in dummies} for s, _ in sim}
    stats = {s["id"]: {"casts": 0, "shattered": 0, "copies": 0, "hits": 0, "pierced": 0, "maxPierced": 0, "crystals": 0}
             for s, _ in sim}
    shots = []  # live projectiles
    next_cast = {s["id"]: 0.0 for s, _ in sim}
    by_id = {s["id"]: (s, p) for s, p in sim}
    # ice crystals: each use of their skills puts them (crystal_spots); a projectile flying through one pierces it and
    # hits it, a broken one explodes on the dummies around it (explode(skill, dummy) -> the hit)
    crystals: list[dict] = []
    crystal_by = {s["id"]: (s, p) for s, p in crystal_skills}
    next_crystal = {sid: 0.0 for sid in crystal_by}
    explosions = {sid: {d.id: 0.0 for d in dummies} for sid in crystal_by}
    cstats = {sid: {"uses": 0, "broken": 0, "alive": 0, "perUse": 0} for sid in crystal_by}
    serial = 0
    t = 0.0
    # Bounded visual samples. Accumulate every hit even when the display is saturated.
    hit_counts = {d.id: 0 for d in dummies}
    frames, timed = [], {}
    sampled = False
    while t < SIM_TIME:
        if record:
            frame = {"paths": [], "hits": [], "bursts": []}
            frames.append(frame)
            second = min(int(t + 1e-8), int(SIM_TIME) - 1)
        # mirrors: the old ones go, a new one appears at the next free spot at the mirrors' rate
        for i in [i for i, end in live.items() if end <= t]:
            del live[i]
        if interval and spots and t >= next_mirror:
            next_mirror += interval
            if len(live) < limit and random_radius:
                spots.append(random_spot())
                live[len(spots) - 1] = t + lifetime
            elif len(live) < limit:
                for k in range(len(spots)):
                    i = (next_spot + k) % len(spots)
                    if i not in live:
                        live[i] = t + lifetime
                        next_spot = (i + 1) % len(spots)
                        break
        # ice crystals: the old ones go, each skill puts new ones at its rate
        crystals = [c for c in crystals if c["end"] > t and c["life"] > 0]
        for sid, (s, p) in crystal_by.items():
            ups = uses_per_second(s, p)
            if (round(t / SIM_TICK) not in p["_casts"] if "_casts" in p else ups <= 0 or t < next_crystal[sid]):
                continue
            next_crystal[sid] = t + 1 / max(ups, 0.001)
            spec = s["crystal"]
            new = crystal_spots(spec, float(p.get("x", 0)), float(p.get("y", 0)), cstats[sid]["uses"], origin)
            cstats[sid]["uses"] += 1
            cstats[sid]["perUse"] = len(new)
            for x, y in new:
                serial += 1
                crystals.append({"id": f"c{serial}", "sid": sid, "x": x, "y": y, "life": spec["life"],
                                 "end": t + (spec["duration"] or 8.0)})
            if spec.get("limit"):  # Grim Pillars: the oldest go past the limit
                own = [c for c in crystals if c["sid"] == sid]
                drop = {c["id"] for c in own[:max(0, len(own) - spec["limit"])]}
                crystals = [c for c in crystals if c["id"] not in drop]
        for sid in cstats:
            cstats[sid]["alive"] = max(cstats[sid]["alive"], sum(1 for c in crystals if c["sid"] == sid))
        if record:
            frame["mirrors"] = [spots[i] for i in list(live)[:16]]
            frame["ice"] = [(round(c["x"], 2), round(c["y"], 2)) for c in crystals[:48] if c["life"] > 0]
            sampled |= len(live) > 16 or len(crystals) > 48
        # casts
        for sid, (s, p) in by_id.items():
            ups = uses_per_second(s, p)
            if (round(t / SIM_TICK) not in p["_casts"] if "_casts" in p else ups <= 0 or t < next_cast[sid]):
                continue
            next_cast[sid] = t + 1 / max(ups, 0.001)
            stats[sid]["casts"] += 1
            tx, ty = float(p.get("x", 0)), float(p.get("y", 0))
            base = math.atan2(ty - origin[1], tx - origin[0])
            speed = float(p.get("speed") or BASE_SPEED) * s.get("speedMod", 1.0)
            life = float(s.get("duration") or 0)
            reach = float(p.get("range") or PROJECTILE_RANGE)
            if life > 0:
                reach = min(reach, speed * life)
            for k in range(s["projectiles"]):
                ang = base + (k - (s["projectiles"] - 1) / 2) * FAN_STEP
                shots.append({"sid": sid, "x": origin[0], "y": origin[1], "ox": origin[0], "oy": origin[1], "a": ang, "v": speed, "left": reach,
                              "reach": reach, "pierced": 0, "back": False, "hit": set()})
        # flight
        alive = []
        for sh in shots:
            s, p = by_id[sh["sid"]]
            width = float(p.get("width", PROJECTILE_RADIUS))
            step = min(sh["v"] * SIM_TICK, sh["left"])
            x0, y0 = sh["x"], sh["y"]
            if sh["back"]:  # flying back to where it started (the character, or its mirror)
                sh["a"] = math.atan2(sh["oy"] - y0, sh["ox"] - x0)
            dx, dy = math.cos(sh["a"]), math.sin(sh["a"])
            # what lies on this tick's way, nearest first: dummies and live mirrors
            ahead = []
            for d in dummies:
                if d.id in sh["hit"]:
                    continue
                along, off = _along(x0, y0, sh["a"], d.x, d.y)
                if 0 <= along <= step and off <= d.r + width:
                    ahead.append((along, "d", d))
            for i in list(live):
                mx, my = spots[i]
                along, off = _along(x0, y0, sh["a"], mx, my)
                if 0 <= along <= step and off <= MIRROR_TOUCH:
                    ahead.append((along, "m", i))
            for c in crystals:
                if c["id"] in sh["hit"] or c["life"] <= 0:
                    continue
                along, off = _along(x0, y0, sh["a"], c["x"], c["y"])
                if 0 <= along <= step and off <= CRYSTAL_RADIUS + width:
                    ahead.append((along, "c", c))
            ahead.sort(key=lambda x: x[0])
            stopped = False
            for along, what, obj in ahead:
                if what == "c":
                    if obj["life"] <= 0:
                        continue
                    sh["hit"].add(obj["id"])
                    obj["life"] -= hit_damage(s, CRYSTAL, sh["pierced"])
                    stats[sh["sid"]]["crystals"] += 1
                    if obj["life"] <= 0 and explode:  # broken: it explodes on the dummies around it
                        cs, _ = crystal_by[obj["sid"]]
                        cstats[obj["sid"]]["broken"] += 1
                        reach_x = cs["crystal"]["explosionRadius"]
                        if record and len(frame["bursts"]) < 24:
                            frame["bursts"].append([obj["x"], obj["y"], reach_x, obj["sid"]])
                        for d in dummies:
                            if _dist(d.x, d.y, obj["x"], obj["y"]) <= reach_x + d.r:
                                if t >= SIM_WARMUP:
                                    hit_counts[d.id] += 1
                                amount = explode(cs, d)
                                explosions[obj["sid"]][d.id] += amount
                                if record:
                                    timed.setdefault(obj["sid"], [0.] * int(SIM_TIME))[second] += amount
                    if sh["pierced"] >= s["pierce"] and not sh["back"]:
                        stopped = True
                        break
                    if p.get("crystalPierce", True):
                        sh["pierced"] = min(sh["pierced"] + 1, MAX_PIERCE_STEPS)
                    continue
                if what == "d":
                    if t >= SIM_WARMUP:
                        hit_counts[obj.id] += 1
                    amount = hit_damage(s, obj, sh["pierced"])
                    damage[sh["sid"]][obj.id] += amount
                    if record:
                        timed.setdefault(sh["sid"], [0.] * int(SIM_TIME))[second] += amount
                        if len(frame["hits"]) < 48:
                            frame["hits"].append([obj.id, round(amount), sh["sid"]])
                        else:
                            sampled = True
                    st = stats[sh["sid"]]
                    st["hits"] += 1
                    st["pierced"] += sh["pierced"]
                    st["maxPierced"] = max(st["maxPierced"], sh["pierced"])
                    sh["hit"].add(obj.id)
                    if sh["pierced"] >= s["pierce"] and not sh["back"]:
                        stopped = True  # no pierce left: the projectile ends here
                        break
                    sh["pierced"] = min(sh["pierced"] + 1, MAX_PIERCE_STEPS)
                elif obj in live and len(shots) + len(alive) < MAX_PROJECTILES:
                    # one goes in, `copies` like it come out all around (one on its way), each living anew; passing
                    # the mirror is a pierce when the player says so
                    del live[obj]
                    mx, my = spots[obj]
                    stats[sh["sid"]]["shattered"] += 1
                    pierced = min(sh["pierced"] + (1 if p.get("mirrorPierce", True) else 0), MAX_PIERCE_STEPS)
                    for c in range(copies):
                        alive.append({**sh, "x": mx, "y": my, "ox": mx, "oy": my, "a": sh["a"] + 2 * math.pi * c / copies,
                                      "left": sh["reach"], "back": False, "hit": set(), "pierced": pierced})
                    stats[sh["sid"]]["copies"] += copies
                    stopped = True
                    break
            if record:
                if len(frame["paths"]) < 48:
                    length = along if stopped else step
                    frame["paths"].append([sh["sid"], round(x0, 2), round(y0, 2),
                                           round(x0 + dx * length, 2), round(y0 + dy * length, 2)])
                else:
                    sampled = True
            if stopped:
                continue
            sh["x"], sh["y"], sh["left"] = x0 + dx * step, y0 + dy * step, sh["left"] - step
            if sh["back"] and math.hypot(sh["x"] - sh["ox"], sh["y"] - sh["oy"]) <= 0.5:
                continue  # back where it started
            if sh["left"] <= 1e-6:
                if (s["returns"] or s.get("returnAfter") and sh["pierced"] >= s["returnAfter"]) and not sh["back"]:
                    sh["back"], sh["hit"] = True, set()
                    sh["left"] = math.hypot(sh["x"] - sh["ox"], sh["y"] - sh["oy"]) + 1
                else:
                    continue
            alive.append(sh)
        shots = alive
        t = (round(t / SIM_TICK) + 1) * SIM_TICK
        if t - SIM_TICK < SIM_WARMUP <= t:  # the swarm has grown: count from here
            damage = {sid: {d.id: 0.0 for d in dummies} for sid in damage}
            explosions = {sid: {d.id: 0.0 for d in dummies} for sid in explosions}
            for st in stats.values():
                st.update(casts=0, shattered=0, copies=0, hits=0, pierced=0, maxPierced=0, crystals=0)
            for st in cstats.values():
                st.update(uses=0, broken=0)
        # how many are in the air: the swarm the mirrors grow, second by second
        second = min(int(t), int(SIM_TIME) - 1)
        for sid in stats:
            n = sum(1 for sh in shots if sh["sid"] == sid)
            peaks = stats[sid].setdefault("inAir", [0] * int(SIM_TIME))
            peaks[second] = max(peaks[second], n)
    return {"damage": damage, "stats": stats, "time": SIM_TIME - SIM_WARMUP, "explosions": explosions,
            "crystalStats": cstats, "hitCounts": hit_counts, "replay": {"frames": frames, "timed": timed, "sampled": sampled}}


# ---------- the dummy as the build's damage: every analysis weighs the skills by their share of it ----------



def _preset(kind: str, n: int) -> list[dict]:
    """The dummy page's presets (dummy.js dmPreset): one at 9 m, or a pack as a sunflower around it."""
    if n == 1:
        return [{"id": "d1", "x": 9, "y": 0, "kind": kind}]
    out = []
    for i in range(n):
        a, r = i * 2.39996, 0.6 * math.sqrt(i + 0.5) * 1.15
        out.append({"id": f"d{i + 1}", "x": round(9 + r * math.cos(a), 2), "y": round(r * math.sin(a), 2), "kind": kind})
    return out


GRAPH_BLOCK = "ct:skillgraph"  # the constructor's skills canvas among the author's blocks


def _graph_skill(by_name: dict, group: str, skill: str | None, want_place: dict) -> dict | None:
    """The active skill an arrow's end names: its own name, else the group's first active skill the dummy has a
    place for (a damage skill), else its first one."""
    actives = group[3:].split("+") if group.startswith("sk:") else [group]
    if skill and skill in by_name:
        return by_name[skill]
    have = [by_name[a] for a in actives if a in by_name]
    return next((x for x in have if x["id"] in want_place), have[0] if have else None)


def apply_graph(scenario: dict, catalogue: list[dict], graph: dict | None) -> dict:
    """The scenario with the author's skills canvas on it (the constructor's arrows and conditions), what each one
    did listed under "graph":
    - a group's states: what its skills put on the dummies in their area; its conds: PoB Configuration of its skills;
    - "applies" A -> B: B's targets have A's states (B's area gets them);
    - "charges" A -> B: B used in bursts on the charges A gains (charge_cycle);
    - "triggers" A -> B: B goes off with each use of A ("per" times);
    - "buff" A -> B: B's calculation with the conditions A brings (PoB's Configuration) and its states;
    - "combo": a note, nothing to count."""
    if not graph:
        return scenario
    by_name = {}
    excluded = set(scenario.get("excluded") or [])
    for c in catalogue:
        if c["id"] in excluded and c["kind"] not in ("damage", "warcry"):
            continue
        by_name.setdefault(c["name"], c)
    out = {**scenario, "skills": {k: dict(v) for k, v in (scenario.get("skills") or {}).items()}}
    places, done = out["skills"], []

    def add(place: dict, key: str, values):
        place[key] = list(dict.fromkeys([*(place.get(key) or []), *values]))

    def configure(place: dict, conds):
        place["config"] = {**(place.get("config") or {}), **{c: True for c in conds}}

    for gid, n in (graph.get("nodes") or {}).items():
        for name in gid[3:].split("+"):
            sk = by_name.get(name)
            if not sk or sk["id"] in excluded or sk["id"] not in places:
                continue
            if n.get("states"):
                add(places[sk["id"]], "states", [x for x in n["states"] if x in STATES])
            if n.get("conds"):
                configure(places[sk["id"]], n["conds"])
            if n.get("states") or n.get("conds"):
                done.append({"kind": "node", "to": name, "states": n.get("states") or [], "conds": n.get("conds") or []})
    for e in graph.get("edges") or []:
        a = _graph_skill(by_name, e["from"], e.get("fromSkill"), places)
        b = _graph_skill(by_name, e["to"], e.get("toSkill"), places)
        if not a or not b or b["id"] not in places:
            continue
        pb, kind = places[b["id"]], e["kind"]
        if b["id"] in excluded or (a["id"] in excluded and kind not in ("charges", "triggers")):
            continue
        states = [x for x in e.get("states") or [] if x in STATES]
        if kind in ("applies", "buff") and states:
            add(pb, "states", states)
        if e.get("conds"):
            configure(pb, e["conds"])
        if kind == "charges" and b.get("consumes"):
            pb.update({"on": True, "mode": "charges", "generator": a["id"]})
            if a["id"] in places:
                places[a["id"]].update({"on": True, "mode": "generator"})
        elif kind == "triggers":
            pb.update({"on": True, "mode": "trigger", "by": a["id"], "per": float(e.get("per") or 1)})
        done.append({"kind": kind, "from": a["name"], "to": b["name"], "states": states, "conds": e.get("conds") or [],
                     "note": e.get("note") or ""})
    out["graph"] = done
    return out


def default_scenario(catalogue: list[dict]) -> dict:
    """The dummy page's new scenario (dummy.js dmDefault): a pack of 20, the strongest spammable skill spammed, the
    ones with a cooldown on it, the triggered ones once a second, curses at the pack, mirrors around the character."""
    dmg = [s for s in catalogue if s["kind"] in ("damage", "warcry")]

    def mode(s: dict) -> str:
        if s.get("corpses"):  # a corpse every warcry explodes
            return "warcry"
        # set off by something (a trigger, a warcry, a kill: PoB has no rate of its own for it): once a second; a
        # warcry with no cooldown (its cooldown bypassed by Endurance Charges): every few seconds, not spammed
        if s.get("event") and s["event"]["event"] in ("spell", "crit", "hit"):  # a unique sets it off: its event's rate
            return "event"
        if s["triggered"] or not s.get("speed"):
            return "rate"
        if s is spam_pick and generator:
            return "charges"
        if s is generator:
            return "generator"
        if s["sustained"]:
            return "sustain"
        if s["cooldown"]:
            return "cooldown"
        # a warcry with no damage of its own (its cooldown ignored): every few seconds; a damaging one is spammed
        return "interval" if s.get("kind") == "warcry" else "spam"
    spam_pick = generator = None
    spam = max((s for s in dmg if mode(s) == "spam" and not s["travel"]), key=lambda s: s["dps"], default=None)
    # the spammed skill spends charges: used in bursts, refilled by the skill that gains the most of them a use
    if spam and spam.get("consumes"):
        generator = max((s for s in dmg if s is not spam and not s["triggered"] and s.get("speed")
                         and (s.get("gains") or {}).get(spam["consumes"])),
                        key=lambda s: s["gains"][spam["consumes"]] * s["speed"], default=None)
        spam_pick = spam if generator else None
    sk = {s["id"]: {"on": True, "x": 9, "y": 0, "states": list(s.get("applies") or []), "split": bool(s["sustained"]),
                    "sim": True, "speed": 4,
                    "range": PROJECTILE_RANGE, "width": PROJECTILE_RADIUS, "critPerPierce": 0,
                    # a skill its shield's imbuing sets off: once per imbuing
                    "rate": round(1 / s["imbue"], 3) if s.get("imbue") else 1, "interval": 4,
                    "mode": mode(s), "share": 100 if s is spam else 0} for s in dmg}
    if generator:
        sk[spam["id"]]["generator"] = generator["id"]
    curses = {s["id"]: {"on": True, "x": 9, "y": 0} for s in catalogue if s["kind"] == "curse"}
    mirrors = [{"x": round(3 * math.cos(i * math.pi / 2), 2), "y": round(3 * math.sin(i * math.pi / 2), 2)}
               for i in range(4)] if any(s["kind"] == "mirror" for s in catalogue) else []
    return {"level": 83, "dummies": _preset("normal", 20), "skills": sk, "curses": curses, "mirrors": mirrors,
            "mirrorPlace": "random", "always": []}


def mix_of(engine, catalogue: list[dict], result: dict, config: dict) -> list[dict]:
    """The skills the dummy's result says the damage is: each measurable contribution with the
    dummy's damage of it, its share and coef - the dummy's damage over PoB's own of the skill (at `config`), so the
    mix sum(coef x PoB's damage) is the dummy's damage of them, and moves with everything PoB counts of each skill.
    A crystal's explosions count to their skill."""
    by_id = {s["id"]: s for s in catalogue}
    dps: dict[str, float] = {}
    for row in result.get("skills") or []:
        sid = row["id"].removesuffix(":x")
        if sid in by_id:
            dps[sid] = dps.get(sid, 0.0) + float(row["dps"] or 0)
    total = sum(dps.values())
    if total <= 0:
        return []
    out = []
    with engine.kept_main():
        for sid, v in sorted(dps.items(), key=lambda kv: -kv[1]):
            if v <= 0:
                break
            s = by_id[sid]
            engine.set_main_skill(s["group"], s["index"])
            own = _num(engine.what_if(config=config), "CombinedDPS")
            if own > 0:
                out.append({"name": s["name"], "group": s["group"], "index": s["index"], "dps": round(v),
                            "share": round(v / total, 4), "coef": v / own})
    return out


def mix_changed(old: list[dict] | None, new: list[dict], tolerance: float = 0.02) -> bool:
    """Whether the skills or their shares moved more than `tolerance` (a few points do not count everything anew)."""
    def values(rows):
        return {(x["name"], x.get("group"), x.get("index")): (x["share"], x.get("coef", 0)) for x in rows}
    a, b = values(old or []), values(new)
    return a.keys() != b.keys() or any(abs(a[k][0] - b[k][0]) > tolerance or
                                       not math.isclose(a[k][1], b[k][1], rel_tol=1e-5) for k in b)


def check_on_dummy(engine, scenario: dict, candidates: list[dict], statdesc_dir=None) -> dict:
    """Candidates (each {"label", "mods": [lines]}) put on the whole build and the dummy run with each: its total
    against the dummy's without them - mirrors, crystals, pierces and all, what the quick estimate leaves out."""
    with engine.kept_main():
        base = calc(engine, scenario, skills(engine, statdesc_dir))
        out = []
        for c in candidates:
            mods = tuple(c.get("mods") or ())
            got = calc(engine, scenario | {"mods": list(mods)}, skills(engine, statdesc_dir, mods))
            out.append({"label": c.get("label", ""), "mods": list(mods), "total": got["total"],
                        "pct": (got["total"] / base["total"] - 1) * 100 if base["total"] else 0.0})
    return {"base": base["total"], "candidates": sorted(out, key=lambda x: -x["pct"])}
