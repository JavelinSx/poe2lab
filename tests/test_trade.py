"""A replacement from the trade site: what to ask for, the listings as items PoB reads, prices, the site's limits,
and the whole search with the site stood in for (no network in tests)."""
import pytest
from fastapi.testclient import TestClient

from poe2lab.economy import trade
from poe2lab.economy.ninja import Price, PriceBook

H = {"X-Poe2lab": "1"}


def listing(mods, base="Bound Cuffs", price=(1, "divine"), implicit=(), rarity="Rare", **extra):
    return {"id": "x", "listing": {"price": {"type": "~price", "amount": price[0], "currency": price[1]},
                                   "whisper": "@seller Hi, I would like to buy your item", "account": {"name": "seller"}},
            "item": {"rarity": rarity, "name": "Grim Grip", "typeLine": base, "baseType": base, "ilvl": 81,
                     "implicitMods": [{"description": m} for m in implicit],
                     "explicitMods": [{"description": m, "hash": "stat.explicit.stat_1"} for m in mods], **extra}}


def test_markup_and_item_text():
    assert trade.plain("+29% to [Resistances|Cold Resistance]") == "+29% to Cold Resistance"
    assert trade.plain("Has 3 [Charm] Slots") == "Has 3 Charm Slots"
    item = listing(["+57 to [Armour]", "+82 to maximum Life"], base="Double Belt", implicit=["Has 3 [Charm] Slots"],
                   properties=[{"name": "[Quality]", "values": [["+20%", 1]]}], corrupted=True,
                   runeMods=["+10% to [Resistances|Fire Resistance]"])["item"]
    text = trade.item_text(item)
    assert text.startswith("Rarity: Rare\npoe2lab item\nDouble Belt\n")  # a rare's own name means nothing to PoB
    assert "Quality: 20" in text and "Item Level: 81" in text
    assert "Has 3 Charm Slots (implicit)" in text and "+10% to Fire Resistance (rune)" in text
    assert "+57 to Armour\n+82 to maximum Life" in text and text.endswith("Corrupted")
    assert trade.requirements({"requirements": [{"name": "Level", "values": [["44", 0]]},
                                                {"name": "[Strength|Str]", "values": [["52", 0]]}]}) == {"Level": 44, "Str": 52}


def test_prices_in_exalted_and_divine():
    book = PriceBook("L", {"chaos": Price(0.1, 5.0)}, 500.0)
    assert trade.price({"price": {"amount": 2, "currency": "divine"}}, book) == {
        "amount": 2.0, "currency": "divine", "ex": 1000.0, "div": 2.0}
    assert trade.price({"price": {"amount": 250, "currency": "exalted"}}, book)["div"] == 0.5
    assert trade.price({"price": {"amount": 3, "currency": "chaos"}}, book)["ex"] == pytest.approx(150.0)
    unknown = trade.price({"price": {"amount": 1, "currency": "mirror"}}, book)
    assert unknown["ex"] is None and unknown["amount"] == 1.0  # shown as asked
    assert trade.price({}, book) is None


def test_the_limiter_keeps_one_request_in_reserve_and_obeys_the_site():
    lim = trade.Limiter([(5, 10)])
    for t in (0.0, 1.0, 2.0, 3.0):
        assert lim.delay(t) == 0
        lim.taken(t)
    assert lim.delay(4.0) == pytest.approx(6.1)  # the fifth would use the last one: wait for the first to age out
    assert lim.delay(10.5) == 0
    headers = {"X-Rate-Limit-Ip": "5:10:60,15:60:300", "X-Rate-Limit-Ip-State": "1:10:0,14:60:0"}
    lim = trade.Limiter([])
    lim.update(headers, 100.0)
    assert lim.rules == [(5, 10), (15, 60)] and lim.blocked_until == 160.0  # other tools used the minute up
    lim.update({"X-Rate-Limit-Ip": "5:10:60", "X-Rate-Limit-Ip-State": "6:10:60"}, 200.0)
    assert lim.blocked_until == 260.0  # restricted: the site names the time


def test_queries_ask_for_the_key_mods_then_an_item_made_for_the_build():
    mods = [{"id": f"explicit.stat_{i}", "min": 10 * i, "line": f"+{i} to X", "type": "Prefix", "score": 10 - i,
             "must": i == 1, "worn": i < 3} for i in range(1, 9)]
    key, ideal = trade.queries(mods, "armour.gloves", 70, {"str": 150, "dex": 40, "int": 20})
    assert [f["id"] for f in key["body"]["query"]["stats"][0]["filters"]] == [m["id"] for m in mods[:4]]
    assert key["body"]["query"]["stats"][0]["type"] == "and" and key["body"]["sort"] == {"price": "asc"}
    for query in (key, ideal):
        for body in [query["body"], *(b for _, b in query["relaxed"])]:
            assert body["query"]["status"] == {"option": "securable"}
    reqs = key["body"]["query"]["filters"]["req_filters"]["filters"]
    assert reqs == {"lvl": {"max": 70}, "str": {"max": 150}, "dex": {"max": 40}, "int": {"max": 20}}
    # nothing has all four: 3 of them, then 2 - what must stay (a capped resistance) always required
    assert [n for n, _ in key["relaxed"]] == [3, 2]
    for n, body in key["relaxed"]:
        and_group, count_group = body["query"]["stats"]
        assert [f["id"] for f in and_group["filters"]] == ["explicit.stat_1"]
        assert count_group["value"] == {"min": n - 1} and len(count_group["filters"]) == 3
    assert ideal["relaxed"] == []
    assert trade.queries(mods, "armour.gloves", 70, status="online")[0]["body"]["query"]["status"] == {"option": "online"}
    assert trade.queries(mods, "armour.gloves", 70, status="available")[0]["body"]["query"]["status"] == {"option": "available"}
    and_group, count_group = ideal["body"]["query"]["stats"]
    assert [f["id"] for f in and_group["filters"]] == ["explicit.stat_1"]
    assert len(count_group["filters"]) == 7 and count_group["value"]["min"] == 4  # 5 of the best 8 in all
    assert trade.category("Staff", {"warstaff"}) == "weapon.warstaff" and trade.category("Gloves", ()) == "armour.gloves"


@pytest.fixture(scope="module")
def client():
    from poe2lab.web.server import app, session
    with TestClient(app) as c:
        yield c
    session.engine = None


def test_a_search_puts_the_finds_on_the_build(client, monkeypatch):
    from poe2lab.web.server import session
    client.post("/api/load", json={"name": "titan"}, headers=H)
    known = [{"entries": [{"id": f"explicit.stat_{h}"} for m in session.db().mods for h in m.trade_hashes]}]
    monkeypatch.setattr(trade, "trade_data", lambda lang, kind: known)
    monkeypatch.setattr(session, "prices", lambda: PriceBook("Test League", {}, 500.0))
    asked = []

    def search(league, body):
        asked.append((league, body))
        return {"id": f"q{len(asked)}", "total": 2, "result": ["a", "b"]}

    # the worn gloves' own mods and more on top: surely better; a bare one: surely worse
    worn = client.get("/api/item/Gloves").json()["text"].splitlines()
    count = next(int(l.split(":")[1]) for l in worn if l.startswith("Implicits:"))
    mods = [l for l in worn[worn.index(f"Implicits: {count}") + 1 + count:] if l and not l.startswith("{")]
    good = listing(mods + ["+150 to maximum Life", "+40% to Chaos Resistance"], price=(1, "divine"))
    poor = listing(["+5 to maximum Life"], price=(10, "exalted"))
    monkeypatch.setattr(trade, "search", search)
    monkeypatch.setattr(trade, "fetch", lambda query_id, ids: [good, poor])
    r = client.post("/api/trade/search", json={"slot": "Gloves", "mode": "balanced", "threshold": 5}, headers=H).json()
    assert r["league"] == "Test League" and [s["kind"] for s in r["searches"]] == ["key", "ideal"]
    assert all(league == "Test League" for league, _ in asked)
    key = r["searches"][0]
    assert key["url"].endswith("/q1") and len(key["mods"]) == 4
    best, worst = key["items"]
    assert best["better"] and best["score"] > 5 and best["price"]["ex"] == 500.0 and best["whisper"]
    assert not worst["better"] and worst["score"] < best["score"]
    assert "+150 to maximum Life" in best["explicit"]


def test_a_site_error_is_shown_not_raised(client, monkeypatch):
    from poe2lab.web.server import session
    client.post("/api/load", json={"name": "titan"}, headers=H)
    known = [{"entries": [{"id": f"explicit.stat_{h}"} for m in session.db().mods for h in m.trade_hashes]}]
    monkeypatch.setattr(trade, "trade_data", lambda lang, kind: known)
    monkeypatch.setattr(session, "prices", lambda: None)

    def busy(league, body):
        raise trade.TradeError("торговая площадка просит паузу: попробуй через 60 с")
    monkeypatch.setattr(trade, "search", busy)
    r = client.post("/api/trade/search", json={"slot": "Gloves"}, headers=H).json()
    assert all("паузу" in s["error"] and not s["items"] for s in r["searches"])
    assert client.post("/api/trade/search", json={"slot": "Gloves", "status": "any"}, headers=H).status_code == 400
    assert client.post("/api/trade/search", json={"slot": "Flask 1"}, headers=H).status_code == 400


def test_one_filter_per_stat(monkeypatch):
    """A hybrid mod's first line is often a plain mod's stat: the search asks for it once."""
    from poe2lab.data.moddb import Mod, ModDB
    def mod(mid, lines, hashes, group):
        return {"id": mid, "set": "Item", "type": "Prefix", "affix": "", "lines": lines, "level": 1, "group": group,
                "weightKey": ["default"], "weightVal": [1], "tags": [], "tradeHashes": hashes}
    db = ModDB({"mods": [mod("Ev1", ["+(20-30) to Evasion Rating"], ["1"], "Ev"),
                         mod("EvEs1", ["+(30-45) to Evasion Rating", "+(10-15) to maximum Energy Shield"], ["1", "2"],
                             "EvEs")], "bases": []})
    monkeypatch.setattr(trade, "trade_data", lambda lang, kind: [{"entries": [{"id": "explicit.stat_1"},
                                                                              {"id": "explicit.stat_2"}]}])
    plan = {"affixes": [{"template": ["+(20-30) to Evasion Rating"], "lines": ["+29 to Evasion Rating"], "score": 5,
                         "holds": [], "utility": False}],
            "candidates": [{"mod_id": "EvEs1", "lines": ["+45 to Evasion Rating", "+15 to maximum Energy Shield"],
                            "score": 9}]}
    mods = trade.pick_mods(db, plan, ["default"], 70)
    assert [m["id"] for m in mods] == ["explicit.stat_1"]
    # the worn roll sets the least a replacement must have; the hybrid's worth ranks it
    assert mods[0]["line"] == "+29 to Evasion Rating" and mods[0]["min"] >= 26 and mods[0]["score"] == 9


def test_fewer_key_mods_when_nothing_has_them_all(client, monkeypatch):
    """Nothing with all four key mods: the search asks for three of them, then two; the answer says how many."""
    from poe2lab.web.server import session
    client.post("/api/load", json={"name": "titan"}, headers=H)
    known = [{"entries": [{"id": f"explicit.stat_{h}"} for m in session.db().mods for h in m.trade_hashes]}]
    monkeypatch.setattr(trade, "trade_data", lambda lang, kind: known)
    monkeypatch.setattr(session, "prices", lambda: None)
    asked = []

    def search(league, body):
        asked.append(body)
        counts = [g["value"]["min"] for g in body["query"]["stats"] if g["type"] == "count"]
        found = counts == [1] or (not counts and len(asked) > 1)  # only the "2 of 4" search finds something
        return {"id": f"q{len(asked)}", "total": 1 if found else 0, "result": ["a"] if found else []}

    monkeypatch.setattr(trade, "search", search)
    monkeypatch.setattr(trade, "fetch", lambda query_id, ids: [listing(["+5 to maximum Life"])])
    r = client.post("/api/trade/search", json={"slot": "Gloves", "status": "available"}, headers=H).json()
    key = r["searches"][0]
    assert r["status"] == "available" and all(b["query"]["status"]["option"] == "available" for b in asked)
    assert key["relaxed"] in (2, 3) and key["items"]



def test_an_item_made_for_the_build_as_filters(monkeypatch):
    """Each stat once, at least the low roll of the third best tier the character can wear."""
    from poe2lab.data.moddb import ModDB

    def mod(mid, lines, hashes, group, level):
        return {"id": mid, "set": "Item", "type": "Prefix", "affix": "", "lines": lines, "level": level, "group": group,
                "weightKey": ["default"], "weightVal": [1], "tags": [], "tradeHashes": hashes}
    db = ModDB({"mods": [mod("Ev4", ["+(80-90) to Evasion Rating"], ["1"], "Ev", 70),
                         mod("Ev3", ["+(60-70) to Evasion Rating"], ["1"], "Ev", 50),
                         mod("Ev2", ["+(40-50) to Evasion Rating"], ["1"], "Ev", 30),
                         mod("Ev1", ["+(20-30) to Evasion Rating"], ["1"], "Ev", 10),
                         mod("Cr1", ["+(3.81-4.4)% to Critical Hit Chance"], ["2"], "Cr", 60),
                         mod("No1", ["+5 to Nothing"], [], "No", 1)], "bases": []})
    monkeypatch.setattr(trade, "trade_data", lambda lang, kind: [{"entries": [{"id": "explicit.stat_1"},
                                                                              {"id": "explicit.stat_2"}]}])
    by_id = {m.id: m for m in db.mods}
    mods = trade.item_mods(db, [(by_id["Ev4"], 9.0), (by_id["Cr1"], 5.0), (by_id["Ev3"], 4.0), (by_id["No1"], 3.0)],
                           ["default"], 90)
    assert [(m["id"], m["min"], m["score"]) for m in mods] == [("explicit.stat_1", 40, 9.0), ("explicit.stat_2", 3.8, 5.0)]
    # a character of level 50 wears items of mods up to level 62: the third best of those is lower
    assert trade.item_mods(db, [(by_id["Ev4"], 9.0)], ["default"], 50)[0]["min"] == 20


def test_the_slot_advice_crafts_and_prices_its_best_item(client, monkeypatch):
    """The best item of the slot's advice: the ways to craft it, and its price on the market (one search, the site
    stood in for), each find put on the build by PoB."""
    from poe2lab.web.server import session
    client.post("/api/load", json={"name": "monk"}, headers=H)
    known = [{"entries": [{"id": f"explicit.stat_{h}"} for m in session.db().mods for h in m.trade_hashes]}]
    monkeypatch.setattr(trade, "trade_data", lambda lang, kind: known)
    monkeypatch.setattr(session, "prices", lambda: PriceBook("Test League", {}, 500.0))
    a = client.get("/api/gear/advice?slot=Weapon 1").json()
    mode = next(iter(a["best"]))
    best = a["best"][mode]
    assert a["why"] and a["facts"]["hit"]

    craft = client.get(f"/api/gear/advice/craft?slot=Weapon 1&mode={mode}&need=2").json()
    assert craft["base"] == a["base"] and craft["need"] == 2 and craft["grade"] == "perfect"  # item level 82
    assert 2 <= len(craft["targets"]) <= len(best["picks"]) and craft["strategies"]

    asked = []

    def search(league, body):
        asked.append(body)
        return {"id": f"q{len(asked)}", "total": 1, "result": ["a"]}
    monkeypatch.setattr(trade, "search", search)
    monkeypatch.setattr(trade, "fetch", lambda query_id, ids: [listing(best["lines"], base=a["base"], price=(2, "divine"))])
    r = client.post("/api/gear/advice/market", json={"slot": "Weapon 1", "mode": mode}, headers=H).json()
    assert len(asked) == 1 and [s["kind"] for s in r["searches"]] == ["key"]  # one search, no more
    s = r["searches"][0]
    assert 1 <= len(s["mods"]) <= trade.KEY_MODS and s["items"][0]["price"]["ex"] == 1000.0
    assert s["items"][0]["score"] is not None and s["items"][0]["changes"]
    assert client.post("/api/gear/advice/market", json={"slot": "Weapon 1", "mode": "nope"}, headers=H).status_code == 400
