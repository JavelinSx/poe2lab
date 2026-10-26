"""Links picked for levelling (poe2lab.analysis.linkpick): what a skill's damage is, the links of a theme."""
from poe2lab.analysis import linkpick


def test_a_skill_s_theme_is_its_ailment_or_its_biggest_hit():
    assert linkpick.theme_of({"CombinedDPS": 100, "ColdHitAverage": 90, "FireHitAverage": 5}) == "cold"
    assert linkpick.theme_of({"CombinedDPS": 100, "MainHand.PhysicalHitAverage": 40, "BleedDPS": 60}) == "bleed"
    assert linkpick.theme_of({"CombinedDPS": 100, "MainHand.PhysicalHitAverage": 40, "BleedDPS": 20}) == "physical"
    assert linkpick.theme_of({"CombinedDPS": 50, "DpsFromMinions": 1}) == "minion"
    assert linkpick.theme_of({"CombinedDPS": 0, "ColdHitAverage": 9}) is None


def row(name, weapon, dps):
    return {"gem": {"name": name, "id": name}, "weapon": weapon, "base": weapon and f"{weapon} base", "level": 10,
            "supports": [], "supportIds": [], "dps": dps, "bare": dps}


def test_a_theme_takes_the_weapon_whose_skills_deal_most_spells_with_any():
    # the bow: 100 + 90/2 + 80/4 = 165; the mace: 120 + 80/2 = 160
    rows = [row("Bow A", "Bow", 100), row("Bow B", "Bow", 90), row("Mace A", "Two Hand Mace", 120),
            row("Spell", None, 80), row("Weak", "Bow", 10)]
    got = linkpick._package("cold", rows)
    assert got["weapon"]["type"] == "Bow" and [s["name"] for s in got["skills"]] == ["Bow A", "Bow B", "Spell"]
    lone = linkpick._package("fire", [row("Mace A", "Two Hand Mace", 150), row("Tiny", "Two Hand Mace", 20)])
    assert [s["name"] for s in lone["skills"]] == ["Mace A", "Tiny"]  # two always; a third only if it deals enough


def test_the_weapons_offered_are_those_the_level_wears_and_spells():
    bases = [{"name": "Crude Bow", "type": "Bow", "subType": "", "level": 1},
             {"name": "Long Bow", "type": "Bow", "subType": "", "level": 30},
             {"name": "Big Spear", "type": "Spear", "subType": "", "level": 50},
             {"name": "Gnarled Staff", "type": "Staff", "subType": "", "level": 1}]
    got = {o["type"]: o["base"] for o in linkpick.weapon_options({"level": 35, "bases": bases})}
    assert got == {"Bow": "Long Bow", "spell": "Gnarled Staff"}  # the spear is not worn yet at 35


def test_a_druid_s_form_is_its_skills_theme():
    assert linkpick.form_of({"types": ["Attack", "Bear", "Slam", "Travel"]}) == "bear"
    assert linkpick.form_of({"types": ["Attack", "Wyvern"]}) == "wyvern"
    assert linkpick.form_of({"types": ["Spell", "Cold"]}) is None


def test_guides_skills_of_the_class_merge_starters_and_overview_picks(monkeypatch):
    from poe2lab import starters
    monkeypatch.setattr(starters, "load", lambda: [
        {"class": "Monk", "ascendancies": ["Invoker"], "votes": 1, "source": "video", "title": "Monk video",
         "mainSkill": "Ice Strike", "skills": [{"name": "Ice Strike", "level": 1}, {"name": "Storm Wave", "level": 22}]},
        {"class": "Witch", "ascendancies": [], "votes": 1, "source": "video", "title": "Witch", "mainSkill": "Spark",
         "skills": [{"name": "Spark", "level": 1}]}])
    monkeypatch.setattr(starters, "_picks", lambda: [
        {"class": "Monk", "ascendancy": "Martial Artist", "leveling": ["Storm Wave"], "main": ["Whirling Assault"],
         "mainFrom": 41, "source": "Top 10"}])
    g = starters.guide_skills("Monk", "Martial Artist")
    assert set(g) == {"Ice Strike", "Storm Wave", "Whirling Assault"}
    assert g["Storm Wave"]["sources"] == ["Monk video", "Top 10"] and g["Storm Wave"]["ascendancy"]
    assert g["Whirling Assault"] == {"sources": ["Top 10"], "main": True, "from": 41, "ascendancy": True}
    assert g["Ice Strike"]["main"] and not g["Ice Strike"]["ascendancy"]
    assert linkpick._guide(g, "Spark") is None
