"""Per-build facts the user confirmed in game and corrections for mechanics PoB does not model.

Stored next to the build as builds/<name>.profile.json and applied by every command, so answers like
"Rage is always at maximum" or "mana is sustained" are given once, not per run."""
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .analysis.threats import MapProfile
from .engine import PobEngine, PobError
from .pobfiles import PROJECT_BUILDS, resolve_build

CORRECTION_BLOCK = "poe2lab corrections"
_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_RANGE = re.compile(r"(\d+(?:\.\d+)?) to (\d+(?:\.\d+)?)")


@dataclass
class Correction:
    mod: str  # full-strength mod line, e.g. "Gain 30% of Damage as Extra Fire Damage"
    source: str  # why PoB misses it
    uptime: float = 1.0  # share of combat time the effect is active; numbers in `mod` are scaled by it
    confirmed: bool = False  # uptime confirmed by the user

    @property
    def line(self) -> str:
        if self.uptime >= 1:
            return self.mod
        # PoB reads most lines with whole numbers only ("17.5% more Damage" is not a mod to it): a line written in
        # whole numbers stays in whole numbers
        whole = "." not in self.mod
        scale = lambda m: (str(int(float(m.group()) * self.uptime + 0.5)) if whole  # noqa: E731
                           else f"{float(m.group()) * self.uptime:g}")
        # "Adds 26 to 42 Physical Damage": both ends of the range; otherwise the mod's first number
        if _RANGE.search(self.mod):
            return _RANGE.sub(lambda m: f"{scale(_NUMBER.match(m.group(1)))} to {scale(_NUMBER.match(m.group(2)))}",
                              self.mod, count=1)
        return _NUMBER.sub(scale, self.mod, count=1)


@dataclass
class BuildProfile:
    group: int | None = None
    skill: int = 1
    skill_name: str | None = None  # the main skill's name (a character's gem groups are not the guide's)
    rage: int | None = None  # None = maximum
    mana_sustained: bool = False  # confirmed in game: the main skill can be spammed
    league: str | None = None
    target: str | None = None  # a build of the list the player follows (a guide at its end game)
    planner: dict | None = None  # a build from the game's planner format: the guide's source, levels and notes
    corrections: list[Correction] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    quests: dict = field(default_factory=dict)  # the campaign rewards the player took: PoB config key -> value
    # the skills the player bound to a weapon set in game: skill name -> 1 or 2 (the character's data loses it)
    weapon_sets: dict = field(default_factory=dict)
    # the build's damage as the dummy has it (poe2lab.analysis.dummy.mix_of): [{"name", "dps", "share", "coef"}]
    damage_mix: list = field(default_factory=list)
    # filled when applied
    correction_dps_pct: float = 0.0
    path: Path | None = None

    @classmethod
    def for_build(cls, build: Path) -> "BuildProfile":
        """Profile next to the build, or in the project's builds/ folder (for builds saved inside PoB)."""
        name = build.stem + ".profile.json"
        path = next((p for p in (build.with_name(name), PROJECT_BUILDS / name) if p.exists()), None)
        if path is None:
            return cls()
        raw = json.loads(path.read_text(encoding="utf-8"))
        main = raw.get("main_skill", {})
        return cls(
            group=main.get("group"), skill=main.get("skill", 1), skill_name=main.get("name"), rage=raw.get("rage"),
            mana_sustained=raw.get("mana_sustained", False), league=raw.get("league"), target=raw.get("target"),
            planner=raw.get("planner"),
            corrections=[Correction(**c) for c in raw.get("corrections", [])],
            notes=raw.get("notes", []), quests=raw.get("quests") or {}, weapon_sets=raw.get("weapon_sets") or {},
            damage_mix=raw.get("damage_mix") or [],
            path=path,
        )


def open_build(build: Path, group: int | None = None, skill: int | None = None,
               corrections: bool = True, profile_of: Path | None = None) -> tuple[PobEngine, BuildProfile]:
    """Load a build (PoB code .txt, PoB-saved .xml, or the name of a build saved in PoB) with its profile:
    main skill (arguments override the profile) and corrections applied. `profile_of`: the build whose profile to
    use - the player's own character of a build opens with the build's profile, its main skill found by name."""
    build = resolve_build(build)
    text = build.read_text(encoding="utf-8")
    profile = BuildProfile.for_build(profile_of or build)
    engine = PobEngine()
    if build.suffix.lower() == ".xml":
        engine.load_xml(text, build.stem)
    else:
        engine.load_code(text)
    apply_weapon_sets(engine, profile.weapon_sets)
    if group:
        engine.set_main_skill(group, skill or (profile.skill if group == profile.group else 1))
    elif profile_of is not None:
        # the character's own gem groups: the build's main skill where the character has it, else its own
        spots = [(g["index"], i + 1) for g in engine.socket_groups() for i, s in enumerate(g["skills"])
                 if profile.skill_name and s == profile.skill_name]
        if spots:
            engine.set_main_skill(*spots[0])
    elif profile.group:
        try:
            engine.set_main_skill(profile.group, profile.skill)
        except PobError:
            pass  # the build changed since the profile was written (gems moved): keep the build's own main skill
    apply_damage_mix(engine, profile.damage_mix)
    if profile.quests:
        # the rewards the player says they took, in place of what the build's file has
        known = {r["var"] for r in engine.quest_rewards()}
        engine.set_config_input({k: v for k, v in profile.quests.items() if k in known})
    if profile.path is None:
        # Nobody answered the Rage question for this build yet: assume what its author set in PoB, not the maximum.
        profile.rage = int(engine.config().get("multiplierRage") or 0)
    if corrections and profile.corrections:
        # the same enemy as the reports (the character's stage), not the build's saved one
        config = MapProfile.for_level(engine.info()["level"], rage=profile.rage).config()
        before = engine.what_if(config=config)["CombinedDPS"]
        engine.set_custom_mods(CORRECTION_BLOCK, [c.line for c in profile.corrections])
        after = engine.what_if(config=config)["CombinedDPS"]
        profile.correction_dps_pct = (after - before) / before * 100 if before else 0.0
    return engine, profile


def apply_weapon_sets(engine: PobEngine, weapon_sets: dict) -> list[int]:
    """Bind the groups of the skills the player named to their weapon set (a group the player socketed - not one an
    item grants, whose set is the item's). Returns the groups changed."""
    changed = []
    if not weapon_sets:
        return changed
    for g in engine.socket_groups():
        sets = {int(weapon_sets[s]) for s in g["skills"] if s in weapon_sets}
        if len(sets) == 1 and not g["fixedSet"] and g["weaponSet"] != (ws := sets.pop()):
            engine.set_group_weapon_set(g["index"], ws)
            changed.append(g["index"])
    return changed


def apply_damage_mix(engine: PobEngine, mix: list) -> list[dict]:
    """Every number's damage as the dummy has it (PobEngine.set_damage_mix): the mix's skills found by name in this
    engine's groups (a build's guide and its character have the same skills in other places). Returns the entries."""
    if not mix:
        engine.set_damage_mix(None)
        return []
    spots = {}
    for g in engine.skill_groups():
        if g["enabled"]:
            for i, a in enumerate(g["actives"], 1):
                spots.setdefault(a["name"], []).append((g["index"], i))
    entries, seen = [], set()
    for m in mix:
        options = spots.get(m["name"], [])
        if not options or not m.get("coef"):
            continue
        key = (m.get("group"), m.get("index"))
        if key not in options:
            key = next((pair for pair in options if pair not in seen), None)
        if key is None or key in seen:
            continue
        seen.add(key)
        entries.append({"group": key[0], "index": key[1], "coef": float(m["coef"]), "name": m["name"]})
    engine.set_damage_mix(entries or None)
    return entries


def describe(profile: BuildProfile, rage: bool = True) -> list[str]:
    """`rage` is False for builds that cannot gain Rage at all — the answer would only be noise there."""
    if not profile.path:
        out = ["профиль билда не найден — всё считается по данным PoB без поправок"]
        if rage:
            out.append(f"свирепость: {profile.rage or 0} — как выставлено в самом PoB-коде билда")
        return out
    lines = [f"профиль: {profile.path.name}"]
    if rage:
        lines.append("свирепость: максимум" if profile.rage is None else f"свирепость: {profile.rage}")
    if profile.mana_sustained:
        lines.append("мана: держится в игре (подтверждено) — проверки дефицита маны отключены")
    if profile.target:
        lines.append(f"цель билда: «{profile.target}» — ассистент сравнивает персонажа с ней")
    for c in profile.corrections:
        up = f", аптайм {c.uptime:.0%}" + ("" if c.confirmed else " — не подтверждён")
        lines.append(f"поправка: «{c.line}» ({c.source}{up})")
    if profile.corrections:
        lines.append(f"поправки меняют DPS на {profile.correction_dps_pct:+.1f}% (против моба 79 ур.)")
    lines += [f"заметка: {n}" for n in profile.notes]
    return lines
