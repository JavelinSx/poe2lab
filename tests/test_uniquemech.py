"""The uniques' lines PoB does not read, gone through for the dummy (poe2lab.analysis.uniquemech) and what the dummy
makes of them (poe2lab.analysis.dummy)."""
from poe2lab.analysis import dummy, uniquemech


def test_lines_are_read_for_the_dummy():
    c = uniquemech.classify
    assert c("Hits Break (30-50) Armour") == {"kind": "state", "states": ["armourBreak"], "when": "hit"}
    assert c("Inflict Lightning Exposure on Critical Hit") == {"kind": "state", "states": ["lightningExposure"], "when": "crit"}
    assert c("(15-25)% chance to Maim on Hit") == {"kind": "state", "states": ["maim"], "when": "hit", "chance": 25.0}
    assert c("Trigger Ember Fusillade Skill on casting a Spell") == {"kind": "trigger", "skill": "Ember Fusillade", "event": "spell"}
    assert c("Hits with this Weapon have 5% chance to Trigger Molten Shower per 25 Strength") == {
        "kind": "trigger", "skill": "Molten Shower", "event": "hit", "chance": 5.0, "perStrength": 25.0}
    assert c("25% chance to gain a Power Charge on Critical Hit") == {"kind": "charges", "charge": "Power", "chance": 25.0, "when": "crit"}
    assert c("Gain an additional Charge when you gain a Charge") == {"kind": "charges", "double": True}
    assert c("Slam Skills you use yourself cause an additional Aftershock") == {"kind": "repeat", "types": "Slam", "extra": 1}
    assert c("(20-40)% increased Damage with Hits against targets in your Presence")["mod"] == "40% increased Damage with Hits"
    assert c("When you kill a Rare monster, you gain its Modifiers for 60 seconds")["kind"] == "manual"
    assert c("Life Recovery from Flasks is instant")["kind"] == "defence"
    assert c("something nobody wrote yet")["kind"] == "unknown"


def skill(name, types, **kw):
    return {"name": name, "kind": "damage", "triggered": False, "crit": 40.0, "gains": {}, "gearRules": [], **kw}, set(types)


def test_a_skill_takes_what_its_uniques_give():
    rules = [uniquemech.classify(x) for x in ("25% chance to gain a Power Charge on Critical Hit",
                                              "Gain an additional Charge when you gain a Charge",
                                              "Slam Skills you use yourself cause an additional Aftershock",
                                              "Strikes deal Splash Damage")]
    s, types = skill("Earthquake", ["Attack", "Melee", "Slam"], gearRules=rules)
    dummy._gear_effects(s, types)
    assert s["gains"] == {"Power": 0.2} and s["aftershock"] == 1 and not s.get("splash")  # 25% x 40% crit, doubled
    s, types = skill("Mace Strike", ["Attack", "Melee", "MeleeSingleTarget"], gearRules=rules)
    dummy._gear_effects(s, types)
    assert s["splash"] and not s.get("aftershock")
    s, types = skill("Ember Fusillade", ["Spell"], triggered=True,
                     gearRules=[uniquemech.classify("Trigger Ember Fusillade Skill on casting a Spell")])
    dummy._gear_effects(s, types)
    assert s["event"] == {"event": "spell"} and s["gains"] == {}


def test_aftershocks_and_splash_hit_more():
    base = {"projectile": False, "radius": 1.0, "radius2": 0}
    ds = [dummy.Dummy("a", 9, 0, "normal", 0.6), dummy.Dummy("b", 10.8, 0, "normal", 0.6), dummy.Dummy("c", 14, 0, "normal", 0.6)]
    place = {"x": 9, "y": 0}
    assert dummy.hits_per_use(base, place, ds, []) == {"a": 1, "b": 0, "c": 0}
    assert dummy.hits_per_use(base | {"splash": True}, place, ds, []) == {"a": 1, "b": 1, "c": 0}  # b within the splash of a
    assert dummy.hits_per_use(base | {"aftershock": 1}, place, ds, []) == {"a": 2, "b": 0, "c": 0}


def test_every_unread_unique_line_has_a_kind():
    """The catalogue (data/unique_mechanics.json, made from PoB's data) leaves nothing unknown."""
    import json
    doc = json.loads(uniquemech.CATALOGUE.read_text(encoding="utf-8"))
    unknown = [(u["name"], x["line"]) for u in doc["uniques"] for x in u["unread"] if x["kind"] == "unknown"]
    assert unknown == []


def test_lines_the_dummy_works_out():
    c = uniquemech.classify
    assert c("Every second Slam Skill you use while Shapeshifted is Ancestrally Boosted") == {
        "kind": "rewrite", "mod": "Every second Slam Skill you use yourself is Ancestrally Boosted", "need": "form"}
    assert c("Gain Tailwind on Critical Hit, no more than once per second") == {
        "kind": "stacks", "var": "multiplierTailwind", "max": 10, "how": "crit"}
    assert c("Spells have a 25% chance to inflict Withered for 4 seconds on Hit")["duration"] == 4.0
    assert c("Ignites you inflict spread to other Enemies that stay within 1.5 metres for 1 second") == {
        "kind": "spread", "ailment": "ignite", "radius": 1.5}
