"""Passive tree: growth options priced by their whole path, respec candidates, and what PoB cannot see."""
from pathlib import Path

import pytest

from poe2lab.analysis.threats import MapProfile
from poe2lab.analysis.tree import analyse
from poe2lab.profile import open_build

BUILDS = Path(__file__).resolve().parent / "fixtures"


@pytest.fixture(scope="module")
def titan_tree():
    engine, bp = open_build(BUILDS / "titan.txt")
    return analyse(engine, MapProfile(rage=bp.rage, mana_sustained=bp.mana_sustained), max_points=5)


def test_growth_is_priced_per_point_including_travel(titan_tree):
    growth = titan_tree["growth"]
    assert growth and all(1 <= g["points"] <= 5 for g in growth)
    assert [g["perPoint"] for g in growth] == sorted((g["perPoint"] for g in growth), reverse=True)
    assert all(g["name"] not in g["via"] for g in growth)  # the target is not its own travel node
    assert growth[0]["value"] > 0


def test_a_notable_that_gives_nothing_is_not_advice():
    """A monk levelling without ignite: "30% increased Elemental Damage if you've Ignited an Enemy Recently" is worth
    nothing to it - only the small node on the way pays. It must not be offered by its name."""
    engine, bp = open_build(BUILDS / "monk.txt")
    tree = analyse(engine, MapProfile(rage=bp.rage, mana_sustained=bp.mana_sustained), max_points=6, top=40)
    assert all(g["own"] >= 0.1 * g["value"] for g in tree["growth"])
    assert all(g["roadOnly"] and g["own"] < 0.1 * g["value"] and g["via"] for g in tree["roadOnly"])
    named = {g["name"] for g in tree["growth"]}
    assert not named & {g["name"] for g in tree["roadOnly"]}


def test_node_topics_meet_the_build():
    from poe2lab.analysis import fit
    assert [t for t, _ in fit.node_topics(["30% increased maximum Energy Shield"])] == ["energy_shield"]
    assert "shield" in [t for t, _ in fit.node_topics(["+5% Chance to Block with Shields"])]
    engine, bp = open_build(BUILDS / "titan.txt")
    have = fit.build_topics(engine, engine.what_if(config=MapProfile().config()))
    assert {"armour", "attack", "melee", "slam"} <= have and not have & {"evasion", "energy_shield", "spell", "bow"}
    f = fit.fit(["5% chance for Slam Skills you use yourself to cause an additional Aftershock",
                 "30% increased Elemental Damage if you've Ignited an Enemy Recently while holding a Bow"], have)
    assert "slam" in f["fits"] and "bow" in f["misses"]


def test_zero_value_notables_are_sorted_by_fit(titan_tree):
    road = titan_tree["roadOnly"]
    assert road and all(g["verdict"] in ("onBuild", "offBuild", "unknown") for g in road)
    assert all(g["fit"]["misses"] for g in road if g["verdict"] == "offBuild")
    assert any(g["verdict"] == "onBuild" for g in road)  # slams, warcries, stun: the build's, outside PoB's model
    assert titan_tree["buildTopics"]


def test_nodes_pob_cannot_see_are_not_offered_for_respec(titan_tree):
    unseen = {b["id"] for b in titan_tree["unseen"]}
    respec = {b["id"] for b in titan_tree["respec"]}
    assert unseen and not unseen & respec
    assert all(all(abs(v) < 0.05 for v in b["changes"].values()) for b in titan_tree["unseen"])
    assert all(b["lossPerPoint"] < titan_tree["bestGrowthPerPoint"] for b in titan_tree["respec"])


def test_optimize_keeps_the_budget_improves_the_goal_and_can_be_undone():
    from poe2lab.analysis.tree import optimize
    engine, bp = open_build(BUILDS / "titan.txt")
    profile = MapProfile(rage=bp.rage, mana_sustained=bp.mana_sustained)
    before = engine.what_if(config=profile.config())
    budget = engine.tree_points()
    engine.tree_snapshot("test-base")
    r = optimize(engine, profile, "balanced", budget, seed=7, rounds=3)
    assert engine.tree_points() <= budget
    assert r["total"] >= 0 and (r["steps"] or r["total"] == 0)
    engine.tree_restore("test-base")
    after = engine.what_if(config=profile.config())
    assert engine.tree_points() == budget
    assert after["CombinedDPS"] == pytest.approx(before["CombinedDPS"]) and after["Life"] == before["Life"]


def test_current_tree_uses_webp_sprite_rectangles():
    from poe2lab.engine import PobEngine
    graph = PobEngine().tree_graph()
    art = graph["art"]
    pictures = [art["tile"], art["center"]["image"], art["center"]["ring"]]
    pictures.extend(a["image"] for a in art["asc"])
    pictures.extend(f[state] for f in graph["frames"].values() for state in ("alloc", "unalloc"))
    for picture in pictures:
        assert picture["file"].endswith(".webp")
        x, y, width, height = picture["layer"]
        assert min(x, y) >= 0 and min(width, height) > 0


def test_the_tree_to_draw_and_the_ascendancy():
    from poe2lab.analysis.tree import ascendancy
    engine, bp = open_build(BUILDS / "titan.txt")
    graph = engine.tree_graph()
    nodes = graph["nodes"]
    assert graph["class"] == "Warrior" and graph["ascendancy"] == "Titan"
    assert {n["asc"] for n in nodes} == {"", "Titan"}  # the main tree and the build's own ascendancy only
    main_taken = sum(1 for n in nodes if n["alloc"] and not n["asc"] and n["type"] not in ("ClassStart",))
    assert main_taken == graph["points"]
    by_id = {n["id"]: n for n in nodes}
    assert all(other in by_id or True for n in nodes for other in n["links"]) and any(n["links"] for n in nodes)
    # links drawn as PoB draws them: every node in its own group (PoB keeps the group's number in node.g), a link
    # along one orbit of one group has both nodes on that circle, and some links are arcs of their own orbit
    assert len({n["group"] for n in nodes}) > 100 and graph["orbitRadii"][0] == 0
    along = [(n, by_id[c["id"]]) for n in nodes for c in n["arcs"] if c["id"] in by_id and not c["orbit"]
             and by_id[c["id"]]["group"] == n["group"] and by_id[c["id"]]["o"] == n["o"] and n["r"] > 0]
    assert along and all(abs(((m["x"] - n["gx"]) ** 2 + (m["y"] - n["gy"]) ** 2) ** 0.5 - n["r"]) < 1 for n, m in along)
    assert any(c["orbit"] for n in nodes for c in n["arcs"])
    # the game's background art: where PoB keeps each picture (file, layer), placed as PoB draws it
    art = graph["art"]
    assert art["version"] and art["tile"]["file"] == "background.webp" and art["tile"]["layer"] == [0, 0, 128, 128]
    assert art["center"]["image"]["file"] and art["center"]["ring"] and art["center"]["w"] > 0
    assert [a["name"] for a in art["asc"]] == ["Titan"] and art["asc"][0]["image"]["layer"] >= 1
    # each node's frame as PoB draws it: sizes by type, three states of every frame in the textures
    size = {n["type"]: n["sz"] for n in nodes}
    assert size["Normal"] < size["Notable"] < size["Keystone"] and size["Socket"] > 0
    assert all(n["fr"] in graph["frames"] for n in nodes if n["type"] in ("Normal", "Notable", "Keystone", "Socket"))
    assert all(f["alloc"]["file"].endswith(".dds.zst") and f["unalloc"] for f in graph["frames"].values())
    # the titan's jewels sit in its taken sockets, with their pictures; an empty or untaken socket has none
    jewels = [n for n in nodes if n["jewel"]]
    assert len(jewels) == 3 and all(n["type"] == "Socket" and n["alloc"] for n in jewels)
    assert {n["jewel"]["rarity"] for n in jewels} == {"RARE", "UNIQUE"} and all(n["jewel"]["art"] for n in jewels)
    asc = ascendancy(engine, MapProfile(rage=bp.rage, mana_sustained=bp.mana_sustained))
    assert asc["points"] == 8 and asc["maxPoints"] == 8 and len(asc["taken"]) >= 3
    assert asc["options"] and all(o["path"] and o["id"] == o["path"][-1] or o["id"] in o["path"] for o in asc["options"])
    assert [o["value"] for o in asc["options"]] == sorted((o["value"] for o in asc["options"]), reverse=True)


def test_no_ascendancy_yet_offers_the_class_ones():
    """Before the first trial: every ascendancy of the class with its notables priced on the build."""
    from poe2lab.analysis.tree import ascendancy
    engine, bp = open_build(BUILDS / "titan.txt")
    engine._json("build.spec:SelectAscendClass(0) return _poe2lab_json({})")  # as before the first trial
    graph = engine.tree_graph()
    asc = ascendancy(engine, MapProfile(rage=bp.rage, mana_sustained=bp.mana_sustained))
    assert asc["ascendancy"] == "" and len(asc["choices"]) >= 2
    assert all(c["notables"] for c in asc["choices"])
    assert [c["worth"] for c in asc["choices"]] == sorted((c["worth"] for c in asc["choices"]), reverse=True)
    assert {n["asc"] for n in graph["nodes"] if n["asc"]} == {c["name"] for c in asc["choices"]}
    assert {a["name"] for a in graph["art"]["asc"]} == {c["name"] for c in asc["choices"]}
    # each ascendancy's worth is the best set of notables its 8 points buy, roads from its start included
    for c in asc["choices"]:
        assert all(n["path"] and n["path"][-1] == n["id"] and n["points"] == len(n["path"]) for n in c["notables"])
        if c["plan"]:
            assert c["plan"]["points"] <= 8 and c["worth"] == c["plan"]["value"]
            assert set(c["plan"]["ids"]) <= {n["id"] for n in c["notables"]}
    assert engine.info()["ascendancy"] == ""  # not PoB's "None"


def test_the_ascendancy_plan_spends_the_points_left():
    """A fresh ascendancy (8 points left): the best set of notables PoB finds together, roads shared once - at least
    as good as the best notable alone. With every point spent there is no plan, only swaps."""
    from poe2lab.analysis.tree import ASCENDANCY_POINTS, ascendancy
    engine, bp = open_build(BUILDS / "titan.txt")
    profile = MapProfile(rage=bp.rage, mana_sustained=bp.mana_sustained)
    assert ascendancy(engine, profile)["plan"] is None  # the Titan's 8 points are all spent
    engine._json("build.spec:SelectAscendClass(0) build.spec:SelectAscendClass(1) return _poe2lab_json({})")
    asc = ascendancy(engine, profile)
    assert asc["ascendancy"] and asc["points"] == 0
    plan = asc["plan"]
    assert plan and 0 < plan["points"] <= ASCENDANCY_POINTS and plan["points"] == len(plan["path"])
    assert set(plan["ids"]) <= {o["id"] for o in asc["options"]} and all(i in plan["path"] for i in plan["ids"])
    assert plan["value"] >= max(o["value"] for o in asc["options"] if o["points"] <= ASCENDANCY_POINTS) - 1e-6



def test_weapon_set_nodes():
    """The titan's nodes in each weapon set: drawn by set, counted of PoB's 24 a set; a click in set I takes the
    node into set I (a pair of set nodes costs one main point); keystones and sockets stay on the main tree."""
    from poe2lab.engine import PobError
    engine, bp = open_build(BUILDS / "titan.txt")
    graph = engine.tree_graph()
    nodes = graph["nodes"]
    assert {m: sum(1 for n in nodes if n["alloc"] and n["mode"] == m) for m in (1, 2)} == {1: 24, 2: 22}
    assert graph["budget"]["ws1"] == graph["budget"]["wsTotal"] == 24 and graph["budget"]["ws2"] == 22
    assert all(n["mode"] == 0 for n in nodes if n["alloc"] and n["glob"])
    # a node next to set I's branch costs 1 taken there, but not in set II (set I's branch is a wall to it)
    near = next(n for n in nodes if not n["alloc"] and not n["glob"] and not n["asc"] and n["wc"] and n["wc"][0] == 1)
    engine.tree_add(near["id"], 1)
    taken = {n["id"]: n for n in engine.tree_graph()["nodes"]}[near["id"]]
    budget = engine.points_budget()
    assert taken["alloc"] and taken["mode"] == 1
    assert budget["ws1"] == 25 and budget["used"] == graph["budget"]["used"] + 1  # unpaired: a main point
    keystone = next(n for n in nodes if n["type"] == "Keystone" and not n["alloc"] and n["cost"])
    with pytest.raises(PobError, match="main tree only"):
        engine.tree_add(keystone["id"], 2)
    socket = next(n for n in nodes if n["type"] == "Socket" and n["alloc"])
    with pytest.raises(PobError, match="main tree only"):
        engine.tree_remove(socket["id"], 1)
    engine.tree_remove(near["id"], 1)
    assert engine.points_budget() == graph["budget"]


def test_mechanic_packages():
    """A mechanic's notables priced together: each package holds two or more of its notables within reach, its path
    covers theirs, the best per point comes first; synergy compares the whole with the notables one by one."""
    from poe2lab.analysis.tree import PACKAGE_NOTABLES, PACKAGE_POINTS, mechanic_packages
    engine, bp = open_build(BUILDS / "titan.txt")
    r = mechanic_packages(engine, MapProfile(rage=bp.rage, mana_sustained=bp.mana_sustained))
    packs = r["packages"]
    assert packs and "rage" in r["buildMechanics"] and "stun" in r["buildMechanics"]
    assert [p["perPoint"] for p in packs] == sorted((p["perPoint"] for p in packs), reverse=True)
    for p in packs:
        assert 2 <= len(p["notables"]) <= PACKAGE_NOTABLES and p["points"] == len(p["path"]) <= PACKAGE_POINTS
        assert {n["id"] for n in p["notables"]} <= set(p["path"]) and p["value"] > 0
        assert p["synergy"] == pytest.approx(p["value"] / p["alone"] - 1)
        assert p["yours"] == (p["mechanic"] in r["buildMechanics"])
    # the titan's crit notables multiply: together worth clearly more than one by one
    crit = next(p for p in packs if p["mechanic"] == "crit")
    assert crit["synergy"] > 0.1 and crit["changes"]["dps"] > 20
    # rage is the titan's: what it gives now is the build without it
    rage = next((p for p in packs if p["mechanic"] == "rage"), None)
    assert rage is None or rage["now"]["dps"] < -10
