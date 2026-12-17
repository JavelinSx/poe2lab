import math
"""The dummy (poe2lab.analysis.dummy): which dummy a skill hits by its area or its projectiles' way, the mirrors'
copies, how often a skill is used."""
from poe2lab.analysis import dummy
from poe2lab.analysis.dummy import Dummy

AREA = {"projectile": False, "radius": 2.0, "radius2": 0, "projectiles": 1, "pierce": 0, "returns": False}
BOLT = {"projectile": True, "radius": 0, "radius2": 0, "projectiles": 1, "pierce": 0, "returns": False}
LINE = [Dummy("a", 4, 0), Dummy("b", 6, 0), Dummy("c", 6, 5)]


def test_an_area_hits_the_dummies_within_its_radius():
    hits = dummy.hits_per_use(AREA, {"x": 5, "y": 0}, LINE, [])
    assert hits == {"a": 1, "b": 1, "c": 0}


def test_a_projectile_stops_at_the_first_dummy_unless_it_pierces_and_comes_back_when_it_returns():
    assert dummy.hits_per_use(BOLT, {"x": 10, "y": 0}, LINE, []) == {"a": 1, "b": 0, "c": 0}
    pierce = dummy.hits_per_use(BOLT | {"pierce": 100, "returns": True}, {"x": 10, "y": 0}, LINE, [])
    assert pierce == {"a": 2, "b": 2, "c": 0}


def test_a_mirror_on_the_way_copies_the_projectile_all_around():
    # the dummy off the line is reached only by a copy from the mirror next to it
    hits = dummy.hits_per_use(BOLT | {"pierce": 100}, {"x": 10, "y": 0}, LINE, [(6, 0.3)])
    assert hits["c"] == 0  # no copy flies exactly at it (7 copies 51 degrees apart, the first along the way)
    hits = dummy.hits_per_use(BOLT | {"pierce": 100}, {"x": 10, "y": 0}, [Dummy("d", 9, 0)], [(6, 0.0)])
    assert hits["d"] == 2  # the projectile and its copy that flies on


def test_how_often_a_skill_is_used():
    s = {"speed": 2.0, "cooldown": 0.0}
    assert dummy.uses_per_second(s, {"mode": "spam", "share": 50}) == 1.0
    assert dummy.uses_per_second(s | {"cooldown": 4.0}, {"mode": "spam", "share": 100}) == 0.25
    assert dummy.uses_per_second(s, {"mode": "interval", "interval": 4}) == 0.25
    assert dummy.uses_per_second(s, {"mode": "rate", "rate": 3}) == 3.0
    assert dummy.uses_per_second(s, {"mode": "sustain"}) == 2.0


BOLT_SIM = BOLT | {"id": "fb", "pierce": 100, "returns": True, "speedMod": 1.0, "projectiles": 1,
                   "speed": 1.0, "cooldown": 1.0}
MIRROR = {"cooldown": 0.5, "duration": 8.0}


def test_flown_projectiles_pierce_return_and_hit_harder_after_a_pierce():
    seen = []
    run = dummy.simulate([(BOLT_SIM, {"mode": "cooldown", "x": 10, "y": 0, "speed": 20})], [Dummy("a", 4, 0), Dummy("b", 6, 0)],
                         [], None, lambda s, d, pierced: seen.append(pierced) or 1.0)
    st = run["stats"]["fb"]
    assert st["casts"] == 10 and st["shattered"] == 0
    assert 0 in seen and 1 in seen  # the first dummy unpierced, the next ones after a pierce
    assert run["damage"]["fb"]["a"] >= 19  # there and back, ten casts


def test_mirrors_copy_projectiles_and_the_copies_shatter_more_mirrors():
    args = ([(BOLT_SIM, {"mode": "cooldown", "x": 10, "y": 0, "speed": 20})], [Dummy("a", 9, 0)])
    plain = dummy.simulate(*args, [], MIRROR, lambda s, d, p: 1.0)
    chain = dummy.simulate(*args, [(3, 0), (3 + 6 * 0.62, 6 * 0.78), (0, 3), (-3, 0)], MIRROR, lambda s, d, p: 1.0)
    st = chain["stats"]["fb"]
    assert st["shattered"] > st["casts"]  # a copy found another mirror
    assert chain["damage"]["fb"]["a"] > plain["damage"]["fb"]["a"]


def test_what_pob_leaves_out_is_read_by_when_it_holds_in_the_flight():
    parses = lambda line: not line.startswith("Projectiles")  # noqa: E731  (PoB reads the rest without who it is about)
    got = dummy.flight_line("Projectiles deal 50% increased Damage with Hits for each time they have Pierced", parses)
    assert got == {"when": "perPierce", "line": "50% increased Damage with Hits", "kind": None}
    assert dummy.flight_line("20% more Projectile Damage after Piercing an Enemy", parses)["when"] == "afterPierce"
    assert dummy.flight_line("Attack Projectiles Return if they Pierced at least 3 times", parses) == {
        "when": "returns", "kind": "Attack", "after": 3}
    assert dummy.flight_line("Projectiles from Supported Skills Return to you", parses)["after"] == 0
    assert dummy.flight_line("Limit 4 Mirrors of Refraction", parses) is None


def test_each_skill_gets_its_own_gems_lines_and_its_weapon_sets_gear_the_quiver_grown_by_the_bow():
    from poe2lab.knowledge import Gap
    gaps = [Gap("item", "Drillneck (Weapon 2 Swap)", "x", "Projectiles have 38% increased Critical Hit chance for each "
                "time they have Pierced", True),
            Gap("item", "Drillneck (Weapon 2 Swap)", "y", "Attack Projectiles Return if they Pierced at least 3 times", True),
            Gap("skill", "Frostbolt (группа 3)", "s", "20% more Projectile Damage after Piercing an Enemy", True),
            Gap("skill", "Spell Cascade (группа 6)", "c", "Supported Skills Cascade to either side", True)]
    items = {"Weapon 1 Swap": {"type": "Bow", "explicit": [{"line": "292% increased bonuses gained from Equipped Quiver"}]},
             "Weapon 2 Swap": {"type": "Quiver"}}
    args = (gaps, {"index": 3}, "Frostbolt", [], items)
    on_two = dummy.beyond_pob(*args, 2, {"Spell", "Projectile"}, lambda line: True)
    assert [f["line"] for f in on_two["flight"]] == ["Projectiles have 149% increased Critical Hit chance",
                                                     "20% more Projectile Damage"]
    assert on_two["returnAfter"] == 0  # attacks' return, Frostbolt is a spell
    assert [f["line"] for f in dummy.beyond_pob(*args, 1, {"Spell", "Projectile"}, lambda line: True)["flight"]] == [
        "20% more Projectile Damage"]
    shot = dummy.beyond_pob(gaps, {"index": 11}, "Bow Shot", [], items, 2, {"Attack", "Projectile"}, lambda line: True)
    assert shot["returnAfter"] == 3 and not shot["notCounted"]


def test_a_mirror_lets_out_its_count_in_place_of_the_projectile_each_a_pierce_on(monkeypatch):
    monkeypatch.setattr(dummy, "SIM_WARMUP", 0.0)
    monkeypatch.setattr(dummy, "SIM_TIME", 1.0)
    seen = []
    bolt = BOLT_SIM | {"returns": False, "pierce": 100, "duration": 0}
    run = dummy.simulate([(bolt, {"mode": "cooldown", "x": 10, "y": 0, "speed": 20, "range": 12})], [Dummy("a", 6, 0)],
                         [(3, 0)], {"cooldown": 100.0, "duration": 100.0, "copies": 5, "limit": 1},
                         lambda s, d, pierced: seen.append(pierced) or 1.0)
    st = run["stats"]["fb"]
    assert st["shattered"] == 1 and st["copies"] == 5
    assert seen == [1]  # the original is gone; the copy on its way reaches the dummy a pierce on


def test_a_big_boss_is_hit_by_projectiles_passing_beside_it():
    line = dummy.Dummy("b", 9, 1.8, "pinnacle", 2.5)
    small = dummy.Dummy("b", 9, 1.8, "normal", 0.6)
    assert dummy.hits_per_use(BOLT, {"x": 10, "y": 0}, [line], [])["b"] == 1
    assert dummy.hits_per_use(BOLT, {"x": 10, "y": 0}, [small], [])["b"] == 0


def test_a_wall_along_its_fissures_and_cascades_and_pillars_around_you():
    wall = {"wall": 2.1, "alongFissure": True, "fissures": 1, "cascades": 1}
    spots = dummy.crystal_spots(wall, 10, 0)
    assert len(spots) == 3 * 2 * 4  # cascades either side, two fissures, a crystal every 0.7 m of 2.1 m
    assert min(x for x, _ in spots) >= dummy.WALL_FROM - 0.01  # from the character outwards
    across = dummy.crystal_spots({"wall": 2.1}, 10, 0)
    assert {x for x, _ in across} == {10.0} and len(across) == 4
    pillars = dummy.crystal_spots({"pillars": 9, "spread": 4.0}, 10, 0)
    assert len(pillars) == 9 and all(math.hypot(x, y) <= 4.0 + 1e-6 for x, y in pillars)


def test_a_projectile_through_crystals_pierces_them_and_breaks_them_into_explosions(monkeypatch):
    monkeypatch.setattr(dummy, "SIM_WARMUP", 0.0)
    monkeypatch.setattr(dummy, "SIM_TIME", 1.0)
    seen = []
    bolt = BOLT_SIM | {"returns": False, "pierce": 100, "duration": 0}
    wall = {"id": "fw", "projectile": False, "speed": 0, "cooldown": 100.0,
            "crystal": {"wall": 1.4, "alongFissure": True, "life": 1.0, "explosionRadius": 1.0, "duration": 10.0}}
    run = dummy.simulate([(bolt, {"mode": "cooldown", "x": 10, "y": 0, "speed": 20, "range": 12})], [Dummy("a", 6, 0)],
                         [], None, lambda s, d, pierced: seen.append((d.id, pierced)) or 2.0,
                         [(wall, {"mode": "cooldown", "x": 10, "y": 0})], lambda s, d: 5.0)
    assert ("a", 3) in seen  # three crystals on the way: three pierces before the dummy
    assert run["crystalStats"]["fw"]["broken"] == 3 and run["explosions"]["fw"]["a"] == 0  # 1 m: too far from it


def test_shares_that_moved_a_little_count_nothing_anew():
    old = [{"name": "Frostbolt", "share": 0.92}, {"name": "Frost Wall", "share": 0.08}]
    assert not dummy.mix_changed(old, [{"name": "Frostbolt", "share": 0.93}, {"name": "Frost Wall", "share": 0.07}])
    assert dummy.mix_changed(old, [{"name": "Frostbolt", "share": 0.80}, {"name": "Frost Wall", "share": 0.20}])
    assert dummy.mix_changed(old, [{"name": "Frostbolt", "share": 1.0}])
    assert dummy.mix_changed(None, old)


def test_the_default_dummy_spams_the_strongest_and_uses_the_rest_as_they_go():
    skill = {"kind": "damage", "cooldown": 0, "triggered": False, "travel": False, "sustained": False, "speed": 1, "types": []}
    cat = [skill | {"id": "1:1", "dps": 5}, skill | {"id": "2:1", "dps": 9}, skill | {"id": "3:1", "cooldown": 2, "dps": 9},
           skill | {"id": "6:1", "dps": 0, "kind": "warcry", "types": ["Warcry"]}, skill | {"id": "7:1", "dps": 70, "speed": 0},
           skill | {"id": "8:1", "dps": 1, "types": ["Warcry"], "applies": ["bleed"]}, skill | {"id": "9:1", "dps": 1, "corpses": True},
           {"id": "4:1", "kind": "curse"}, {"id": "5:1", "kind": "mirror"}]
    sc = dummy.default_scenario(cat)
    assert sc["skills"]["2:1"]["share"] == 100 and sc["skills"]["1:1"]["share"] == 0
    assert sc["skills"]["3:1"]["mode"] == "cooldown" and "4:1" in sc["curses"]
    # a warcry its charges let go off cooldown: every few seconds; a skill PoB has no rate for (on kill): a rate
    assert sc["skills"]["6:1"]["mode"] == "interval" and sc["skills"]["7:1"]["mode"] == "rate"
    # a damaging warcry spammed (its share is the player's), its ailment on what it hits; the corpses with each warcry
    assert sc["skills"]["8:1"]["mode"] == "spam" and sc["skills"]["8:1"]["states"] == ["bleed"]
    assert sc["skills"]["9:1"]["mode"] == "warcry"
    assert len(sc["dummies"]) == 20 and len(sc["mirrors"]) == 4


def test_every_number_s_damage_is_the_dummy_s_mix():
    from poe2lab.profile import open_build
    e, _ = open_build("titan")
    groups = [(g["index"], i) for g in e.skill_groups() if g["enabled"] for i, a in enumerate(g["actives"], 1)
              if "AppliesCurse" not in a["types"]]
    own = {}
    for gi, ai in groups:
        e.set_main_skill(gi, ai)
        own[(gi, ai)] = e.what_if()["CombinedDPS"]
    (g1, a1), (g2, a2) = sorted((k for k in own if own[k] > 0), key=lambda k: -own[k])[:2]
    e.set_damage_mix([{"group": g1, "index": a1, "coef": 2.0}, {"group": g2, "index": a2, "coef": 0.5}])
    mixed = e.what_if()["CombinedDPS"]
    assert abs(mixed - (2.0 * own[(g1, a1)] + 0.5 * own[(g2, a2)])) < 1e-6 * max(1.0, mixed)
    with e.kept_main():
        e.set_main_skill(g2, a2)  # an analysis picks a skill: its own numbers
        assert abs(e.what_if()["CombinedDPS"] - own[(g2, a2)]) < 1e-6 * max(1.0, own[(g2, a2)])
    assert abs(e.what_if()["CombinedDPS"] - mixed) < 1e-6 * max(1.0, mixed)  # the mix again after it
    assert e.skill_damage() and abs(e.what_if()["CombinedDPS"] - mixed) < 1e-6 * max(1.0, mixed)


def test_warcries_count_their_corpses_and_their_uses(monkeypatch):
    """A corpse explosion with each warcry on a pack, none on a lone boss; the warcries' count in PoB's config."""
    seen = []

    class E:
        def set_main_skill(self, *a): pass
        def what_if(self, config=None, **k):
            seen.append(config)
            return {"TotalDPS": 100.0, "Speed": 1.0, "CombinedDPS": 100.0}
        def skill_groups(self): return []
    monkeypatch.setattr(dummy, "per_different_warcry", lambda e: 20.0)
    base = {"projectile": False, "radius": 3.0, "radius2": 0, "projectiles": 1, "pierce": 0, "returns": False,
            "kind": "damage", "speed": 1.0, "cooldown": 0, "sustained": False, "group": 1, "index": 1, "types": []}
    cat = [base | {"id": "1:1", "name": "Seismic Cry", "warcry": True},
           base | {"id": "2:1", "name": "Infernal Cry", "kind": "warcry", "warcry": True},
           base | {"id": "3:1", "name": "On Kill Monster Explosion", "corpses": True}]
    pack = [{"id": f"d{i}", "x": 9 + i * 0.3, "y": 0} for i in range(5)]
    sc = {"dummies": pack, "skills": {"1:1": {"mode": "spam", "share": 100, "x": 9, "y": 0},
                                      "2:1": {"mode": "interval", "interval": 4, "x": 9, "y": 0},
                                      "3:1": {"mode": "warcry", "x": 9, "y": 0}}}
    r = dummy.calc(E(), sc, cat)
    rows = {x["name"]: x for x in r["skills"]}
    assert rows["On Kill Monster Explosion"]["uses"] == 1.25  # 1 Seismic + 0.25 Infernal a second
    assert seen[-1]["multiplierWarcryUsedRecently"] == 5 and seen[-1]["conditionUsedWarcryRecently"]
    alone = dummy.calc(E(), sc | {"dummies": pack[:1]}, cat)
    assert {x["name"]: x for x in alone["skills"]}["On Kill Monster Explosion"]["dps"] == 0  # no corpses by a lone boss


def test_charges_a_use_gains_read_from_its_lines():
    lines = ["25% Surpassing chance to gain a Power Charge when expending Combo with Supported Skills per Combo expended",
             "Supported Skills have 15% chance to grant an additional random Charge"]
    assert dummy.charge_gains(lines) == {"Power": round(0.25 * dummy.COMBO_EXPENDED * (1 + 0.15 / 3), 3)}
    assert dummy.charge_gains(["30% chance to gain an Endurance Charge when Heavily Stunning"]) == {"Endurance": 0.3}
    assert dummy.charge_gains(["Trigger Living Lightning"]) == {}


def test_a_charge_spender_strikes_in_bursts_its_generator_refills():
    flicker = {"consumes": "Power", "charges": 8, "burst": 17, "speed": 8.5}
    ice = {"gains": {"Power": 2.5}, "speed": 5.0}
    c = dummy.charge_cycle(flicker, ice)
    # 4 Ice Strikes (8 / 2.5, up) take 0.8 s, the 17 strikes 2 s
    assert c["refill"] == 4 and c["time"] == 2.8
    assert abs(c["consumer"] - 17 / 2.8) < 1e-9 and abs(c["generator"] - 4 / 2.8) < 1e-9
    assert dummy.charge_cycle(flicker, ice, gain=8)["refill"] == 1  # the player's own number


def test_a_weapon_that_spends_a_charge_to_crit_and_a_block_that_grants_one_are_read():
    assert dummy._CRIT_BY_CHARGE.match("Attacks consume an Endurance Charge to Critically Hit").group(1) == "Endurance"
    assert dummy._DAMAGE_LINE.search("Attacks consume an Endurance Charge to Critically Hit")
    assert dummy._GAIN_ON_BLOCK.search("igneous_shield_gain_endurance_charge_on_block = 1").group(1) == "endurance"
    assert dummy._IMBUES.search("Fully imbues Shield in 8 seconds").group(1) == "8"
    assert dummy._SHATTERED.match("140% more Damage if destroyed by your Skills").group(1) == "140"


def test_the_constructor_s_canvas_goes_on_the_dummy():
    cat = [{"id": "1:1", "name": "Lunar Assault", "consumes": None}, {"id": "2:1", "name": "Shred", "consumes": None},
           {"id": "2:2", "name": "Ice Fragments", "consumes": None}, {"id": "3:1", "name": "Ice Strike", "consumes": None},
           {"id": "4:1", "name": "Flicker Strike", "consumes": "Power"}, {"id": "5:1", "name": "Herald", "consumes": None}]
    places = {i: {"on": True, "mode": "spam", "states": []} for i in ("1:1", "2:1", "2:2", "3:1", "4:1")}
    graph = {"nodes": {"sk:Ice Strike": {"x": 0, "y": 0, "states": ["shock"], "conds": ["conditionOnslaught"]}},
             "edges": [{"from": "sk:Lunar Assault", "to": "sk:Shred+Ice Fragments", "kind": "applies", "states": ["freeze"]},
                       {"from": "sk:Ice Strike", "to": "sk:Flicker Strike", "kind": "charges"},
                       {"from": "sk:Shred+Ice Fragments", "to": "sk:Herald", "kind": "combo"},
                       {"from": "sk:Ice Strike", "to": "sk:Shred+Ice Fragments", "toSkill": "Ice Fragments",
                        "kind": "triggers", "per": 2},
                       {"from": "sk:Herald", "to": "sk:Lunar Assault", "kind": "buff", "conds": ["conditionUsedWarcryRecently"]}]}
    out = dummy.apply_graph({"skills": places}, cat, graph)
    sk = out["skills"]
    assert sk["2:1"]["states"] == ["freeze"]  # the group's first skill the dummy has a place for
    assert sk["3:1"]["states"] == ["shock"] and sk["3:1"]["config"] == {"conditionOnslaught": True}
    assert sk["4:1"]["mode"] == "charges" and sk["4:1"]["generator"] == "3:1" and sk["3:1"]["mode"] == "generator"
    assert sk["2:2"] == {"on": True, "mode": "trigger", "states": [], "by": "3:1", "per": 2.0}
    assert sk["1:1"]["config"] == {"conditionUsedWarcryRecently": True}
    assert places["2:1"]["states"] == []  # the scenario given is left as it was
    assert [g["kind"] for g in out["graph"]] == ["node", "applies", "charges", "triggers", "buff"]  # the combo's target has no place
    assert dummy.apply_graph({"skills": {}}, cat, None) == {"skills": {}}


def test_the_character_stands_beside_its_melee_target():
    by_id = {"1:1": {"kind": "damage", "types": ["Attack", "Melee"]}, "2:1": {"kind": "damage", "types": ["Spell"]}}
    melee = {"1:1": {"mode": "spam", "share": 100, "x": 9, "y": 0}, "2:1": {"mode": "spam", "share": 0, "x": 9, "y": 0}}
    assert dummy.char_position({}, melee, by_id) == (8.0, 0.0, True)
    spells = {"1:1": {"mode": "spam", "share": 0, "x": 9, "y": 0}, "2:1": {"mode": "spam", "share": 100, "x": 9, "y": 0}}
    assert dummy.char_position({}, spells, by_id) == (0.0, 0.0, True)
    assert dummy.char_position({"char": {"x": 3, "y": 1}}, melee, by_id) == (3.0, 1.0, False)  # the player's spot
    bursts = {"1:1": {"mode": "charges", "x": 0, "y": 6}}
    assert dummy.char_position({}, bursts, by_id) == (0.0, 5.0, True)


def test_replay_preserves_damage_and_uses_the_static_character_as_origin():
    targets = [Dummy("near", 5, 6), Dummy("off", 5, 0)]
    place = {"mode": "cooldown", "x": 10, "y": 6, "speed": 20}
    origin = (2, 6)
    assert dummy.hits_per_use(BOLT, place, targets, [], origin=origin) == {"near": 1, "off": 0}
    args = ([(BOLT_SIM, place)], targets, [], None, lambda s, d, p: 7)
    plain = dummy.simulate(*args, origin=origin)
    run = dummy.simulate(*args, origin=origin, record=True)
    assert not plain["replay"]["frames"]
    assert plain["damage"] == run["damage"]
    assert run["replay"]["frames"][0]["paths"][0][1:3] == [2, 6]
    assert run["hitCounts"]["off"] == 0 < run["hitCounts"]["near"]
    assert sum(run["replay"]["bins"][10:]) == run["damage"]["fb"]["near"] == 7 * run["hitCounts"]["near"]


def test_crystal_layout_translates_with_the_caster_and_target():
    wall = {"wall": 4}
    spots = dummy.crystal_spots(wall, 6, 0)
    assert dummy.crystal_spots(wall, 8, 4, origin=(2, 4)) == [(x + 2, y + 4) for x, y in spots]
