"""How the damage grows (poe2lab.analysis.scaling): PoB's hit breakdown read step by step, the build's kind."""
from poe2lab.analysis import scaling


def test_a_hit_read_from_pob_s_breakdown_step_by_step():
    bd = {"hand": "MainHand", "critChance": 98.76, "critMultiplier": 7.97, "critEffect": 7.88, "speed": 8.39,
          "averageHit": 243277.6, "hitChance": 100, "types": [
              {"type": "Physical", "base": "468.47 to 824.27", "inc": "x 3.09", "more": "x 1.3", "total": "1882 to 3311",
               "lines": ["Base damage:", "66 to 109 (damage from weapon)", "13 to 30 (added damage)",
                         "x 5.93 (base damage multiplier)", "= 468.5 to 824.3", "Hit damage:",
                         "x 0.763 (effective DPS modifier)", "Portion of total damage: 6%"]},
              {"type": "Fire", "base": "2825.09 to 4144.07", "inc": "x 6.44", "more": "x 1.875", "total": "34113 to 50040",
               "lines": ["37 to 72 (added damage)", "x 2.86 (base damage multiplier)",
                         "x 0.25 (75% converted to other damage types)",
                         "+ 1624 to 2375 (damage converted from other damage types)",
                         "+ 1175 to 1718 (damage gained from other damage types)", "x 1.500 (effective DPS modifier)",
                         "Portion of total damage: 94%"]},
              {"type": "Cold", "inc": False, "more": False, "lines": ["You can't deal Cold damage"]}]}
    f = scaling.formula(bd)
    fire, phys = f["types"]
    assert fire["type"] == "Fire" and fire["share"] == 94  # the biggest share first; a type with no hit left out
    assert fire["added"] == [37, 72] and fire["skillMult"] == 2.86 and fire["convertedAway"] == 75
    assert fire["convertedIn"] == [1624, 2375] and fire["gained"] == [1175, 1718] and fire["enemy"] == 1.5
    assert fire["base"] == [2825, 4144] and fire["inc"] == 6.44 and fire["more"] == 1.875 and fire["hit"] == [34113, 50040]
    assert phys["source"] == [66, 109] and phys["from"] == "weapon"
    assert f["critEffect"] == 7.88 and f["speed"] == 8.39
    assert scaling.formula(None) is None


def test_the_build_s_kind():
    assert scaling.kind_of({"CombinedDPS": 100, "DpsFromMinions": 1}, set()) == "minion"
    assert scaling.kind_of({"CombinedDPS": 100, "IgniteDPS": 60}, {"Attack"}) == "dot"
    assert scaling.kind_of({"CombinedDPS": 100, "IgniteDPS": 10}, {"Attack"}) == "attack"
    assert scaling.kind_of({"CombinedDPS": 100}, {"Spell"}) == "spell"
    assert scaling.element_of({"CombinedDPS": 100, "OffHand.FireHitAverage": 50}) == "fire"
