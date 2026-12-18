"""Local web interface: one loaded build, heavy analyses cached, everything served as JSON to a static page."""
import contextvars
import hashlib
import json
import os
import queue
import re
import threading
import uuid
from dataclasses import asdict, replace
from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from ..analysis.changes import capture as capture_build, diff as build_diff
from ..analysis.explain import explain as explain_build, main_group
from ..analysis import slotadvice
from ..analysis.items import add_lines, breakeven, compare
from ..analysis.skills import available_level, better_supports, build_view as skill_build_view, leveling_view as skill_leveling_view, roles as skill_roles
from ..analysis.uniques import suggest as suggest_uniques
from ..analysis import peergear
from ..analysis.report import MODES, build_report, defence_weights
from ..analysis.report import score as report_score
from ..analysis.gradients import metric_changes
from ..analysis.tree import analyse as analyse_tree
from ..analysis.tree import ascendancy as tree_ascendancy
from ..analysis.tree import Pricing, mechanic_packages
from ..analysis.tree import optimize as optimize_tree
from ..analysis.tree import take_package
from ..analysis import conds, jewels as jewel_effects, leveling, quests as quest_rewards, unmodeled
from ..analysis.conditions import audit as audit_conditions
from ..analysis import dummy
from ..analysis.slots import AFFIX_LIMIT, craft_path, plan_all, plan_slot
from ..analysis.sockets import adds_stats, plan_sockets, refusal as rune_refusal
from ..analysis.threats import IMMUNE_HIT, MapProfile, survivable_hits
from ..analysis.triggers import trigger_view
from ..analysis.versus import versus
from ..assistant import (Assistant, LLMConfig, LLMError, Toolbox, build_context, build_glossary, list_models,
                         make_client)
from ..assistant.agent import STYLES
from ..assistant import prompt as prompt_builder
from ..assistant.providers import BY_ID, PROVIDERS, key_hint, load_settings, save_settings
from ..data.moddb import ModDB, max_roll, mid_roll
from ..economy import ladder, trade
from ..economy import ninja
from ..economy.ninja import PriceBook
from ..engine import PobEngine, PobError
from ..engine.pobcode import encode_pob_code
from .. import (atlas, author, buildplanner, constructor, crafting, endgame, farmguide, feedback, gamedata, gemcraft,
               glossary,
               icons, itemcraft,
               itemtext, jewelcraft, journal, library, lootfilter, maxroll, mcpconnect, newbuild, pobapp, quality,
               resultcache, starters)
from ..i18n import _get as _trade_data
from ..i18n import dictionary as translation_dictionary
from ..i18n import pob_line, stat_templates
from ..knowledge import collect as collect_mechanics
from ..logs import log, log_file, setup as setup_log, tail as log_tail
from ..pobfiles import PROJECT_BUILDS, resolve_build
from ..profile import CORRECTION_BLOCK, BuildProfile, apply_damage_mix, describe as describe_profile, open_build

STATIC = Path(__file__).resolve().parent / "static"
SLOTS_ORDER = ["Weapon 1", "Helmet", "Body Armour", "Gloves", "Boots", "Amulet", "Ring 1", "Ring 2", "Belt"]


# The tabs' analyses in parallel: spare engines with the open build (the snapshot of the session's one, a few
# hundred MB each) answer the preloader's requests - each in its own thread, PoB's Lua running without Python's lock -
# while the session's engine stays free for what the player clicks. A request marked by the page (X-Poe2lab-Pool)
# takes a free spare engine for its whole run: `session.engine`, `session.lock` and `session.ref` are that engine's
# then, so the analyses' code is the same. POE2LAB_WORKERS: how many (0 - none, everything on the one engine).
WORKERS = int(os.environ.get("POE2LAB_WORKERS", min(4, max(0, (os.cpu_count() or 2) // 2 - 1))))
_pooled = contextvars.ContextVar("poe2lab_pooled", default=False)  # the request may run on a spare engine
_slot = contextvars.ContextVar("poe2lab_slot", default=None)  # the spare engine the request runs on
_request_frames = contextvars.ContextVar("poe2lab_frames", default=None)  # Session._frames of this request


class _Spare:
    """A spare engine: the open build as of `rev` (Session.rev), its own reference build."""

    def __init__(self, engine):
        self.engine = engine
        self.rev = -1
        self.clean = ""  # its state_text right after it was brought up: an analysis that left it otherwise is undone
        self.ref: tuple | None = None


class _Pool:
    """The spare engines, started in the background the first time a build opens."""

    def __init__(self, size: int):
        self.size = size
        self.free: queue.Queue = queue.Queue()
        self.all: list[_Spare] = []
        self._started = False
        self._lock = threading.Lock()

    def start(self):
        with self._lock:
            if self._started or not self.size:
                return
            self._started = True

        def make():
            try:
                spare = _Spare(PobEngine())
            except Exception as err:  # noqa: BLE001 - without it the tabs are only counted one after another
                log.warning("spare engine not started: %s", err)
                return
            with self._lock:
                self.all.append(spare)
            self.free.put(spare)
        for _ in range(self.size):
            threading.Thread(target=make, daemon=True, name="poe2lab-spare").start()

    @property
    def ready(self) -> int:
        return len(self.all)


class _SpareSlot:
    """`with session.lock` of a pooled request: a free spare engine, brought to the open build's state first."""

    def __init__(self, owner: "Session"):
        self.owner = owner

    def __enter__(self):
        s = self.owner
        spare = s.pool.free.get()
        try:
            if spare.rev != s.rev:
                with s._lock:  # the session's engine between two of its uses
                    rev = s.rev
                    if s._snap is None or s._snap[0] != rev:
                        s._snap = (rev, s._engine.snapshot())
                    snap = s._snap[1]
                spare.engine.restore(snap)
                spare.engine.set_damage_mix(s._engine.damage_mix())
                spare.rev, spare.ref, spare.clean = rev, None, spare.engine.state_text()
            elif spare.engine.state_text() != spare.clean:  # the last analysis left another skill picked, an item...
                spare.engine.restore(s._snap[1])
                spare.engine.set_damage_mix(s._engine.damage_mix())
                spare.clean = spare.engine.state_text()
        except BaseException:
            s.pool.free.put(spare)
            raise
        self.spare = spare
        self.token = _slot.set(spare)
        return self

    def __exit__(self, *exc):
        _slot.reset(self.token)
        self.owner.pool.free.put(self.spare)
        return False


class _Results(dict):
    """The open build's results in memory. Emptied, or a result dropped, when what they come from changes: the state
    they are kept on disk by is worked out anew then."""

    def __init__(self, owner, *args):
        super().__init__(*args)
        self.owner = owner

    def clear(self):
        super().clear()
        self.owner._state = None
        self.owner.rev += 1

    def pop(self, *args):
        self.owner._state = None
        self.owner.rev += 1
        return super().pop(*args)

    def __delitem__(self, key):
        super().__delitem__(key)
        self.owner._state = None
        self.owner.rev += 1


class Session:
    """The build currently open in the UI. The PoB engine is single-threaded, so every use takes the lock."""

    def __init__(self):
        self._lock = threading.Lock()
        self.pool = _Pool(WORKERS)
        self.rev = 0  # the open build's state: one more at each change (a spare engine at another rev is brought up)
        self._snap: tuple | None = None  # (rev, the engine's snapshot) the spare engines are brought to
        self.path: Path | None = None
        self._engine = None
        self._ref: tuple | None = None
        self.bp: BuildProfile | None = None
        self._cache: _Results = _Results(self)
        self.assistant: Assistant | None = None
        self.toolbox: Toolbox | None = None
        self._prices: PriceBook | None | bool = False
        self.main: Path | None = None  # the player's own character of the build (builds/<name>.main.txt), if any
        self.plan: dict | None = None  # passive tree edits on top of the build (see /api/tree/*)
        self.level: int | None = None  # character level: sets the enemy (see MapProfile.for_level)
        self.picked_filter: Path | None = None  # the player's filter chosen in the file dialog
        self.mtime = 0.0  # the build file's time when it was read: a newer file means PoB saved it again
        self.priced: set = set()  # the results that used poe.ninja's prices (kept on disk for a while only)
        self._state: str | None = None  # what the open build's results come from (_state_of), while they hold

    @property
    def engine(self):
        spare = _slot.get()
        return spare.engine if spare is not None else self._engine

    @engine.setter
    def engine(self, value):
        self._engine = value

    @property
    def lock(self):
        """The session's engine's lock; for a pooled request (the preloader's) a spare engine instead."""
        if _pooled.get() and _slot.get() is None and self.pool.ready and self._engine is not None:
            return _SpareSlot(self)
        return self._lock

    @property
    def ref(self) -> tuple | None:
        """(name, engine, profile) of the reference build for comparisons: a spare engine has its own."""
        spare = _slot.get()
        return spare.ref if spare is not None else self._ref

    @ref.setter
    def ref(self, value):
        spare = _slot.get()
        if spare is not None:
            spare.ref = value
            return
        self._ref = value
        if value is None:  # the reference changed: the spare engines open it anew too
            for other in list(self.pool.all):
                other.ref = None

    @property
    def _frames(self) -> list[bool]:
        """The results being worked out by this request, innermost last: whether each used prices."""
        frames = _request_frames.get()
        if frames is None:
            frames = []
            _request_frames.set(frames)
        return frames

    def require(self, build: str | None = None):
        if self.engine is None:
            raise HTTPException(409, "сначала откройте билд")
        if build is not None and build != self.path.stem:
            raise HTTPException(409, f"открыт другой билд ({self.path.stem}); запрос для {build} отменён")

    @property
    def profile(self) -> MapProfile:
        # the enemy of the character's stage: an area of its level while levelling, maps from level 65
        return MapProfile.for_level(self.level, rage=self.bp.rage, mana_sustained=self.bp.mana_sustained)

    def load(self, name: str, group: int | None = None, skill: int | None = None):
        """Open a build: the player's own character when the build has one (with the build's profile) - what every
        analysis and edit works on - else the build itself. The build as recorded is `recorded()`."""
        self.path = resolve_build(name)
        main = library.main_path(self.path.stem)
        self.main = main if main.exists() else None
        self.mtime = (self.main or self.path).stat().st_mtime
        self.engine, self.bp = open_build(self.main or self.path, group, skill,
                                          profile_of=self.path if self.main else None)
        if self.ref is not None and self.ref[0] == RECORDED:
            self.ref = None
        self.level = self.engine.info()["level"]
        self.plan = None
        # No cache key from the previous character may be used for the initial mix.
        self.cache.clear()
        if not self.bp.damage_mix or _dummy_scenario() is not None:
            _first_damage_mix()
            self.cache.clear()  # the engine now includes the restored mix
        self.assistant = self.toolbox = None
        self._state_of()  # the build as it opened, before an analysis moves anything in the engine
        self.pool.start()

    @property
    def cache(self) -> dict:
        return self._cache

    @cache.setter
    def cache(self, value: dict):
        self._cache = _Results(self, value)
        self._state = None
        self.rev += 1

    def file_changed(self) -> bool:
        try:
            return self.path is not None and (self.main or self.path).stat().st_mtime > self.mtime
        except OSError:
            return False

    def cached(self, key, fn):
        """A result worked out once while the build stays as it is; the analyses' results also on disk
        (poe2lab.resultcache), found again after a restart by the state they come from."""
        head = key[0] if isinstance(key, tuple) else key
        if key in self.cache:
            if key in self.priced and self._frames:
                self._frames[-1] = True  # what is made of it used the prices too
            return self.cache[key]
        if head in PRICE_SOURCES and self._frames:
            self._frames[-1] = True
        state = self._state_of() if head in PERSISTED and self.engine is not None else None
        kept = resultcache.get(state, key) if state else resultcache.MISS
        if kept is not resultcache.MISS:
            value, priced = kept
        else:
            rev = self.rev
            self._frames.append(False)
            try:
                if self.engine is not None and head in PERSISTED:
                    with self.engine.kept_main():  # no analysis leaves the skills picked otherwise for the next
                        value = fn()
                else:
                    value = fn()
            finally:
                priced = self._frames.pop()
            if state:
                resultcache.put(state, key, value, priced)
            if rev != self.rev and _slot.get() is not None:
                return value  # the build changed while a spare engine worked it out: not the open build's result
        if priced:
            self.priced.add(key)
            if self._frames:
                self._frames[-1] = True
        self.cache[key] = value
        return value

    def _state_of(self) -> str | None:
        """What every result of the open build comes from (poe2lab.resultcache). The build as the engine has it, the
        enemy, the tree plan, the league, the game's texts, the code: worked out when the build opens and again once
        the results in memory are dropped - the results hold as long as those do (an analysis may leave the engine
        with another skill of a group picked or an item it tried in the list, which moves no number). The files the
        build, its character, its target and the profile were read from, and the journal's weights: as they are
        now, every time. None: the state cannot be had - nothing is kept then."""
        if self._state is None:
            try:
                texts = gamedata.names_path("ru")
                parts = [resultcache.code_version(), self.engine.state_text(), repr(self.engine.damage_mix()),
                         repr(self.profile), repr(self.level),
                         json.dumps(self.plan, sort_keys=True, default=str), ninja.chosen_league() or "",
                         str(texts.stat().st_mtime_ns) if texts.is_file() else ""]
                self._state = hashlib.sha256("\0".join(parts).encode("utf-8", "replace")).hexdigest()
            except Exception as err:  # noqa: BLE001 - without it the results are only not kept
                log.warning("result cache: no state of the build (%s)", err)
                self._state = ""
        if not self._state:
            return None
        # the journal's weights, once applied, set the chances of crafts
        files = [self.path, self.main, library.min_path(self.path.stem),
                 PROJECT_BUILDS / f"{self.path.stem}.profile.json", crafting.WEIGHTS_FILE]
        if self.bp and self.bp.target and self.bp.target != RECORDED:
            try:
                other = resolve_build(self.bp.target)
                files += [other, PROJECT_BUILDS / f"{other.stem}.profile.json"]
            except Exception:  # noqa: BLE001 - a target gone from the list: nothing of it to count
                pass
        h = hashlib.sha256(self._state.encode())
        for path in files:
            h.update(f"|{path}|".encode() + (hashlib.sha256(path.read_bytes()).digest() if path and path.is_file()
                                             else b"-"))
        return h.hexdigest()

    def db(self) -> ModDB:
        return self.cached("db", lambda: ModDB.from_engine(self.engine))

    def jewel_db(self) -> ModDB:
        """Jewel affixes: a jewel copied from the Russian client is read by them (poe2lab.itemtext)."""
        return self.cached("jewel-db", lambda: ModDB.from_engine(self.engine, sets=("Jewel", "Desecrated")))

    def prices(self) -> PriceBook | None:
        if self._frames:
            self._frames[-1] = True
        if self._prices is False:
            try:
                # the league the player chose in the interface; else the build profile's; else poe.ninja's current
                self._prices = PriceBook.load(ninja.chosen_league() or (self.bp.league if self.bp else None))
            except OSError:
                self._prices = None
        return self._prices


# the analyses' results kept on disk between runs (Session.cached); and what brings poe.ninja's prices into one
PERSISTED = {"report", "gear", "skills", "explain", "explain-guide", "skill-roles", "skill-numbers", "triggers",
             "mechanics", "tree", "tree-packages", "jewels", "quests", "leveling-ways", "unmodeled", "conditions",
             "versus", "slot-choice", "slot-advice", "guide-damage-group", "leveling", "questions", "ctor-leveling",
             "ctor-switch", "dummy-mix-default", "dummy-skills", "skill-probes", "buff-impact"}
PRICE_SOURCES = {"unique-prices", "market", "ladder-worn"}
RECORDED = "@build"  # the reference name of the open build as its file records it (the guide, the gear before edits)
session = Session()
app = FastAPI(title="poe2lab")
app.add_middleware(GZipMiddleware, minimum_size=4096)  # the RU dictionary is several MB


class _PoolMarker:
    """A GET the page's preloader sent (X-Poe2lab-Pool: 1) may run on a spare engine (see WORKERS)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["method"] == "GET" and (b"x-poe2lab-pool", b"1") in scope["headers"]:
            token = _pooled.set(True)
            try:
                await self.app(scope, receive, send)
            finally:
                _pooled.reset(token)
        else:
            await self.app(scope, receive, send)


app.add_middleware(_PoolMarker)
setup_log()


@app.exception_handler(Exception)
async def unexpected_error(request: Request, exc: Exception):
    """An error nothing expected: into the log with its traceback under a short code; the page gets the code and the
    error in one line, to show it and to send it with a report."""
    code = uuid.uuid4().hex[:6]
    log.error("%s %s?%s failed [%s]", request.method, request.url.path, request.url.query, code, exc_info=exc)
    return JSONResponse(status_code=500, content={"detail": f"{type(exc).__name__}: {exc}", "errorId": code})

ALLOWED_HOSTS = {"127.0.0.1", "localhost", "testserver"}
CSRF_HEADER = "x-poe2lab"


@app.middleware("http")
async def local_only(request: Request, call_next):
    """The server holds API keys and drives the engine: answer only to this machine's page.
    Host check blocks DNS rebinding; the custom header on state-changing calls forces a CORS preflight,
    which other sites fail, so a web page elsewhere cannot change settings or send the key anywhere."""
    host = (request.headers.get("host") or "").rsplit(":", 1)[0].strip("[]")
    if host not in ALLOWED_HOSTS:
        return JSONResponse({"detail": "forbidden host"}, status_code=403)
    if request.url.path.startswith("/api/") and request.method not in ("GET", "HEAD") \
            and request.headers.get(CSRF_HEADER) != "1":
        return JSONResponse({"detail": "missing X-Poe2lab header"}, status_code=403)
    response = await call_next(request)
    if not request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-cache"  # a local app: always pick up the current page and scripts
    return response


def _json(obj):
    """Round floats and make dataclasses/NaN JSON-safe."""
    return json.loads(json.dumps(obj, default=lambda o: asdict(o) if hasattr(o, "__dataclass_fields__") else str(o),
                                 allow_nan=False))


def _errors(fn):
    try:
        return fn()
    except (PobError, FileNotFoundError, ValueError) as err:
        log.warning("refused: %s", err)
        raise HTTPException(400, str(err))


class LoadRequest(BaseModel):
    name: str
    group: int | None = None
    skill: int | None = None


class CompareRequest(BaseModel):
    slot: str
    text: str
    breakeven: str | None = None


class ChatRequest(BaseModel):
    message: str
    lang: str = "ru"


STARTED_VERSION = feedback.version()  # the code this server runs; an update on disk needs a restart to take


@app.get("/api/status")
def status():
    cfg = LLMConfig.current()
    return {"loaded": session.engine is not None, "build": session.path.stem if session.path else None,
            "buildChanged": session.engine is not None and session.file_changed(),
            "pobSource": library.linked_pob(session.path.stem) if session.main and session.path else None,
            "editing": session.plan is not None,
            "llm": {"configured": cfg is not None, "model": cfg.model if cfg else None,
                    "provider": cfg.provider if cfg else None},
            "version": STARTED_VERSION, "current": feedback.version()}


stop_hook = None  # set by `python -m poe2lab ui`: ends the server (the interface's Stop button)


@app.post("/api/shutdown")
def shutdown():
    """The interface's Stop button: the server ends right after this answer - start.bat runs it with no window of
    its own, so this is how a player stops it. A server started otherwise (tests, another host) refuses."""
    if stop_hook is None:
        raise HTTPException(409, "сервер запущен не через poe2lab ui — остановите его там, где запускали")
    threading.Timer(0.5, stop_hook).start()  # the answer reaches the page first
    return {"ok": True}


class LLMSettings(BaseModel):
    provider: str
    model: str | None = None
    base_url: str | None = None
    api_key: str | None = None  # None/"" keeps the stored key
    clear_key: bool = False
    style: str | None = None  # "short" / "detailed" answers


def _llm_view() -> dict:
    s = load_settings()
    keys = s.get("keys") or {}
    return {
        "provider": s.get("provider"), "model": s.get("model"), "baseUrl": s.get("base_url"),
        "style": s.get("style", "short"),
        "providers": [{"id": p.id, "name": p.name, "baseUrl": p.base_url, "defaultModel": p.default_model,
                       "needsKey": p.needs_key, "note": p.note, "keyHint": key_hint(keys.get(p.id))}
                      for p in PROVIDERS],
        "active": status()["llm"],
    }


_dictionaries: dict = {}


_game_lock = threading.Lock()


def _game_texts(lang: str) -> Path | None:
    """Stat descriptions in `lang` unpacked from the installed game (built once and again after a game patch,
    ~15 s); None when there is no game install or extractor, so everything falls back to the English lines."""
    if lang not in gamedata.LANG_NAMES:
        return None
    with _game_lock:
        can_unpack = gamedata.game_dir() and gamedata.BUN.is_file()
        try:
            if gamedata.stale(lang) and can_unpack:
                gamedata.build(lang)
            elif can_unpack and not icons.INDEX.is_file():  # texts unpacked before icons existed
                icons.build()
            if gamedata.refresh_derived(lang):
                _dictionaries.pop(lang, None)
        except (gamedata.GameDataError, OSError) as err:
            gamedata.last_error = str(err)
            return None
    return gamedata.statdesc_dir(lang) if gamedata.available(lang) else None


@app.get("/api/gamedata")
def gamedata_status():
    """Why names are (not) Russian: the game install, the extractor, the unpacked texts, GGG's trade data."""
    st = gamedata.status("ru")
    st["tradeData"] = bool(_dictionaries.get("ru", {}).get("available", True))
    return st


class GameDataRequest(BaseModel):
    game_dir: str | None = None  # a folder the player points at; empty = search as usual


@app.post("/api/gamedata")
def gamedata_build(req: GameDataRequest):
    """Unpack the Russian texts and icons now (downloading the extractor if needed), optionally from a folder the
    player chose."""
    with _game_lock:
        try:
            if req.game_dir and req.game_dir.strip():
                gamedata.save_game_dir(Path(req.game_dir.strip().strip('"')))
            game = gamedata.game_dir()
            if game is None:
                raise gamedata.GameDataError("Path of Exile 2 не найдена — укажите папку игры")
            gamedata.ensure_bun()
            gamedata.build("ru", game)
            gamedata.last_error = None
        except (gamedata.GameDataError, OSError) as err:
            gamedata.last_error = str(err)
            raise HTTPException(400, str(err))
    _dictionaries.pop("ru", None)  # the next dictionary request picks up the new names and templates
    return gamedata_status()


@app.get("/api/icons")
def icon_index():
    """English skill / passive name -> icon file under /icons (empty without the game's files)."""
    _game_texts("ru")
    return icons.load_index()


@app.get("/api/currency")
def currency_texts():
    """Each currency's own description and directions, in English and Russian ({} without the game's files):
    shown on hover over an orb, an omen or a bone."""
    _game_texts("ru")
    return gamedata.load_currency("ru")


@app.get("/api/i18n/{lang}")
def i18n(lang: str):
    """Official game texts for the UI language (stat templates, names); empty if GGG's data is unreachable."""
    if lang not in _dictionaries:
        _game_texts(lang)
        try:
            _dictionaries[lang] = {"available": True, **translation_dictionary(lang)}
        except ValueError as err:
            raise HTTPException(400, str(err))
        except OSError:
            return {"available": False, "stats": {}, "names": gamedata.load_names(lang)}
    return _dictionaries[lang]


_mod_catalog: dict = {}


def _catalog(lang: str) -> list[dict]:
    """Official stat templates PoB can actually use, like the trade filter's list (built once, ~3 s)."""
    if lang not in _mod_catalog:
        session.require()
        try:
            templates = stat_templates(lang)
        except OSError:
            raise HTTPException(503, "справочник модов недоступен (нет связи с pathofexile.com)")
        engine = session.engine
        _mod_catalog[lang] = [t | {"line": pob_line(t["en"])} for t in templates if engine.can_parse_mod(pob_line(t["en"]))]
    return _mod_catalog[lang]


@app.get("/api/mods/search")
def mods_search(q: str, lang: str = "ru", limit: int = 25):
    """Mods whose text (in English or the UI language) contains every word of the query."""
    # word stems, so Russian case endings still match: "скорость" finds "скорости", "умение" finds "умений"
    words = [w[:-2] if len(w) >= 6 else w[:-1] if len(w) == 5 else w for w in q.lower().split() if w]
    if not words:
        return {"results": []}
    with session.lock:
        catalog = _catalog(lang)
    hits = []
    for t in catalog:
        text = (t["en"] + " | " + t.get(lang, "")).lower()
        if all(w in text for w in words):
            local = t.get(lang, t["en"]).lower()
            rank = (not local.startswith(words[0]) and not t["en"].lower().startswith(words[0]), len(t["en"]))
            hits.append((rank, t))
    hits.sort(key=lambda x: x[0])
    return {"results": [{"en": t["en"], "text": t.get(lang, t["en"]), "line": t["line"]} for _, t in hits[:limit]]}


# Game wordings of skill effects that become a PoB mod line once the skill-side framing is dropped.
_STOP = {"with", "your", "have", "from", "that", "this", "skills", "supported", "skill", "while", "when", "for",
         "each", "grants", "buff", "gain", "gained", "seconds", "second", "enemies", "enemy", "increased", "more",
         "less", "reduced", "used", "using"}
_NUM = re.compile(r"\d+(?:\.\d+)?")


def _suggest(text: str, lang: str, limit: int = 8) -> dict:
    """A PoB line for a game line PoB does not calculate: the line itself or a known rewrite if PoB parses it,
    else the closest parseable mods by shared words, with the line's numbers filled in where they fit."""
    engine = session.engine
    text = " ".join(text.split())
    direct = next((t for t in unmodeled.candidates(text) if engine.can_parse_mod(t)), None)
    words = {w for w in re.findall(r"[a-z]{4,}", text.lower()) if w not in _STOP}
    numbers = _NUM.findall(text)
    scored = []
    for t in _catalog(lang):
        en = t["en"].lower()
        if en.startswith("allocates "):  # passive-notable allocation mods: never an equivalent of an effect
            continue
        score = sum(1 for w in words if w in en)
        if score:
            scored.append((-score, len(en), t))
    scored.sort(key=lambda x: (x[0], x[1]))
    out, seen = [], set()
    for _, _, t in scored:
        if len(out) >= limit:
            break
        shown = t.get(lang, t["en"])
        if shown in seen:  # "Gain 5 Rage on Hit" and "Grants 5 Rage on Hit" read the same to the player
            continue
        seen.add(shown)
        slots = t["en"].count("#")
        line = pob_line(t["en"], numbers[:slots]) if slots and len(numbers) >= slots else t["line"]
        if not engine.can_parse_mod(line):
            line = t["line"]
        out.append({"en": t["en"], "text": t.get(lang, t["en"]), "line": line})
    return {"direct": direct, "suggestions": out}


@app.get("/api/mods/suggest")
def mods_suggest(text: str, lang: str = "ru"):
    with session.lock:
        session.require()
        return _suggest(text, lang)


@app.get("/api/llm")
def llm_settings():
    return _llm_view()


@app.put("/api/llm")
def save_llm(req: LLMSettings):
    if req.provider not in BY_ID:
        raise HTTPException(400, "неизвестный провайдер")
    if req.provider == "custom" and not (req.base_url or "").startswith(("http://", "https://")):
        raise HTTPException(400, "для своего провайдера нужен адрес API (http:// или https://)")
    s = load_settings()
    keys = dict(s.get("keys") or {})
    if req.clear_key:
        keys.pop(req.provider, None)
    elif req.api_key:
        keys[req.provider] = req.api_key.strip()
    s.update({"provider": req.provider, "model": (req.model or "").strip() or BY_ID[req.provider].default_model,
              "base_url": (req.base_url or "").strip() or None, "keys": keys})
    if req.style in STYLES:
        s["style"] = req.style
    save_settings(s)
    session.assistant = session.toolbox = None  # next question uses the new model
    return _llm_view()


@app.get("/api/llm/models")
def llm_models():
    cfg = LLMConfig.from_settings()
    if cfg is None:
        raise HTTPException(400, "сначала выберите провайдера и сохраните ключ")
    try:
        return {"models": list_models(cfg)}
    except LLMError as err:
        raise HTTPException(502, str(err))


@app.get("/api/builds")
def builds():
    return library.entries()


@app.get("/api/builds/hidden")
def builds_hidden():
    return {"count": library.hidden_count()}


class AddBuildRequest(BaseModel):
    name: str = ""
    code: str  # PoB code, a pobb.in link, the game's build planner file (.build: Mobalytics, PoB's export), or a
    #            maxroll.gg build guide / planner link
    variant: int | None = None  # which of a maxroll planner's builds (its stages), from 0; none: the last


@app.post("/api/builds")
def add_build(req: AddBuildRequest):
    return _add_build(req.name, req.code, req.variant)


@app.get("/api/maxroll")
def maxroll_planner(link: str):
    """A maxroll.gg build guide or planner: its name and builds (the guide's stages: "Early", "Endgame"...), to pick
    one before adding it."""
    try:
        pid = maxroll.planner_id(link)
        if not pid:
            raise HTTPException(400, "это не ссылка на гайд или планировщик maxroll.gg")
        planner = maxroll.fetch(pid)
    except maxroll.MaxrollError as err:
        raise HTTPException(400, str(err))
    names = maxroll.profiles(planner)
    return {"id": pid, "name": planner.get("name") or "", "profiles": names, "default": len(names) - 1}


def _add_build(name: str, code: str, variant: int | None = None) -> dict:
    report = None
    try:
        pid = maxroll.planner_id(code)
    except maxroll.MaxrollError as err:
        raise HTTPException(400, str(err))
    if pid:
        # a maxroll guide: one of its stages through the build planner format, in an engine of its own
        try:
            planner = maxroll.fetch(pid)
            index = len(planner["data"]["profiles"]) - 1 if variant is None else variant
            code, report = maxroll.to_code(planner, index, PobEngine())
        except (maxroll.MaxrollError, buildplanner.BuildPlannerError, PobError) as err:
            raise HTTPException(400, f"не удалось собрать билд из планировщика maxroll: {err}")
    elif buildplanner.parse(code) is not None:
        # a build planner file: PoB builds it in an engine of its own (the open build stays as it is)
        try:
            code, report = buildplanner.to_code(code, PobEngine())
        except (buildplanner.BuildPlannerError, PobError) as err:
            raise HTTPException(400, f"не удалось собрать билд из файла планировщика: {err}")
    if not name.strip() and report and report["name"]:
        name = re.sub(r"\s+", " ", re.sub(r"[^\w\- .()]", " ", report["name"])).strip()[:60]
    try:
        name = library.add(name, code)
    except library.LibraryError as err:
        raise HTTPException(400, str(err))
    if report:
        # the guide's own levels, notes and source stay with the build: the levelling view and the export use them
        library.save_profile(name, {"planner": report.pop("plan")})
    return {"name": name, "report": report}


# ---------- the game's build planner folder ----------
class PlannerExport(BaseModel):
    overwrite: bool = False
    lang: str = "ru"
    who: str = ""  # the class, ascendancy and level as the page shows them (its own translations)


class PlannerImport(BaseModel):
    file: str


@app.get("/api/planner")
def planner_files():
    """The .build files in the game's planner folder (the game shows them in its build planner)."""
    folder = buildplanner.planner_dir()
    files = sorted(folder.glob("*.build"), key=lambda p: p.stat().st_mtime, reverse=True) if folder.is_dir() else []
    return {"dir": str(folder), "exists": folder.is_dir(),
            "files": [{"file": p.name, "name": p.stem, "size": p.stat().st_size, "mtime": p.stat().st_mtime}
                      for p in files[:60]]}


def _planner_description(lang: str, who: str = "") -> str:
    """What the planner file says about the build in its description: who, the main skill, the key numbers."""
    e, ru = session.engine, lang == "ru"
    info = e.info()
    out = e.what_if(config=session.profile.config())
    names = i18n("ru")["names"] if ru else {}
    tr = lambda n: names.get(n) or n  # noqa: E731

    def num(v):
        return f"{v:,.0f}".replace(",", "\u00a0" if ru else ",")
    dps = out.get("CombinedDPS") or 0
    dps_text = (f"{dps / 1e6:.1f} млн".replace(".", ",") if ru else f"{dps / 1e6:.1f}M") if dps >= 1e6 else num(dps)
    res = " / ".join(f"{out.get(k, 0):.0f}" for k in ("FireResist", "ColdResist", "LightningResist"))
    immune = (out.get("ChaosMaximumHitTaken") or 0) >= IMMUNE_HIT
    res += (", иммунитет к хаосу" if ru else ", immune to chaos") if immune else f" / {out.get('ChaosResist', 0):.0f}"
    skill = tr(e.main_skill())
    who = re.sub(r"[{}]", "", who).strip() or (f"{tr(info['ascendancy'] or info['class'])}, "
                                               + (f"{info['level']} ур." if ru else f"level {info['level']}"))
    if ru:
        lines = [f"<b>{{{who}}}", f"Основной скилл: {skill}, около {dps_text} урона в секунду по PoB.",
                 f"Жизнь {num(out.get('Life', 0))}, энергощит {num(out.get('EnergyShield', 0))}, сопротивления {res}.",
                 "Самоцветы и выбор атрибутов — в подсказках узлов дерева.",
                 "Собрано в poe2lab: github.com/JavelinSx/poe2lab"]
    else:
        lines = [f"<b>{{{who}}}", f"Main skill: {skill}, about {dps_text} damage per second by PoB.",
                 f"Life {num(out.get('Life', 0))}, energy shield {num(out.get('EnergyShield', 0))}, resistances {res}.",
                 "Jewels and attribute choices: in the tree nodes' hover notes.",
                 "Made with poe2lab: github.com/JavelinSx/poe2lab"]
    return "\n".join(lines)


@app.post("/api/planner/export")
def planner_export(req: PlannerExport, build: str | None = None):
    """The open build into the game's planner folder, as the game reads it (see buildplanner.export_rich); 409 when a
    file of that name is there and overwrite is not asked."""
    with session.lock:
        session.require(build)
        folder = buildplanner.planner_dir()
        path = folder / f"{session.path.stem}.build"
        existed = path.exists()
        if existed and not req.overwrite:
            raise HTTPException(409, path.name)
        e = session.engine
        levels = {g["name"]: lv for grp in e.skill_groups() for g in grp["gems"] if (lv := available_level(g))}
        lang = req.lang if req.lang in ("ru", "en") else "ru"
        text = _errors(lambda: buildplanner.export_rich(
            e, session.path.stem, levels=levels, plan=session.bp.planner, description=_planner_description(lang, req.who),
            lang=lang, names=i18n("ru")["names"] if lang == "ru" else None))
        try:
            folder.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        except OSError as err:
            raise HTTPException(500, f"не удалось записать файл: {err}")
        return {"path": str(path), "file": path.name, "overwritten": existed}


@app.post("/api/planner/import")
def planner_import(req: PlannerImport):
    """A .build file of the game's planner folder added to the build list."""
    folder = buildplanner.planner_dir()
    path = folder / req.file
    if Path(req.file).name != req.file or path.suffix.lower() != ".build" or not path.is_file():
        raise HTTPException(404, f"нет файла {req.file!r} в папке планировщика")
    return _add_build("", path.read_text(encoding="utf-8-sig"))


def _guide_levels(bp) -> dict[str, int]:
    """The levels a guide's planner file gives its gems (from 1 means "from the start": the drop level stays)."""
    out = {}
    for s in ((bp.planner or {}).get("skills") or []) if bp else []:
        for g in [s] + list(s.get("supports") or []):
            if g.get("from") and g["from"] > 1 and g.get("known", True):
                out.setdefault(g["name"], g["from"])
    return out


class FavoriteRequest(BaseModel):
    favorite: bool


@app.put("/api/builds/{name}/favorite")
def favorite_build(name: str, req: FavoriteRequest):
    library.set_favorite(name, req.favorite)
    return {"ok": True}


@app.delete("/api/builds/{name}")
def remove_build(name: str):
    with session.lock:
        try:
            result = library.remove(name)
        except library.LibraryError as err:
            raise HTTPException(404, str(err))
        if session.ref is not None and session.ref[0] in (name, RECORDED):
            session.ref = None
        if session.path is not None and session.path.stem == name:  # the open build is gone: close it
            session.path = session.engine = session.bp = session.main = None
            session.cache.clear()
            session.assistant = session.toolbox = None
        return {"result": result}


@app.post("/api/builds/unhide")
def unhide_builds():
    library.unhide_all()
    return {"ok": True}


def _profile_questions() -> dict:
    """Which profile questions this build can even answer: Rage only when it moves the damage (every character has a
    Rage cap, but a spell build gains nothing from it), mana only when the main skill costs mana."""
    def compute():
        e, prof = session.engine, session.profile
        stats = e.what_if(config=prof.config())
        rage = False
        if stats.get("MaximumRage", 0) > 0:
            at_max = e.what_if(config=prof.config() | {"multiplierRage": 9999})["CombinedDPS"]
            none = e.what_if(config=prof.config() | {"multiplierRage": 0})["CombinedDPS"]
            rage = bool(none) and abs(at_max / none - 1) >= 0.005
        return {"rage": rage, "mana": stats.get("ManaPerSecondCost", 0) > 0}

    return session.cached("questions", compute)


def _summary():
    e = session.engine
    q = _errors(_profile_questions)
    return {"name": session.path.stem, "info": e.info(), "mainSkill": e.main_skill(), "groups": e.socket_groups(),
            "workers": session.pool.size,
            # what every damage number is: the dummy's skills and their shares (none: the main skill's own)
            "damageMix": [{"name": m["name"], "share": m["share"], "dps": m["dps"]} for m in session.bp.damage_mix],
            "gems": sorted({g["name"] for g in e.gems()}),
            "gemColors": {g["name"]: {"color": g["color"], "support": g["support"]} for g in e.gems()},
            "profile": describe_profile(session.bp, rage=q["rage"]), "profileRaw": _profile_raw(),
            "hasProfile": _profile_path().exists(), "questions": q, "items": e.equipped_item_details(),
            "kind": "pob" if session.path.suffix.lower() == ".xml" else "code",
            # the player's own character (what all this is about) and the build it follows, when there is one
            "main": library.describe_file(session.main) if session.main else None,
            "characterVersion": hashlib.sha256(session.main.read_bytes()).hexdigest() if session.main else None,
            "pobSource": library.linked_pob(session.path.stem) if session.main else None,
            "guide": library.describe_file(session.path) if session.main else None,
            # the build's own description (PoB's Notes tab): how its author links the skills, when they wrote it
            "pobNotes": _pob_notes()}


def _pob_notes() -> str:
    """The build's own notes, empty when they cannot be read (a summary never fails for them)."""
    try:
        return (_guide_engine() if session.main else session.engine).build_notes()
    except (PobError, KeyError, TypeError):
        return ""


@app.post("/api/load")
def load(req: LoadRequest):
    with session.lock:
        log.info("open build %r", req.name)
        _errors(lambda: session.load(req.name, req.group, req.skill))
        return _json(_summary())


class MainRequest(BaseModel):
    code: str  # the player's character: a PoB code or a pobb.in link


@app.post("/api/character")
def set_main(req: MainRequest):
    """The player's own character put into the open build: from now on every tab works on it, the build is the
    guide to compare with. A character already there is replaced (the old one to builds/.trash)."""
    with session.lock:
        session.require()
        name = session.path.stem
        try:
            library.set_main(name, req.code)
        except library.LibraryError as err:
            raise HTTPException(400, str(err))
        _errors(lambda: session.load(name))
        return _json(_summary())


@app.delete("/api/character")
def clear_main():
    with session.lock:
        session.require()
        name = session.path.stem
        try:
            library.clear_main(name)
        except library.LibraryError as err:
            raise HTTPException(400, str(err))
        _errors(lambda: session.load(name))
        return _json(_summary())


@app.post("/api/pob/connect")
def pob_connect():
    from poe2lab.pobimport import window
    return {"job": window.start()}


@app.post("/api/pob/cancel")
def pob_cancel(job: str):
    from poe2lab.pobimport import window
    with window.lock:
        if job == window.job:
            window.job = None
            window.stage = "closed"
            window.characters, window.saved = [], None
    return {"ok": True}


@app.post("/api/pob/characters")
def pob_characters(job: str, index: int | None = None, target: str | None = None):
    from poe2lab.pobimport import window
    with window.lock:
        result = _errors(lambda: window.request(job, index))
        code = result.pop("code")
        if code:
            if target is not None:
                result["updated"] = reload_build(ReloadRequest(code=code, character=True), target)
            else:
                with session.lock:
                    result.update(_add_build("", code))
            window.saved = None
            window.stage = "closed"
        return result


@app.get("/api/pob/saves")
def pob_saves():
    return library.pob_choices()


@app.delete("/api/character/source")
def unlink_character(build: str):
    with session.lock:
        session.require(build)
        library.unlink_pob(session.path.stem)
        return {"ok": True}


@app.post("/api/pob/open")
def pob_open(empty: bool = False):
    """Path of Building for updating the open build: started with it open, or the running window brought forward.
    `empty`: without a build (a new one is being added: its code is copied from PoB)."""
    path = session.path if session.engine is not None and not empty else None
    try:
        return pobapp.open_pob(path)
    except OSError as err:
        raise HTTPException(500, f"не удалось запустить Path of Building: {err}")


class ReloadRequest(BaseModel):
    character: bool = False
    source: str = ""
    automatic: bool = False
    code: str = ""  # a newer PoB code or pobb.in link for a code build; empty: read the build file again


@app.post("/api/reload")
def reload_build(req: ReloadRequest, build: str | None = None):
    """The same build after the player changed gear or tree in the game: a PoB-saved build is read again from PoB's
    file, a code build takes the new code. Name, profile and main skill stay; the answer says what changed."""
    with session.lock:
        session.require(build)
        if req.character and (not build or not req.code or session.plan is not None):
            raise HTTPException(409, "Сначала сохрани или сбрось изменения билда")
        if req.automatic or req.source:
            if not build or req.code or session.plan is not None:
                raise HTTPException(409, "Сначала сохрани или сбрось изменения билда")
        if req.automatic:
            if req.source:
                link = library.linked_pob(build)
                if not link or link["id"] != req.source or not link["changed"]:
                    raise HTTPException(409, "Сохранение уже обработано или отключено")
            elif session.main or session.path.suffix.lower() != ".xml" or not session.file_changed():
                raise HTTPException(409, "Нет нового сохранения PoB")
        name, e = session.path.stem, session.engine
        before = capture_build(e, session.profile)
        skill_name, had_plan = e.main_skill(), session.plan is not None
        group = e.info()["mainSocketGroup"]
        if req.source:
            _errors(lambda: library.link_pob(name, req.source))
        elif req.code.strip():
            try:  # the character is what changes in the game; the build it follows stays as recorded
                library.set_main(name, req.code) if session.main or req.character else library.replace(name, req.code)
            except library.LibraryError as err:
                raise HTTPException(400, str(err))
        _errors(lambda: session.load(name))
        # keep the skill the player was looking at if the new build still has it (the picker is not in the profile)
        groups = session.engine.socket_groups()
        spots = [(g["index"], i + 1) for g in groups for i, s in enumerate(g["skills"]) if s == skill_name]
        spots.sort(key=lambda gs: gs[0] != group)
        if spots and session.engine.main_skill() != skill_name:
            _errors(lambda: session.load(name, *spots[0]))
        if session.ref is not None and session.ref[0] == name:
            session.ref = None
        changes = build_diff(before, capture_build(session.engine, session.profile))
        changes["planReset"] = had_plan
        changes["skillKept"] = session.engine.main_skill() == skill_name
        changes["skillBefore"] = skill_name
        return _json(_summary() | {"changes": changes})


@app.get("/api/build")
def build():
    with session.lock:
        session.require()
        return _json(_summary())


@app.get("/api/report")
def report(mode: str = "balanced", build: str | None = None):
    with session.lock:
        session.require(build)
        return _json(session.cached(("report", mode), lambda: build_report(session.engine, session.profile, mode=mode,
                                                                              statdesc_dir=_game_texts("ru"))))


def _gear_category(item: dict) -> str:
    if item["slot"] in ("Ring 1", "Ring 2", "Amulet", "Belt"):
        return "jewellery"
    if item["slot"].startswith("Weapon") and item["type"] not in ("Shield", "Focus"):
        return "weapon"
    return "armour"


@app.get("/api/gear")
def gear(mode: str = "balanced", build: str | None = None):
    with session.lock:
        session.require(build)

        def compute():
            e, prof = session.engine, session.profile
            weights = defence_weights(survivable_hits(e, prof))
            check_mana = not prof.mana_sustained
            db, prices = session.db(), session.prices()
            by_id = {m.id: m for m in db.mods}
            essences = e.export_essences()
            plans = plan_all(e, db, prof.config(), mode, weights, top=4, check_mana=check_mana)
            plans.sort(key=lambda p: SLOTS_ORDER.index(p.slot) if p.slot in SLOTS_ORDER else 99)
            path = []
            by_slot = {p.slot: p for p in plans}
            items = {i["slot"]: i for i in e.equipped_item_details()}
            pools = {}
            for s in craft_path(e, db, prof.config(), mode, weights, steps=6, check_mana=check_mana):
                mod, plan, item = by_id.get(s.mod_id), by_slot.get(s.slot), items.get(s.slot)
                how = None
                if mod and plan and item:
                    # how to get it on the worn item: the chance per try (poe2lab.crafting.modify_routes)
                    if s.slot not in pools:
                        pools[s.slot] = (crafting.Pool(db, item["tags"], item["itemLevel"], item_type=item["type"]),
                                         crafting.Pool(db, item["tags"], item["itemLevel"], sets=("Desecrated",),
                                                       item_type=item["type"]))
                    stay = [a for a in plan.affixes if a.lines != s.removed]
                    by_lines = crafting.lines_index(db, item["tags"])
                    have = {(m.group, m.patterns) for m in (by_lines.get(tuple(a.template)) for a in stay) if m}
                    how = crafting.modify_routes(db, *pools[s.slot], essences, item["type"], item["tags"],
                                                 item["itemLevel"], mod, have, plan.count(mod.type),
                                                 len(plan.affixes), bool(s.removed),
                                                 crafting.bone_for(item["type"], item["itemLevel"]))
                    for r in how["routes"]:
                        found = [prices.get(n) if prices else None for n in r["n"]]
                        r["prices"] = [prices.describe(x) if x else None for x in found]
                path.append(asdict(s) | {"how": how})
            sockets = []
            for s in plan_sockets(e, prof.config(), mode, weights):
                entry = asdict(s)
                for o in entry["best"]:
                    price = prices.get(o["name"]) if prices else None
                    o["price"] = prices.describe(price) if price else None
                sockets.append(entry)
            return {"slots": [asdict(p) | {"category": _gear_category(items[p.slot]), "uncertain": p.uncertain, "prefixes": p.count("Prefix"),
                                           "suffixes": p.count("Suffix")} for p in plans],
                    "craftPath": path, "sockets": sockets,
                    "prices": {"league": prices.league} if prices else None}

        return _json(session.cached(("gear", mode), compute))


# ---- an equipped item's quality, catalyst, rune sockets and runes: edits of the plan, by the game's rules ----

def _gear_info(slot: str) -> dict:
    """The item in the slot with its quality, sockets and runes, and every augment that fits it - each with why the
    game would refuse it in a socket (analysis.sockets.refusal: another socket's rune counts for "one per item")."""
    e = session.engine
    item = next((i for i in e.equipped_item_details() if i["slot"] == slot), None)
    if item is None:
        raise HTTPException(400, f"в слоте {slot} ничего не надето")
    info = e.socket_info(slot)
    level, cls = session.level or 1, e.info()["class"]
    options = [o | {"refused": rune_refusal(o, info, [], level, cls)} for o in info["options"] if adds_stats(o)]
    options.sort(key=lambda o: (o["refused"] is not None, o["name"]))
    lines = [l["line"] for k in ("enchant", "implicit", "runes", "explicit") for l in item[k]]
    top = quality.max_quality(lines)
    catalyst = quality.takes_catalyst(info["itemType"], lines)
    return {"slot": slot, "item": item, "quality": info["quality"], "hasQuality": info["hasQuality"],
            "maxQuality": top if info["hasQuality"] else 0, "sockets": info["sockets"],
            "takesCatalyst": catalyst, "maxCatalystQuality": top if catalyst else 0,
            "catalyst": quality.CATALYSTS[info["catalyst"] - 1][0] if info["catalyst"] else "",
            "catalystQuality": info["catalystQuality"] if info["catalyst"] else 0,
            "catalysts": [{"name": n, "kind": k} for n, k, _ in quality.CATALYSTS] if catalyst else [],
            "socketLimit": max(info["socketLimit"], info["sockets"]), "runes": info["runes"],
            "corrupted": info["corrupted"], "rarity": info["rarity"], "options": options}


@app.get("/api/gear/item")
def gear_item(slot: str, build: str | None = None):
    with session.lock:
        session.require(build)
        return _json(_gear_info(slot) | {"plan": _plan_view()})


class GearEdit(BaseModel):
    """The item in `slot` with this quality, this many rune sockets and these runes (a name or "None" per socket),
    this catalyst (its name, "": none) at this quality; None: as it is."""
    slot: str
    quality: int | None = None
    sockets: int | None = None
    runes: list[str] | None = None
    catalyst: str | None = None
    catalyst_quality: int | None = None


def _gear_text(req: GearEdit) -> tuple[dict, str]:
    """The item's info and its edited text, if the game allows the edit: a corrupted item keeps its quality,
    catalyst and sockets and takes only the augments made for it; quality up to the item's maximum
    (poe2lab.quality); a catalyst on jewellery only; sockets added (never taken away) up to the base's limit; each
    rune one the item's type takes and the character can use, a one-per-item rune once."""
    info = _gear_info(req.slot)
    catalyst = info["catalyst"] if req.catalyst is None else req.catalyst
    cq = info["catalystQuality"] if req.catalyst_quality is None else req.catalyst_quality
    recatalysed = (catalyst, cq) != (info["catalyst"], info["catalystQuality"])
    same = lambda a, b: a is None or a == b  # noqa: E731
    if info["corrupted"] and (recatalysed or not (same(req.quality, info["quality"]) and same(req.sockets, info["sockets"]))):
        raise HTTPException(400, "предмет с порчей не изменить: ни качество, ни катализатор, ни гнёзда")
    if req.quality is not None and req.quality != info["quality"]:
        if not info["hasQuality"]:
            raise HTTPException(400, "у этого предмета нет качества")
        if not 0 <= req.quality <= info["maxQuality"]:
            raise HTTPException(400, f"качество этого предмета — от 0 до {info['maxQuality']}%")
    if recatalysed:
        if not info["takesCatalyst"]:
            raise HTTPException(400, "катализатор применяют к кольцам и амулетам")
        try:
            quality.catalyst_index(catalyst)
        except ValueError:
            raise HTTPException(400, f"нет такого катализатора: {catalyst}")
        if not 0 <= cq <= info["maxCatalystQuality"]:
            raise HTTPException(400, f"качество катализатора — от 0 до {info['maxCatalystQuality']}%")
        if not catalyst:
            cq = 0
    sockets = info["sockets"] if req.sockets is None else req.sockets
    if sockets < info["sockets"]:
        raise HTTPException(400, "гнездо для руны из предмета не убрать")
    if sockets > info["socketLimit"]:
        raise HTTPException(400, f"у этой базы не больше {info['socketLimit']} гнёзд для рун")
    runes = list(info["runes"]) if req.runes is None else list(req.runes)
    runes = (runes + ["None"] * sockets)[:sockets]
    by_name = {o["name"]: o for o in info["options"]}
    level, cls = session.level or 1, session.engine.info()["class"]
    for i, name in enumerate(runes):
        was = info["runes"][i] if i < len(info["runes"]) else "None"
        if name == "None" and was != "None":
            raise HTTPException(400, "руну из гнезда не вынуть — только заменить другой")
        if name in ("None", was):
            continue  # an empty socket, or the rune already there
        opt = by_name.get(name)
        if opt is None:
            raise HTTPException(400, f"{name} в этот предмет не вставить")
        why = rune_refusal(opt, info, runes[:i] + runes[i + 1:], level, cls)
        if why:
            raise HTTPException(400, {
                "class": f"{name} — только для класса {why.get('class')}",
                "unique": f"{name} не вставить в уникальный предмет",
                "corrupted": f"{name} не вставить в осквернённый предмет",
                "level": f"{name} требует {why.get('level')} уровня персонажа",
                "limit": f"{name} — не больше одной в предмете",
            }[why["code"]])
    old = (quality.catalyst_index(info["catalyst"]), info["catalystQuality"])
    new = (quality.catalyst_index(catalyst), cq)
    text = _errors(lambda: session.engine.edit_item(req.slot, req.quality, sockets, runes, *new))
    if new != old:
        item = info["item"]
        text = quality.recatalyse(text, [l["line"] for l in item["explicit"]], session.db(), item["tags"],
                                  item["itemLevel"] or 100, old, new)
    return info, text


@app.post("/api/gear/preview")
def gear_preview(req: GearEdit):
    """The item as it would be, and what it changes against the item as it is."""
    with session.lock:
        session.require()
        _, text = _gear_text(req)
        e, cfg = session.engine, session.profile.config()
        after = e.what_if(config=cfg, replace_item=(req.slot, text), keep_quality=True)
        return _json({"item": _errors(lambda: e.parse_item(text)) | {"slot": req.slot},
                      "change": metric_changes(after, e.what_if(config=cfg))})


@app.post("/api/gear/set")
def gear_set(req: GearEdit):
    """The edit onto the build's item - an edit of the plan."""
    with session.lock:
        session.require()
        info, text = _gear_text(req)
        _plan_start()
        session.plan["items"].setdefault(req.slot, session.engine.item_text(req.slot))
        session.engine.equip_item(req.slot, text, exact=True)
        new = session.engine.socket_info(req.slot)
        session.plan["log"].append({
            "action": "item", "target": req.slot, "item": info["item"]["name"],
            "quality": [info["quality"], new["quality"]] if new["quality"] != info["quality"] else None,
            "sockets": [info["sockets"], new["sockets"]] if new["sockets"] != info["sockets"] else None,
            "catalyst": ([quality.CATALYSTS[new["catalyst"] - 1][0] if new["catalyst"] else "", new["catalystQuality"]]
                         if (new["catalyst"], new["catalystQuality"]) != (quality.catalyst_index(info["catalyst"]),
                                                                        info["catalystQuality"]) else None),
            "added": [r for i, r in enumerate(new["runes"]) if r != "None" and
                      r != (info["runes"][i] if i < len(info["runes"]) else "None")]})
        _plan_changed()
        return _json(_gear_info(req.slot) | {"plan": _plan_view()})


# ---- an item of one's own choosing for a slot: made on a base, a unique or pasted; tried on, then worn ----

def _item_data() -> dict:
    return session.cached("item-data", lambda: session.engine.export_item_data())


def _slot_choice(slot: str) -> dict:
    """The bases the slot takes (with what the page shows of each) and the uniques on them."""
    def compute():
        names = set(session.engine.slot_bases(slot))
        bases = sorted(itemcraft.endgame_bases([b for b in _item_data()["bases"] if b["name"] in names]),
                       key=lambda b: (b["type"], b["subType"], -b["level"], b["name"]))
        uniques = sorted(({"name": u["name"], "base": u["base"], "lines": u["lines"], "level": u["level"],
                           "raw": u["raw"], "ranged": any(jewelcraft.RANGE.search(l) for l in u["lines"])}
                          for u in session.cached("unique-catalog", session.engine.unique_catalog) if u["base"] in names),
                         key=lambda u: (u["name"], u["base"]))
        return {"bases": bases, "uniques": uniques}
    return session.cached(("slot-choice", slot), compute)


def _slot_advice(slot: str) -> dict:
    """The slot's advice (poe2lab.analysis.slotadvice), computed once. A build alone: on itself, the end game's bases.
    A player's character goes toward its build: the advice is the guide's - what the build needs, of every base of
    the slot the character can wear at its level (a levelling one too) - and its best items tried on the character
    against what it wears."""
    e, cfg = session.engine, session.profile.config()

    def compute():
        if session.main is None:
            return slotadvice.advise(e, session.db(), cfg, slot, _slot_choice(slot)["bases"], e.equipped_bases().get(slot),
                                     main_socket_group=_damage_group(e, cfg))
        _, ref, rbp = _reference(RECORDED)
        rcfg = MapProfile(rage=rbp.rage, mana_sustained=rbp.mana_sustained).config()
        g = session.cached(("guide-damage-group",), lambda: main_group(ref, ref.skill_groups(), ref.skill_damage(rcfg)))
        names = set(e.slot_bases(slot))
        mine = e.equipped_bases().get(slot)
        return slotadvice.advise(ref, session.db(), rcfg, slot, [b for b in _item_data()["bases"] if b["name"] in names],
                                 ref.equipped_bases().get(slot) or mine,
                                 main_socket_group=None if g is None or g["main"] else g["index"], level=session.level,
                                 player=(e, cfg, _damage_group(e, cfg), mine))
    return session.cached(("slot-advice", slot), compute)


def _advice_item(slot: str, mode: str) -> tuple[dict, dict, list]:
    """The advice's best item for `mode`: the advice, its base and its mods, the ones worth most first."""
    a = _slot_advice(slot)
    b = (a.get("best") or {}).get(mode)
    if not b:
        raise HTTPException(404, "для этого слота нет лучшей вещи в таком режиме")
    base = next((x for x in _item_data()["bases"] if x["name"] == a["base"]), None)
    if base is None:
        raise HTTPException(404, f"нет базы {a['base']!r}")
    worth = {m["id"]: slotadvice.MODES[mode](m["dps"], m["ehp"]) for m in a["mods"]}
    by_id = {m.id: m for m in session.db().mods}
    mods = [(by_id[i], worth.get(i, 0.0)) for i in sorted(b["picks"], key=lambda i: -worth.get(i, 0.0)) if i in by_id]
    return a, base, mods


@app.get("/api/gear/advice")
def gear_advice(slot: str, build: str | None = None):
    """What matters in the slot for this build: each mod its base rolls priced in a good item, the best items made
    of them against the worn one, and why (poe2lab.analysis.slotadvice)."""
    with session.lock:
        session.require(build)
        return _json(_slot_advice(slot))


@app.get("/api/gear/advice/craft")
def gear_advice_craft(slot: str, mode: str = "damage", need: int = 3, grade: str | None = None,
                      quality: str = "good", main: bool = True, build: str | None = None):
    """How to craft the advice's best item: `need` of its mods (the ones worth most first) from a white or blue base
    of its kind, the strategies with their chance and currency (perfect orbs from item level 65 by default)."""
    if mode not in slotadvice.MODES:
        raise HTTPException(400, f"неизвестная цель {mode!r}")
    top_tiers = crafting.QUALITY_TIERS.get(quality, crafting.QUALITY_TIERS["good"])
    with session.lock:
        session.require(build)
        e = session.engine
        a, base, mods = _advice_item(slot, mode)
        if grade is None:
            grade = "perfect" if a["itemLevel"] >= 65 else ""
        grade_ = {"greater": "Greater ", "perfect": "Perfect "}.get(grade.lower(), "")

        def compute():
            db = session.db()
            targets = crafting.targets_of(db, [m for m, _ in mods], base["tags"], a["itemLevel"], top_tiers=top_tiers)
            return {"slot": slot, "mode": mode} | _craft_ways(e, db, a["base"], base["type"], base["tags"], a["itemLevel"],
                                                              targets, need, grade_, main)
        return _json(session.cached(("advice-craft", slot, mode, need, grade_, top_tiers, main), compute))


TRADE_UNITS = {"exalted", "divine", "chaos", "alch", "annul", "regal", "vaal", "aug", "transmute", "mirror"}


class AdviceMarket(BaseModel):
    currency: str | None = None
    slot: str
    mode: str = "damage"
    status: str = trade.DEFAULT_STATUS


@app.post("/api/gear/advice/market")
def gear_advice_market(req: AdviceMarket):
    """What an item like the advice's best one costs on the trade site: one search for its four mods worth most (the
    low roll of a good tier each; fewer of them when nothing has them all), each listing put on the build by PoB."""
    if req.mode not in slotadvice.MODES:
        raise HTTPException(400, f"неизвестная цель {req.mode!r}")
    if req.status not in trade.STATUSES:
        raise HTTPException(400, f"продавцы: {' или '.join(trade.STATUSES)}, а не {req.status!r}")
    with session.lock:
        session.require()
        e, prof = session.engine, session.profile
        a, base, mods = _advice_item(req.slot, req.mode)
        cat = trade.category(base["type"], base["tags"])
        if cat is None:
            raise HTTPException(400, "такую вещь на рынке не ищу")
        prices = session.prices()
        league = prices.league if prices else (session.bp.league or "Standard")
        level = int(e.info()["level"] or 1)
        cfg, weights = prof.config(), defence_weights(survivable_hits(e, prof))
        filters = trade.item_mods(session.db(), mods, base["tags"], level)
        bare = e.what_if(config=cfg, remove_slot=req.slot)
        attributes = {k.lower(): bare.get(k, 0) for k in ("Str", "Dex", "Int")}
    if not filters:
        raise HTTPException(400, "у модов этой вещи нет фильтров на сайте торговли")
    searches = _trade_searches(league, [q for q in trade.queries(filters, cat, level, attributes, req.status)
                                        if q["kind"] == "key"], req.currency)
    with session.lock:
        session.require()
        _trade_score(e, cfg, req.slot, searches, prices, req.mode, weights, 0.0)
    return _json({"slot": req.slot, "mode": req.mode, "league": league, "status": req.status, "searches": searches})


@app.get("/api/gear/create")
def gear_create(slot: str, build: str | None = None):
    """What an item for the slot can be: the bases it takes, their uniques, the rarities' limits."""
    with session.lock:
        session.require(build)
        c = _slot_choice(slot)
        return _json({"slot": slot, "bases": c["bases"], "uniques": [{k: v for k, v in u.items() if k != "raw"}
                                                                      for u in c["uniques"]],
                      "limits": itemcraft.LIMITS, "itemLevel": itemcraft.DEFAULT_ITEM_LEVEL,
                      "itemLevels": itemcraft.ITEM_LEVELS,
                      "maxQuality": quality.DEFAULT_MAX})


def _base(slot: str, name: str) -> dict:
    base = next((b for b in _slot_choice(slot)["bases"] if b["name"] == name), None)
    if base is None:
        raise HTTPException(400, f"{name} не встаёт в слот {slot}")
    return base


@app.get("/api/gear/mods")
def gear_mods(slot: str, base: str, item_level: int = itemcraft.DEFAULT_ITEM_LEVEL):
    """The mod families the base rolls, each with its tiers (T1 first) and whether the item level lets it roll."""
    with session.lock:
        session.require()
        b = _base(slot, base)
        return _json({"base": b, "families": itemcraft.families(session.db(), b["tags"], item_level)})


class ItemMake(BaseModel):
    """An item for `slot`, one of: `unique` (its name; `base` too when it comes on several) rolled at `roll`, one
    made on `base` (rarity, item level, mods [{"id": a tier's id, "roll"}], quality, the implicit's roll), or
    `text` copied from the game, Russian or English, or PoB's."""
    slot: str
    text: str = ""
    unique: str = ""
    base: str = ""
    rarity: str = "rare"
    item_level: int = itemcraft.DEFAULT_ITEM_LEVEL
    mods: list[dict] = []
    quality: int | None = None
    implicit_roll: float = 0.5
    roll: float = 0.5
    breakeven: str | None = None  # a mod line of the item: how low it may roll and the item still not lose


def _made_item(req: ItemMake) -> tuple[str, bool]:
    """The item's text and whether its quality is as written (one made here)."""
    try:
        if req.unique:
            u = next((u for u in _slot_choice(req.slot)["uniques"]
                      if u["name"] == req.unique and req.base in ("", u["base"])), None)
            if u is None:
                raise HTTPException(400, f"{req.unique} не встаёт в слот {req.slot}")
            return jewelcraft.rolled_unique(u, req.roll, session.engine.resolve_ranges), False
        if req.base:
            b = _base(req.slot, req.base)
            fams = itemcraft.families(session.db(), b["tags"], req.item_level)
            q = None
            if b["quality"]:
                q = quality.DEFAULT_MAX if req.quality is None else req.quality
                if not 0 <= q <= quality.DEFAULT_MAX:
                    raise HTTPException(400, f"качество — от 0 до {quality.DEFAULT_MAX}%")
            return itemcraft.make(b, req.rarity, req.item_level, req.mods, fams, q, req.implicit_roll,
                                  session.engine.resolve_ranges), True
    except itemcraft.CraftError as err:
        raise HTTPException(400, str(err))
    if not req.text.strip():
        raise HTTPException(400, "нет вещи: создай её, выбери уникальную или вставь текст")
    return _english_item(req.text), False


def _checked_item(req: ItemMake) -> tuple[str, bool]:
    text, exact = _made_item(req)
    if not _errors(lambda: session.engine.item_fits(req.slot, text)):
        item = _errors(lambda: session.engine.parse_item(text))
        raise HTTPException(400, f"{item['baseName'] or item['name']} не встаёт в слот {req.slot}")
    return text, exact


@app.post("/api/gear/try")
def gear_try(req: ItemMake):
    """The item tried on in the slot: its text and lines, and the comparison with the slot's item; with
    `breakeven`, how far that mod line may fall and the item still be no worse than the worn one."""
    with session.lock:
        session.require()
        text, exact = _checked_item(req)
        e, cfg = session.engine, session.profile.config()
        result = asdict(_errors(lambda: compare(e, cfg, req.slot, text, keep_quality=exact,
                                                main_socket_group=_damage_group(e, cfg))))
        if req.breakeven and req.breakeven.strip():
            res = _errors(lambda: breakeven(e, cfg, req.slot, text, req.breakeven.strip()))
            result["breakeven"] = None if res is None else {"factor": res[0], "line": res[1]}
        if req.slot.startswith("Weapon"):  # a weapon: each skill's damage with it, at a glance
            result["skills"] = _skills_with(e, cfg, req.slot, text, exact)
        return _json(result | {"text": text, "item": _errors(lambda: e.parse_item(text))})


def _damage_group(e, cfg: dict) -> int | None:
    """The skill an item's damage is compared on: the build's main one when PoB gives it damage, else the strongest
    one the player uses (a main skill triggered by something else - Elemental Expression - has none in PoB)."""
    rows = session.cached(("skill-numbers",), lambda: e.skill_damage(cfg))
    g = main_group(e, e.skill_groups(), rows)
    return None if g is None or g["main"] else g["index"]


WEAPON_SKILLS = 6  # the build's skills with the most damage shown for a weapon tried on


def _skills_with(e, cfg: dict, slot: str, text: str, exact: bool) -> list[dict]:
    """The damage of the build's skills now and with the item in the slot: the ones with the most damage, one per
    socket group (a skill the weapon cannot use drops to 0)."""
    rows = session.cached(("skill-numbers",), lambda: e.skill_damage(cfg))
    out, groups = [], set()
    for r in rows:
        if r["dps"] < 1 or r["group"] in groups:
            continue
        groups.add(r["group"])
        o = e.what_if(config=cfg, main_socket_group=r["group"], replace_item=(slot, text), keep_quality=exact)
        out.append({"name": r["name"], "now": r["dps"], "with": o.get("CombinedDPS", 0.0)})
        if len(out) >= WEAPON_SKILLS:
            break
    return out


@app.post("/api/gear/equip")
def gear_equip(req: ItemMake):
    """The item worn in the slot - an edit of the plan."""
    with session.lock:
        session.require()
        text, exact = _checked_item(req)
        e = session.engine
        old = next((i for i in e.equipped_item_details() if i["slot"] == req.slot), None)
        _plan_start()
        session.plan["items"].setdefault(req.slot, e.item_text(req.slot) if old else None)
        e.equip_item(req.slot, text, exact=exact)
        new = next(i for i in e.equipped_item_details() if i["slot"] == req.slot)
        session.plan["log"].append({"action": "item", "target": req.slot, "item": new["name"],
                                    "worn": old["name"] if old else None})
        _plan_changed()
        return _json({"plan": _plan_view()})


@app.get("/api/plan")
def plan_view(build: str | None = None):
    """The plan of edits (tree, jewels, gems, gear) against the build, or null."""
    with session.lock:
        session.require(build)
        return _json(_plan_view())


@app.get("/api/unmodeled")
def unmodeled_view(build: str | None = None):
    """What PoB does not count that moves damage or effective life a lot (each line priced by PoB as it reads it),
    and the corrections the player made, each with what it changes."""
    with session.lock:
        session.require(build)

        def compute():
            e, cfg = session.engine, session.profile.config()
            m = session.cached("mechanics", lambda: collect_mechanics(e, _game_texts("ru")))
            group = _counted_group(e, cfg)
            corrections = session.bp.corrections if session.bp else []
            effects = unmodeled.corrections_effect(e, CORRECTION_BLOCK, [c.line for c in corrections], cfg, group)
            rows = [{"index": i, "mod": c.mod, "line": c.line, "source": c.source, "uptime": c.uptime,
                     "confirmed": c.confirmed, "changes": ch} for i, (c, ch) in enumerate(zip(corrections, effects))]
            # a line the player already corrected is not offered again
            out = unmodeled.estimates(e, m.gaps, cfg, group, unmodeled.covered_by(corrections), _actives(e))
            return {"corrections": rows, **out, "big_pct": unmodeled.BIG}

        return _json(session.cached("unmodeled", compute))


def _counted_group(e, cfg: dict) -> int:
    """The socket group the damage is counted on, by its index (the main one included: _damage_group gives None
    for it, and a line of the main skill must not read as another skill's)."""
    return _damage_group(e, cfg) or e.info()["mainSocketGroup"]


def _actives(e) -> dict[int, list[dict]]:
    rows = session.cached(("skill-numbers",), lambda: e.skill_damage(session.profile.config()))
    return unmodeled.actives_by_damage(e.skill_groups(), rows)


class UnmodeledTry(BaseModel):
    key: str  # the line's "where: text", as /api/unmodeled lists it
    values: dict = {}  # the player's numbers for the line's model (unmodeled.model_for)
    uptime: float = 1.0


@app.post("/api/unmodeled/try")
def unmodeled_try(req: UnmodeledTry, build: str | None = None):
    """A line PoB cannot count, counted with the player's numbers: the PoB line it makes and what it would change
    (nothing is saved: the player then adds it as a correction)."""
    with session.lock:
        session.require(build)
        e, cfg = session.engine, session.profile.config()
        m = session.cached("mechanics", lambda: collect_mechanics(e, _game_texts("ru")))
        gap = next((g for g in m.gaps if f"{g.where}: {g.text}" == req.key), None)
        if gap is None:
            raise HTTPException(404, "такой строки в билде нет")
        group = _counted_group(e, cfg)
        model = unmodeled.model_for(gap, _actives(e), e.can_parse_mod)
        line = unmodeled.line_for(model, req.values, e, cfg, group)
        if not line:
            return _json({"line": None, "model": model})
        if not e.can_parse_mod(line):
            raise HTTPException(400, f"PoB не понимает строку: {line}")
        own = model["group"] if model.get("skill") else None
        source = unmodeled.ARMOUR_KEY if model["kind"] == "armour" else req.key
        return _json({"line": line, "model": model, "source": source}
                     | unmodeled.try_line(e, line, max(0.0, min(1.0, req.uptime)), cfg, group, own))


def _conditions():
    """The build's conditions (poe2lab.analysis.conds), the session's lock held by the caller."""
    def compute():
        e, cfg = session.engine, session.profile.config()
        # the report worked the conditions out already when it is there
        done = next((v for k, v in session.cache.items() if isinstance(k, tuple) and k[0] == "report"), None)
        impacts = done["conditions"] if done else [asdict(c) for c in audit_conditions(e, cfg)]
        gaps = session.cached("mechanics", lambda: collect_mechanics(e, _game_texts("ru"))).gaps
        boss = str(cfg.get("enemyIsBoss") or "None") != "None"
        answers = (_profile_raw().get("conditions") or {}) if _profile_path().exists() else {}
        return conds.view(impacts, e.condition_sources(), e.what_if(config=cfg), answers, gaps, boss)

    return _json(session.cached("conditions", compute))


@app.get("/api/conditions")
def conditions_view(build: str | None = None):
    """The build's conditions: each with what it moves, where it comes from, the share of the fight it holds and the
    damage with every condition at its share."""
    with session.lock:
        session.require(build)
        return _conditions()


class ConditionAnswer(BaseModel):
    var: str
    share: float | None = None  # 0..1, None: the program's estimate again


@app.post("/api/conditions")
def conditions_answer(req: ConditionAnswer, build: str | None = None):
    """The player's share of the fight a condition holds, kept in the build profile: every line that waits for it
    takes it."""
    if req.share is not None and not 0 <= req.share <= 1:
        raise HTTPException(400, "доля — от 0 до 1")
    with session.lock:
        session.require(build)
        path = _profile_path()
        raw = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        answers = dict(raw.get("conditions") or {})
        if req.share is None:
            answers.pop(req.var, None)
        else:
            answers[req.var] = round(req.share, 3)
        raw["conditions"] = answers
        journal.write_atomic(path, json.dumps(raw, ensure_ascii=False, indent=2))
        session.cache.pop("conditions", None)
        return _conditions()


@app.get("/api/mechanics")
def mechanics(build: str | None = None):
    with session.lock:
        session.require(build)
        m = session.cached("mechanics", lambda: collect_mechanics(session.engine, _game_texts("ru")))
        return _json({"gaps": m.gaps, "skills": m.skills, "uniques": m.uniques})


def _currency_rates(book):
    """Units per Divine Orb. No estimate when the market has no quote."""
    rates = {"divine": 1, "exalted": book.exalted_per_divine}
    names = {"alch":"Orb of Alchemy", "annul":"Orb of Annulment", "aug":"Orb of Augmentation",
             "transmute":"Orb of Transmutation", "mirror":"Mirror of Kalandra"}
    for unit in TRADE_UNITS - rates.keys():
        quote = book.prices.get(unit) or book.get(names.get(unit, unit + " orb"))
        if quote and quote.divine > 0:
            rates[unit] = 1 / quote.divine
    return rates


def _unique_prices() -> dict:
    """Uniques' prices on poe.ninja in the chosen league (empty without a connection)."""
    prices = session.prices()
    if prices is None:
        return {}
    try:
        names = session.cached(("unique-prices", prices.league), lambda: ninja.unique_prices(prices.league))
    except OSError:
        return {}
    return {"league": prices.league, "exaltedPerDivine": prices.exalted_per_divine, "rates": _currency_rates(prices), "byName": names}


@app.get("/api/skills")
def skills_view(view: str = "build", scope: str = "level", build: str | None = None, of: str | None = None,
                peers: bool = False):
    """The build's skills: each with its support gems and the links between skills ("build"), or when each gem can
    be had and what to socket meanwhile while levelling ("leveling"; of="target": the levelling of the build's
    target - the guide the player follows)."""
    if view not in ("build", "leveling", "uniques", "supports", "explain", "roles"):
        raise HTTPException(400, f"неизвестный вид {view!r}")
    cohort, counts = None, {}
    if view == "uniques" and peers:
        with session.lock:
            session.require(build)
            original = session.engine
            asc = original.info()["ascendancy"]
            skill = (original.main_skill() or "").removeprefix("Load ")
            league = ninja.chosen_league() or session.bp.league or None
        cohort = {"asc": asc, "skill": skill, "total": 0, "league": league, "status": "missing"}
        if asc and skill:
            try:
                found = ladder.search(asc, league, skills=[skill])
                if league and league != found["league"]:
                    raise ValueError("League unavailable")
                counts = {k:v for k,v in found["items"].items() if v > 0 and not k.startswith(("Rare ", "Magic ", "Normal "))}
                cohort.update(total=found["total"], league=found["league"], status="ok" if counts else "empty")
            except (OSError, ValueError, StopIteration, KeyError, IndexError):
                cohort.update(status="offline")
    with session.lock:
        session.require(build)
        e, cfg = session.engine, session.profile.config()
        if cohort and original is not e:
            raise HTTPException(409, "Билд изменился / Build changed")
        if view == "roles":
            # what each skill does for the main one (poe2lab.analysis.skills.roles); of="guide": the guide's skills
            if of == "guide" and session.main is not None:
                def guide_roles():
                    _, ref, rbp = _reference(RECORDED)
                    rcfg = MapProfile(rage=rbp.rage, mana_sustained=rbp.mana_sustained).config()
                    rows = ref.skill_damage(rcfg)
                    return skill_roles(ref, rcfg, rows, trigger_view(ref, rcfg, rows))
                return _json(session.cached(("skill-roles", "guide"), guide_roles))
            numbers = session.cached(("skill-numbers",), lambda: e.skill_damage(cfg))
            view_ = session.cached(("triggers",), lambda: trigger_view(e, cfg, numbers))
            return _json(session.cached(("skill-roles",), lambda: skill_roles(e, cfg, numbers, view_)))
        if view in ("build", "uniques"):
            m = session.cached("mechanics", lambda: collect_mechanics(e, _game_texts("ru")))
            data = session.cached(("skills", "build"), lambda: skill_build_view(
                e, cfg, e.mechanics_raw(_game_texts("ru")), m.uniques,
                [asdict(g) for g in m.gaps if g.source == "item"]))
            if view == "uniques":
                # levelling: what a character of about this level can wear; on maps every unique
                cap = session.level + 5 if scope == "level" and session.level and session.level < 65 else None
                view_data = data
                key = ("skills", "uniques", cap)
                if counts:
                    key += (hashlib.sha256(json.dumps(counts, sort_keys=True).encode()).hexdigest(),)
                data = session.cached(key, lambda: suggest_uniques(e, cfg, view_data, cap, counts))
                if cohort:
                    cohort["counts"] = {u["name"]: counts.get(u["name"], 0) for u in data["suggestions"]}
                data = data | {"level": session.level, "prices": _unique_prices(), "cohort": cohort}
        elif view == "explain":
            # how the build works: the main skill's crit, its mana, the meta gems (poe2lab.analysis.explain); next to
            # the guide's crit when the player's character is in the build
            if of == "guide" and session.main is not None:  # the guide the player's character follows
                def guide_explained():
                    _, ref, rbp = _reference(RECORDED)
                    rcfg = MapProfile(rage=rbp.rage, mana_sustained=rbp.mana_sustained).config()
                    return explain_build(ref, rcfg, ref.skill_damage(rcfg))
                return _json(session.cached(("explain", "guide"), guide_explained) | {"guide": None})
            numbers = session.cached(("skill-numbers",), lambda: e.skill_damage(cfg))
            data = session.cached(("explain",), lambda: explain_build(e, cfg, numbers, session.level))
            guide = None
            if session.main is not None:
                def guide_crit():
                    _, ref, rbp = _reference(RECORDED)
                    rcfg = MapProfile(rage=rbp.rage, mana_sustained=rbp.mana_sustained).config()
                    return {"skill": ref.main_skill(), "crit": ref.what_if(config=rcfg).get("CritChance", 0.0)}
                guide = session.cached(("explain-guide",), guide_crit)
            return _json(data | {"guide": guide})
        elif view == "supports":
            # supports worth more than each skill's weakest, among those the character can have at its level
            data = session.cached(("skills", "supports"), lambda: better_supports(e, cfg, session.level))
            return _json({"skills": data, "level": session.level})
        elif of == "target":
            name = session.bp.target
            if not name:
                raise HTTPException(400, "у билда нет цели: её выбирают во вкладке «Профиль»")
            _, engine, bp = _reference(name)
            profile = MapProfile.for_level(engine.info()["level"], rage=bp.rage, mana_sustained=bp.mana_sustained)
            data = session.cached(("skills", "leveling", "target", name),
                                  lambda: skill_leveling_view(engine, profile.config(), levels=_guide_levels(bp))) | {"of": name}
        else:
            # levelling is a league starter's (the players' guides and videos): its gems step by step; the supports
            # PoB ranks for the build's own skills only for a class no starter is known for
            starter = _leveling_starter()
            data = session.cached(("skills", "leveling", starter and starter["id"]),
                                  lambda: skill_leveling_view(e, cfg, levels=_guide_levels(session.bp),
                                                              rank=starter is None)) | {"starter": starter}
        if view == "build":
            # gem edits are edits of the plan; each skill's own damage, crit, speed (crit is a skill's own in the game)
            numbers = session.cached(("skill-numbers",), lambda: e.skill_damage(cfg))
            # how often the triggered skills go off, which PoB does not count (poe2lab.analysis.triggers)
            data = data | {"plan": _plan_view(), "numbers": numbers,
                           "triggers": session.cached(("triggers",), lambda: trigger_view(e, cfg, numbers))}
        return _json(data)


def _build_stamp(name: str) -> str:
    """Another build's files as they are now: a result against it holds while they do (the open build's own are in
    Session._state_of)."""
    if name == RECORDED:
        return ""
    path = resolve_build(name)
    h = hashlib.sha256()
    for f in (path, PROJECT_BUILDS / f"{path.stem}.profile.json"):
        h.update(f.read_bytes() if f.is_file() else b"-")
    return h.hexdigest()[:16]


def _reference(name: str):
    """The reference build, kept loaded in its own engine while it is in use: `@build` - the open build as its
    file records it (the guide the player's character follows, the gear before the plan's edits) - or another
    build of the list."""
    if name == session.path.stem:
        raise HTTPException(400, "эталон — это другой билд, не открытый")
    if session.ref is None or session.ref[0] != name:
        session.ref = None  # free the previous reference first
        path = session.path if name == RECORDED else resolve_build(name)
        engine, bp = _errors(lambda: open_build(path))
        if name == RECORDED and not bp.damage_mix and session.bp.damage_mix:
            # the guide counted like the character: the same skills weighed the same (the dummy's default mix)
            bp.damage_mix = session.bp.damage_mix
            apply_damage_mix(engine, bp.damage_mix)
        session.ref = (name, engine, bp)
    return session.ref


@app.get("/api/tree")
def tree(mode: str = "balanced", points: int = 6, build: str | None = None):
    if mode not in MODES:
        raise HTTPException(400, f"неизвестная цель {mode!r}")
    with session.lock:
        session.require(build)
        points = max(1, min(points, 10))
        result = session.cached(("tree", mode, points), lambda: analyse_tree(
            session.engine, session.profile, mode=mode, max_points=points))
        return _json(result | {"plan": _plan_view(), "points": session.engine.points_budget()})


@app.get("/api/tree/packages")
def tree_packages(mode: str = "balanced", build: str | None = None):
    """Each mechanic's best notables taken together (rage, charges, crit, ailments...): what they give as one."""
    if mode not in MODES:
        raise HTTPException(400, f"неизвестная цель {mode!r}")
    with session.lock:
        session.require(build)
        return _json(session.cached(("tree-packages", mode), lambda: mechanic_packages(
            session.engine, session.profile, mode=mode)))


@app.get("/api/tree/graph")
def tree_graph(build: str | None = None):
    """The passive tree to draw: nodes with positions, links and what is allocated (the plan's edits included)."""
    with session.lock:
        session.require(build)
        edits = len(session.plan["log"]) if session.plan else -1
        return _json(session.cached(("tree-graph", edits), _tree_graph_with_icons))


@app.get("/api/tree/impact")
def tree_impact(node: int, build: str | None = None):
    """Isolate one passive, without changing the route, spending points or dropping dependent nodes."""
    with session.lock:
        session.require(build)
        edits = len(session.plan["log"]) if session.plan else -1
        graph = session.cached(("tree-graph", edits), _tree_graph_with_icons)
        target = next((n for n in graph["nodes"] if n["id"] == node), None)
        if not target or target["type"] in ("ClassStart", "AscendClassStart"):
            raise HTTPException(404, "Unknown passive")
        engine = session.engine
        pricing = session.cached(("impact-pricing", edits), lambda: Pricing(engine, session.profile))
        add, remove = ([], [node]) if target.get("alloc") else ([node], [])
        cfg, _ = pricing.of(add=add, remove=remove)
        before = session.cached(("impact-base", edits), lambda: engine.what_if(config=pricing.cfg))
        after = engine.what_if(config=cfg, add_nodes=add, remove_nodes=remove)
        keys = {"life": "Life", "mana": "Mana", "es": "EnergyShield", "armour": "Armour", "evasion": "Evasion",
                "Str": "Str", "Dex": "Dex", "Int": "Int", "spiritFree": "SpiritUnreserved"}
        flat = {key: round(after.get(stat, 0) - before.get(stat, 0)) for key, stat in keys.items()}
        return _json({"changes": metric_changes(after, before), "flat": {k: v for k, v in flat.items() if v}})


def _tree_graph_with_icons() -> dict:
    """Each node gets its own picture (by the icon path PoB keeps for it), when the icons are unpacked."""
    graph = session.engine.tree_graph()
    # a socket's jewel: its lines and what it does on the tree (a timeless jewel's conqueror, From Nothing...)
    effects = session.engine.jewel_effects()
    items = {s["node"]: s["item"] for s in session.engine.jewel_sockets() if s["item"]}
    for n in graph["nodes"]:
        if n.get("jewel") and n["id"] in items:
            it = items[n["id"]]
            n["jewel"]["lines"] = [m["line"] for m in it["implicit"] + it["explicit"]]
            n["jewel"]["effect"] = jewel_effects.describe(it, effects.get(n["id"]))
    have = {p.name for p in icons.ICONS.glob("*.png")} if icons.ICONS.is_dir() else set()
    for n in graph["nodes"]:
        file = icons._file_name(n.pop("icon")) if n.get("icon") else ""
        n["img"] = file if file in have else ""
        if n["img"]:
            n.pop("iconArt", None)
    return graph


TREE_DATA = gamedata.ROOT / "pob2" / "src" / "TreeData"
TREE_ART = re.compile(r"[\w-]+\.(?:dds\.zst|webp)")


@app.get("/api/tree/art/{version}/{file}")
def tree_art(version: str, file: str, request: Request):
    """One of PoB's tree textures (the game's art, zstd-packed DDS) as it is: the browser unpacks zstd itself
    (Content-Encoding), the page decodes the DDS. 406 for a browser without zstd: the page then draws without art."""
    if not re.fullmatch(r"[0-9]+_[0-9]+", version) or not TREE_ART.fullmatch(file):
        raise HTTPException(404, "нет такой текстуры")
    path = TREE_DATA / version / file
    if not path.is_file():
        raise HTTPException(404, "нет такой текстуры")
    if file.endswith(".webp"):
        return FileResponse(path, media_type="image/webp", headers={"Cache-Control": "max-age=604800"})
    if "zstd" not in request.headers.get("accept-encoding", ""):
        raise HTTPException(406, "браузер не распаковывает zstd")
    return FileResponse(path, media_type="application/octet-stream",
                        headers={"Content-Encoding": "zstd", "Cache-Control": "max-age=604800"})


@app.get("/api/ascendancy")
def ascendancy_view(mode: str = "balanced", build: str | None = None):
    """The ascendancy's allocated notables and the ones not taken, priced by PoB on the build."""
    if mode not in MODES:
        raise HTTPException(400, f"неизвестная цель {mode!r}")
    with session.lock:
        session.require(build)
        edits = len(session.plan["log"]) if session.plan else -1
        return _json(session.cached(("ascendancy", mode, edits),
                                    lambda: tree_ascendancy(session.engine, session.profile, mode)))


# ---- tree plans: edits of the passive tree in the engine only; the build file is never changed ----

def _plan_start():
    if session.plan is None:
        session.engine.tree_snapshot("plan-base")
        session.engine.skills_snapshot("plan-base")
        session.plan = {"budget": session.engine.tree_points(),
                        "base": session.engine.what_if(config=session.profile.config()), "log": [],
                        "items": {}}  # slot -> its item's text before the first edit (None: it was empty)


GAME_DATA_KEYS = ("db", "jewel-db", "unique-catalog", "jewel-catalog", "gem-catalog", "item-data")


def _plan_changed():
    """Every analysis now sees the planned tree: drop cached results (the game's data does not depend on it)."""
    session.cache = {k: v for k, v in session.cache.items() if k in GAME_DATA_KEYS}
    session.assistant = session.toolbox = None


def _plan_view() -> dict | None:
    if session.plan is None:
        return None
    now = session.engine.what_if(config=session.profile.config())
    return {"budget": session.plan["budget"], "used": session.engine.tree_points(), "log": session.plan["log"],
            "changes": metric_changes(now, session.plan["base"])}


class TreeEdit(BaseModel):
    id: int
    name: str = ""
    set: int = Field(0, ge=0, le=2)  # 0: the main tree, 1 and 2: weapon set I and II (PoB's allocation mode)


@app.post("/api/tree/add")
def tree_add(req: TreeEdit):
    with session.lock:
        session.require()
        _plan_start()
        names = _errors(lambda: session.engine.tree_add(req.id, req.set))
        session.plan["log"].append({"action": "add", "target": req.name, "nodes": names} | ({"set": req.set} if req.set else {}))
        _plan_changed()
        return _json(_plan_view())


class TreePackage(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=12)  # the package's notables, nearest first
    mechanic: str = Field(min_length=1, max_length=40)
    mode: str = "balanced"
    force: bool = False  # taken even when the trade does not pay


@app.post("/api/tree/package")
def tree_package(req: TreePackage):
    """A mechanic's package taken as one edit of the plan: on a full tree, the weakest branches given up for it -
    kept only when the build comes out ahead (else nothing changes and the answer says what it would have cost)."""
    if req.mode not in MODES:
        raise HTTPException(400, f"неизвестная цель {req.mode!r}")
    with session.lock:
        session.require()
        _plan_start()
        points = session.engine.points_budget()
        limit = max(points["total"], points["used"])  # what the level gives - or the tree as it is, if already over
        r = _errors(lambda: take_package(session.engine, session.profile, req.mode, req.ids, limit, force=req.force))
        if r["kept"]:
            target = "package:" + req.mechanic
            session.plan["log"].append({"action": "swap", "target": target, "removed": r["removed"], "added": r["added"]}
                                       if r["removed"] else {"action": "add", "target": target, "nodes": r["added"]})
            _plan_changed()
        return _json(r | {"plan": _plan_view()})


@app.post("/api/tree/remove")
def tree_remove(req: TreeEdit):
    with session.lock:
        session.require()
        _plan_start()
        names = _errors(lambda: session.engine.tree_remove(req.id, req.set))
        session.plan["log"].append({"action": "remove", "target": req.name, "nodes": names} | ({"set": req.set} if req.set else {}))
        _plan_changed()
        return _json(_plan_view())


@app.post("/api/tree/reset")
def tree_reset():
    with session.lock:
        session.require()
        if session.plan is not None:
            session.engine.tree_restore("plan-base")
            session.engine.skills_restore("plan-base")
            for slot, text in session.plan["items"].items():  # the jewels and gear as they were
                if text:
                    session.engine.equip_item(slot, text, exact=True)
                else:
                    session.engine.clear_slot(slot)
            session.plan = None
            _plan_changed()
        return {"ok": True}


# ---- jewels in the tree's sockets: put in, taken out - edits of the plan like the tree's own ----

def _jewel_slot(node: int) -> dict:
    socket = next((s for s in session.engine.jewel_sockets() if s["node"] == node), None)
    if socket is None:
        raise HTTPException(400, "это не взятое гнездо самоцвета: сначала возьми его на дереве")
    return socket


@app.get("/api/jewels")
def jewels(build: str | None = None):
    """The allocated jewel sockets, the jewel in each and what taking it out would cost (damage, defences)."""
    with session.lock:
        session.require(build)

        def compute():
            e, cfg = session.engine, session.profile.config()
            # the damage on the skill that has it (a main skill PoB gives none - Mirror of Refraction - shows nothing)
            group = _damage_group(e, cfg)
            base = e.what_if(config=cfg, main_socket_group=group)
            effects = e.jewel_effects()
            out = []
            for s in sorted(e.jewel_sockets(), key=lambda s: (not s["item"], s["near"])):
                if s["item"]:
                    # taken out for real: a timeless jewel's swaps and From Nothing's nodes go with it
                    with e.without_jewel(s["slot"]):
                        s["without"] = metric_changes(e.what_if(config=cfg, main_socket_group=group), base)
                    s["effect"] = jewel_effects.describe(s["item"], effects.get(s["node"]))
                out.append(s)
            return {"sockets": out}

        return _json(session.cached("jewels", compute))


def _jewel_catalog() -> dict:
    return session.cached("jewel-catalog", lambda: jewelcraft.catalog(
        session.engine.export_item_data(jewelcraft.MOD_SETS),
        session.cached("unique-catalog", session.engine.unique_catalog)))


@app.get("/api/jewels/catalog")
def jewel_catalog():
    """What a jewel can be made of, as the game makes them: the bases with the mods each rolls, the rarities' limits
    and the unique jewels (see poe2lab.jewelcraft)."""
    with session.lock:
        session.require()
        return _json(_jewel_catalog())


class JewelEdit(BaseModel):
    """A jewel for a socket (the node id), one of: `unique` (its name; `base` too when it comes on several) rolled
    at `roll`, one made on `base` (rarity, mods [{"id", "roll"}], corruption {"id", "roll"}) or `text` copied from
    the game, Russian or English, or PoB's."""
    node: int
    text: str = ""
    unique: str = ""
    base: str = ""
    rarity: str = "rare"
    mods: list[dict] = []
    corruption: dict | None = None
    roll: float = 0.5


def _jewel_text(req: JewelEdit) -> str:
    cat = _jewel_catalog()
    try:
        if req.unique:
            u = next((u for u in cat["uniques"] if u["name"] == req.unique and req.base in ("", u["base"])), None)
            if u is None:
                raise HTTPException(400, f"нет такого уникального самоцвета: {req.unique}")
            return jewelcraft.rolled_unique(u, req.roll, session.engine.resolve_ranges)
        if req.base:
            base = next((b for b in cat["bases"] if b["name"] == req.base), None)
            if base is None:
                raise HTTPException(400, f"на базе {req.base} самоцвет не создать: она бывает только уникальной")
            return jewelcraft.make(base, req.rarity, req.mods, req.corruption, session.engine.resolve_ranges)
    except jewelcraft.CraftError as err:
        raise HTTPException(400, str(err))
    if not req.text.strip():
        raise HTTPException(400, "нет самоцвета: выбери уникальный, создай или вставь текст")
    return _english_item(req.text, jewel=True)


def _jewel_checked(req: JewelEdit, socket: dict) -> tuple[str, dict]:
    """The jewel's text and how the page shows it, if the game would let it into this socket."""
    text = _jewel_text(req)
    item = _errors(lambda: session.engine.parse_item(text))
    if item["type"] != "Jewel":
        raise HTTPException(400, f"это не самоцвет: {item['baseName'] or item['name']}")
    if not session.engine.item_fits(socket["slot"], text):
        raise HTTPException(400, "в это гнездо такой самоцвет не встаёт (гнездо Лича — только простые не уникальные, "
                                 "зловещее — не уникальные)")
    limit = jewelcraft.limited_to(text)
    if limit is not None:
        name = item["name"].split(",")[0]
        held = sum(1 for s in session.engine.jewel_sockets()
                   if s["item"] and s["node"] != socket["node"] and s["item"]["name"].split(",")[0] == name)
        if held >= limit:
            raise HTTPException(400, f"«{name}» можно вставить не больше {limit}: он уже стоит в другом гнезде")
    return text, item


@app.post("/api/jewels/preview")
def jewel_preview(req: JewelEdit):
    """The jewel as it would be in the socket - its text, lines and what it changes against the socket as it is."""
    with session.lock:
        session.require()
        socket = _jewel_slot(req.node)
        text, item = _jewel_checked(req, socket)
        e, cfg = session.engine, session.profile.config()
        after = _errors(lambda: e.what_if(config=cfg, replace_item=(socket["slot"], text)))
        return _json({"text": text, "item": item, "change": metric_changes(after, e.what_if(config=cfg))})


@app.post("/api/jewels/set")
def jewel_set(req: JewelEdit):
    """A jewel into an allocated socket - an edit of the plan, like the tree's own."""
    with session.lock:
        session.require()
        socket = _jewel_slot(req.node)
        text, item = _jewel_checked(req, socket)
        _plan_start()
        session.plan["items"].setdefault(socket["slot"], session.engine.item_text(socket["slot"]) if socket["item"] else None)
        _errors(lambda: session.engine.equip_item(socket["slot"], text))
        session.plan["log"].append({"action": "jewel", "target": socket["near"], "added": item["name"],
                                    "removed": socket["item"]["name"] if socket["item"] else None})
        _plan_changed()
        return _json(_plan_view())


@app.post("/api/jewels/remove")
def jewel_remove(req: JewelEdit):
    with session.lock:
        session.require()
        socket = _jewel_slot(req.node)
        if not socket["item"]:
            return _json(_plan_view())
        _plan_start()
        session.plan["items"].setdefault(socket["slot"], session.engine.item_text(socket["slot"]))
        session.engine.clear_slot(socket["slot"])
        session.plan["log"].append({"action": "jewel", "target": socket["near"], "added": None,
                                    "removed": socket["item"]["name"]})
        _plan_changed()
        return _json(_plan_view())


# ---- gems: any skill's gems taken out, put in or swapped - edits of the plan, by the game's rules (gemcraft) ----

def _gem_catalog() -> dict[str, dict]:
    return session.cached("gem-catalog", lambda: {g["id"]: g for g in session.engine.gem_catalog()})


def _skill_name(groups: list[dict], group: int) -> str:
    g = next((x for x in groups if x["index"] == group), None)
    return (g["actives"][0]["name"] if g and g["actives"] else
            g["gems"][0]["name"] if g and g["gems"] else "")


@app.get("/api/gems/options")
def gem_options(group: int = 0, index: int | None = None, kind: str = "support"):
    """The gems that can go into a skill: for kind=support the supports that can support the group's skill, each
    with why the game would refuse it there (gemcraft.blocked) or none; for kind=skill every skill gem with the
    highest level the character can use."""
    if kind not in ("support", "skill"):
        raise HTTPException(400, f"неизвестный вид {kind!r}")
    with session.lock:
        session.require()
        e, level = session.engine, session.level or 1
        cat, groups = _gem_catalog(), e.skill_groups()
        if kind == "support":
            fits = set(e.gem_fits(group)) if group else set()
            gems = [g | {"blocked": gemcraft.blocked(g, groups, group, index, fits, level)}
                    for g in cat.values() if g["support"] and g["id"] in fits]
        else:
            gems = [g | {"usable": gemcraft.usable_level(g, level)} for g in cat.values() if not g["support"]]
        gems.sort(key=lambda g: (bool(g.get("blocked")), g["name"]))
        target = next((x for x in groups if x["index"] == group), None)
        current = next((x for x in target["gems"] if x["index"] == index), None) if target and index else None
        return _json({"gems": gems, "level": level, "skill": _skill_name(groups, group), "current": current,
                      "maxQuality": gemcraft.MAX_QUALITY})


class GemEdit(BaseModel):
    """A gem (a data.gems id) into socket group `group` (0: a new skill), in place of the gem at `index` or as one
    more; a skill gem's level (None: the highest the character can use) and quality."""
    group: int = 0
    index: int | None = None
    gem: str = ""
    level: int | None = None
    quality: int = 0


def _gem_checked(req: GemEdit) -> tuple[dict, int | None, int, list[dict]]:
    gem = _gem_catalog().get(req.gem)
    if gem is None:
        raise HTTPException(400, f"нет такого камня: {req.gem}")
    e, groups = session.engine, session.engine.skill_groups()
    fits = set(e.gem_fits(req.group)) if req.group and gem["support"] else set()
    try:
        level, quality = gemcraft.check(gem, groups, req.group, req.index, fits, session.level or 1, req.level,
                                        req.quality)
    except gemcraft.GemError as err:
        raise HTTPException(400, str(err))
    return gem, level, quality, groups


def _apply_gem(req: GemEdit, gem: dict, level: int | None, quality: int) -> tuple[int, list[str]]:
    """Socket it; a skill gem swapped in keeps the supports that can support it, the rest come out (the game does
    not let a support into a skill it cannot support). Returns the group and the supports taken out."""
    e = session.engine
    group = _errors(lambda: e.set_gem(req.group, req.index, gem["id"], level, quality))
    dropped = []
    if not gem["support"] and req.group:
        fits = set(e.gem_fits(group))
        g = next(x for x in e.skill_groups() if x["index"] == group)
        for x in sorted((x for x in g["gems"] if x["support"] and x["id"] not in fits), key=lambda x: -x["index"]):
            e.remove_gem(group, x["index"])
            dropped.append(x["name"])
    return group, dropped


@app.post("/api/gems/preview")
def gem_preview(req: GemEdit):
    """What the gem would change: the skill's own damage before and after, the build's numbers (its main skill),
    the supports a swapped skill gem would lose."""
    with session.lock:
        session.require()
        gem, level, quality, _ = _gem_checked(req)
        e, cfg = session.engine, session.profile.config()
        before = e.what_if(config=cfg)
        own_before = e.what_if(config=cfg, main_socket_group=req.group)["CombinedDPS"] if req.group else 0
        e.skills_snapshot("preview")
        try:
            group, dropped = _apply_gem(req, gem, level, quality)
            after = e.what_if(config=cfg)
            own_after = e.what_if(config=cfg, main_socket_group=group)["CombinedDPS"]
        finally:
            e.skills_restore("preview")
        return _json({"change": metric_changes(after, before), "own": {"before": own_before, "after": own_after},
                      "dropped": dropped, "level": level, "quality": quality})


@app.post("/api/gems/set")
def gem_set(req: GemEdit):
    with session.lock:
        session.require()
        gem, level, quality, groups = _gem_checked(req)
        at = next((x for g in groups if g["index"] == req.group for x in g["gems"] if x["index"] == req.index), None)
        _plan_start()
        group, dropped = _apply_gem(req, gem, level, quality)
        session.plan["log"].append({"action": "gem", "target": _skill_name(session.engine.skill_groups(), group),
                                    "added": gem["name"], "level": level, "quality": quality,
                                    "removed": at["name"] if at else None, "dropped": dropped})
        _plan_changed()
        return _json({"plan": _plan_view(), "group": group})


@app.post("/api/gems/remove")
def gem_remove(req: GemEdit):
    """Take a gem out of a skill; the skill gem itself (the first) takes its supports with it: the skill is gone."""
    with session.lock:
        session.require()
        e, groups = session.engine, session.engine.skill_groups()
        g = next((x for x in groups if x["index"] == req.group), None)
        at = next((x for x in g["gems"] if x["index"] == req.index), None) if g else None
        if at is None:
            raise HTTPException(400, f"в скилле №{req.group} нет камня №{req.index}")
        _plan_start()
        whole = at["index"] == g["gems"][0]["index"]
        for x in (sorted(g["gems"], key=lambda x: -x["index"]) if whole else [at]):
            e.remove_gem(req.group, x["index"])
        session.plan["log"].append({"action": "gem", "target": _skill_name(groups, req.group), "added": None,
                                    "removed": at["name"],
                                    "dropped": [x["name"] for x in g["gems"] if x is not at] if whole else []})
        _plan_changed()
        return _json({"plan": _plan_view()})


class TreeOptimize(BaseModel):
    protected: list[int] = Field(default_factory=list)
    preview: bool = False
    build: str | None = None
    mode: str = "balanced"
    seed: int | None = None


@app.post("/api/tree/optimize")
def tree_optimize(req: TreeOptimize):
    if req.mode not in MODES:
        raise HTTPException(400, f"неизвестная цель {req.mode!r}")
    with session.lock:
        session.require(req.build)
        engine = session.engine
        budget = session.plan["budget"] if session.plan else engine.tree_points()
        if not req.preview:
            _plan_start()
        engine.tree_snapshot("before-optimize")
        try:
            result = optimize_tree(engine, session.profile, req.mode, budget, seed=req.seed, protected=req.protected)
        except Exception:
            engine.tree_restore("before-optimize")
            raise
        if req.preview:
            engine.tree_restore("before-optimize")
            return _json(result)
        for step in result["steps"]:
            session.plan["log"].append({"action": "swap", "removed": step["removed"], "added": step["added"]})
        _plan_changed()
        return _json(_plan_view() | {"found": len(result["steps"])})


class TreeSave(BaseModel):
    name: str = ""


@app.post("/api/tree/save")
def tree_save(req: TreeSave):
    """The planned tree as a new build in the list (the profile goes with it), so it opens like any other."""
    with session.lock:
        session.require()
        code = _build_code()  # the copied profile re-applies the corrections
        try:
            name = library.add(req.name or f"{session.path.stem} план", code)
        except library.LibraryError as err:
            raise HTTPException(400, str(err))
        src = _profile_path()
        if src.exists():
            (PROJECT_BUILDS / f"{name}.profile.json").write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
        return {"name": name}


def _build_code() -> str:
    """The open build as PoB has it now (the plan's edits in), without the profile's corrections: those live in the
    profile and are put back when the build opens."""
    engine, bp = session.engine, session.bp
    engine.set_custom_mods(CORRECTION_BLOCK, [])
    try:
        return engine.export_code()
    finally:
        engine.set_custom_mods(CORRECTION_BLOCK, [c.line for c in bp.corrections])


@app.post("/api/builds/commit")
def build_commit():
    """The plan's edits written into the open build itself (its previous code to builds/.trash): what the build
    constructor saves after each step. A build saved in PoB is updated in PoB, not here."""
    with session.lock:
        session.require()
        name = session.path.stem
        try:  # the player's character takes the edits when there is one; the build it follows stays
            library.set_main(name, _build_code()) if session.main else library.replace(name, _build_code())
        except library.LibraryError as err:
            raise HTTPException(400, str(err))
        _errors(lambda: session.load(name))
        return _json(_summary())


@app.get("/api/builds/code")
def build_code(build: str | None = None):
    """The open build's PoB code as it is now (for pobb.in, PoB's Import)."""
    with session.lock:
        session.require(build)
        return {"code": _build_code()}


# ---- the build constructor: a build from nothing (PLAN.md, "Конструктор билда с нуля") ----

@app.get("/api/new/classes")
def new_classes():
    """The classes with their ascendancies and the stages' levels, for the first step."""
    if "new-classes" not in _bare:
        _bare["new-classes"] = newbuild.classes(PobEngine())
    return {"classes": _bare["new-classes"], "stages": newbuild.STAGES}


# ---- the ladder of poe.ninja: which ascendancies players pick, and a top character's build to start from ----

def _ladder(ascendancy: str | None = None, league: str | None = None, **filters) -> dict:
    try:
        return ladder.search(ascendancy, league or ninja.chosen_league(), **filters)
    except (OSError, ValueError, StopIteration) as err:
        raise HTTPException(502, f"poe.ninja не отвечает: {err}")


@app.get("/api/ladder/ascendancies")
def ladder_ascendancies():
    """How many characters of the league's ladder pick each ascendancy, and their share."""
    s = _ladder()
    total = s["total"] or 1
    return {"league": s["league"], "total": s["total"],
            "shares": {k: {"count": v, "share": v / total} for k, v in s["ascendancies"].items()}}


LADDER_CHOICES = 20  # the skills, uniques and keystones offered to narrow the ladder down


@app.get("/api/ladder/top")
def ladder_top(ascendancy: str, limit: int = 12, skill: list[str] = Query([]), item: list[str] = Query([]),
               keystone: list[str] = Query([]), league: str | None = None):
    """The ascendancy's top characters on the ladder (by experience): level, main skill, damage, effective life,
    and each one's page on poe.ninja - all of them with the skills, uniques and keystones given (a build described
    in words: a video's). With what those characters use most, to narrow it down further."""
    s = _ladder(ascendancy, league=league, skills=skill, items=item, keypassives=keystone)
    common = lambda counts, skip=(): [{"name": k, "count": v} for k, v in sorted(counts.items(), key=lambda kv: -kv[1])  # noqa: E731
                                      if v and not k.startswith(skip)][:LADDER_CHOICES]
    return {"league": s["league"], "total": s["total"], "characters": s["characters"][:max(1, min(limit, 50))],
            "skills": common(s.get("skills", {})), "uniques": common(s.get("items", {}), ("Rare ", "Magic ", "Normal ")),
            "keystones": common(s.get("keystones", {}))}


class PeerGear(BaseModel):
    build: str
    skills: list[str] = Field(default_factory=list)
    currency: str = "exalted"
    budget: float | None = Field(default=None, gt=0, le=1e9)
    order: str = "all"
    weapon: bool = False


@app.post("/api/gear/peers")
def peer_gear(req: PeerGear):
    if req.order not in ("all","level","dps") or req.currency not in TRADE_UNITS or len(req.skills)>4:
        raise HTTPException(400, "Invalid gear filters")
    with session.lock:
        session.require(req.build)
        engine = session.engine
        asc = engine.info()["ascendancy"]
        if not asc:
            raise HTTPException(400, "Сначала выбери возвышение / Choose an ascendancy first")
        league = ninja.chosen_league() or session.bp.league or None
        weapon = engine.equipped_bases().get("Weapon 1",{}).get("type")
        bases = None
        if req.weapon:
            if not weapon:
                raise HTTPException(400, "Нет основного оружия / No primary weapon")
            bases = {b["name"] for b in session.cached(("item-bases",),engine.item_bases) if b["type"]==weapon}
    try:
        found = ladder.search(asc, league, skills=req.skills)
        if league and found["league"]!=league:
            raise HTTPException(404, "Лига недоступна на poe.ninja / League unavailable")
        group = (peergear.sample(found,league,req.order,bases) if req.order!="all" or req.weapon else found)
    except (OSError,ValueError,StopIteration) as err:
        raise HTTPException(502,f"poe.ninja · {err}")
    with session.lock:
        session.require(req.build)
        if engine is not session.engine:
            raise HTTPException(409,"Билд изменился / Build changed")
        rates = session.prices() if group["total"] else None
        unit = 1 if req.currency=="divine" else None
        if rates and rates.league==found["league"]:
            unit = _currency_rates(rates).get(req.currency)
        prices = {}
        if unit and group["total"]:
            quotes = session.cached(("unique-prices",found["league"]),lambda:ninja.unique_prices(found["league"]))
            prices = {k:v["div"]*unit for k,v in quotes.items() if v["div"]>0}
        with engine.kept_main():
            result = peergear.evaluate(engine,session.profile.config(),session.cached("unique-catalog",engine.unique_catalog),
                                       group,prices,req.budget) if group["total"] else {"rows":[],"combos":[]}
        return _json(result | {"league":found["league"],"asc":asc,"total":group["total"],"found":found["total"],
                               "weapon":weapon,"priced":bool(prices),"profiles":group.get("profiles"),
                               "bases":group.get("bases",[]),"mods":group.get("mods",[])})


class LadderTake(BaseModel):
    account: str
    name: str
    skill: str = ""


@app.post("/api/ladder/take")
def ladder_take(req: LadderTake):
    """A ladder character's build (its PoB code from poe.ninja) added to the list and opened, marked as the
    constructor's: the start of one's own build, to change step by step."""
    try:
        code = ladder.character_code(req.account, req.name, ninja.chosen_league())
    except (OSError, ValueError) as err:
        raise HTTPException(502, f"poe.ninja не отдал билд: {err}")
    clean = lambda s: re.sub(r"[^\w\- .()]", "", s).strip()  # noqa: E731  (the library's name rules)
    base = (clean(req.name) or "ladder")[:40] + (f" ({clean(req.skill)[:16]})" if clean(req.skill) else "")
    name, n = base, 2
    while True:
        try:
            name = library.add(name, code)
            break
        except library.LibraryError as err:
            if "уже есть" not in str(err) or n > 20:
                raise HTTPException(400, str(err))
            name, n = f"{base} {n}", n + 1
    library.save_profile(name, {"main_skill": {}, "rage": None, "mana_sustained": False, "league": None,
                                "corrections": [], "notes": [],
                                "constructor": {"stage": "ladder", "from": {"account": req.account, "name": req.name}}})
    with session.lock:
        _errors(lambda: session.load(name))
        return _json(_summary())


class NewBuild(BaseModel):
    ascendancy: str  # the planner's internal id: Monk2 = Invoker
    stage: str = "endgame"
    level: int | None = None  # the player's own level instead of the stage's
    name: str = ""


@app.post("/api/builds/new")
def new_build(req: NewBuild):
    """An empty build of the ascendancy at the stage's level, added to the list and opened; its profile marks it as
    the constructor's, so the page shows the constructor's steps."""
    try:
        level = newbuild.level_of(req.stage, req.level)
        xml = newbuild.empty_build(PobEngine(), req.ascendancy, level)
        name = library.add(req.name, encode_pob_code(xml))
    except (ValueError, library.LibraryError) as err:
        raise HTTPException(400, str(err))
    library.save_profile(name, {"main_skill": {}, "rage": None, "mana_sustained": False, "league": None,
                                "corrections": [], "notes": [],
                                "constructor": {"stage": req.stage if req.level is None else "custom", "level": level}})
    with session.lock:
        _errors(lambda: session.load(name))
        return _json(_summary())


class FeedbackRequest(BaseModel):
    message: str
    contact: str = ""
    images: list[str] = []  # data: URLs of pasted or chosen screenshots
    tab: str = ""
    mode: str = ""
    lang: str = ""
    attachLog: bool = False  # the end of poe2lab's log goes with it (the player ticks it, and can see it first)


class ClientError(BaseModel):
    message: str = Field("", max_length=2000)
    stack: str = Field("", max_length=4000)
    tab: str = Field("", max_length=40)


_client_errors = {"n": 0}
CLIENT_ERRORS = 50  # the page's errors logged per run (a broken loop must not fill the log)


@app.post("/api/log")
def client_error(req: ClientError):
    """An error in the page itself (a script error the player saw as a broken tab): into the log."""
    if _client_errors["n"] < CLIENT_ERRORS:
        _client_errors["n"] += 1
        log.error("page error on %s: %s\n%s", req.tab or "?", req.message, req.stack)
    return {"ok": True}


@app.get("/api/log")
def read_log():
    """The end of the log as it would go with a report, and where the log is."""
    return {"path": str(log_file()), "text": log_tail()}


@app.get("/api/feedback")
def feedback_status():
    return {"configured": bool(feedback.relay_url()), "maxImages": feedback.MAX_IMAGES}


@app.post("/api/feedback")
def send_feedback(req: FeedbackRequest):
    """The player's report with the open build (as it is in the file, and with the tree plan if there is one), its
    profile and where they were in the UI."""
    with session.lock:
        session.require()
        e = session.engine
        build = {"name": session.path.stem, "code": feedback.build_code(session.path)}
        if session.plan is not None:
            e.set_custom_mods(CORRECTION_BLOCK, [])
            try:
                build["planCode"] = e.export_code()
            finally:
                e.set_custom_mods(CORRECTION_BLOCK, [c.line for c in session.bp.corrections])
        # "version" (added by feedback.compose) is the code on disk; "running" the code this server started with
        context = {"tab": req.tab[:40], "mode": req.mode[:20], "lang": req.lang[:5], "mainSkill": e.main_skill(),
                   "running": STARTED_VERSION,
                   "treePlan": session.plan["log"] if session.plan else None,
                   "gameTexts": gamedata.status()["unpacked"]}
        profile = _profile_raw() if _profile_path().exists() else None
    if req.attachLog:
        context["log"] = log_tail()
    try:
        feedback.send(feedback.compose(req.message, req.contact, req.images, build, profile, context))
    except feedback.FeedbackError as err:
        log.warning("report not sent: %s", err)
        raise HTTPException(400, str(err))
    log.info("report sent (%d screenshots, log %s)", len(req.images), "attached" if req.attachLog else "not attached")
    return {"ok": True}


@app.get("/api/craft")
def craft(slot: str, need: int = 3, grade: str = "", item_level: int = 82, quality: str = "good",
          mode: str = "balanced", main: bool = True, main_mod: str = "", build: str | None = None):
    """Ways to craft the slot's item from a white or blue base: strategies played out on the base's mod pool, with
    the chance, the currency and its price (see poe2lab.crafting). `main`: the first target must be on the item;
    `main_mod`: a mod id the player chose as that first target (else the one worth most). Also the mods the base
    rolls (to choose from) and the desecration worth most with the bone and omens for it."""
    grade = {"greater": "Greater ", "perfect": "Perfect "}.get(grade.lower(), "")
    item_level = max(1, min(int(item_level), 100))
    top_tiers = crafting.QUALITY_TIERS.get(quality, crafting.QUALITY_TIERS["good"])
    if mode not in MODES:
        raise HTTPException(400, f"неизвестная цель {mode!r}")
    with session.lock:
        session.require(build)
        e, prof = session.engine, session.profile

        def compute():
            item = next((i for i in e.equipped_item_details() if i["slot"] == slot), None)
            if item is None:
                raise HTTPException(400, f"в слоте {slot} ничего не надето — не из чего взять базу")
            db = session.db()
            weights = defence_weights(survivable_hits(e, prof))
            plan = plan_slot(e, db, prof.config(), item, mode, weights, top=8, check_mana=not prof.mana_sustained)
            first = next((m for m in db.mods if m.id == main_mod), None) if main_mod else None
            targets = crafting.pick_targets(db, plan, item["tags"], item_level, top_tiers=top_tiers, first=first)
            chosen = bool(first and targets and (targets[0].group, targets[0].patterns) == (first.group, first.patterns))
            return ({"slot": slot} | _craft_ways(e, db, item["baseName"], item["type"], item["tags"], item_level, targets,
                                                 need, grade, main)
                    | {"choices": _main_choices(db, plan, item, item_level), "mainMod": main_mod if chosen else "",
                       "mainMissing": bool(first) and not chosen,
                       "desecration": _desecration(e, db, prof.config(), item, mode, weights, item_level)})

        return _json(session.cached(("craft", slot, need, grade, item_level, top_tiers, mode, main, main_mod), compute))


def _main_choices(db, plan, item: dict, item_level: int) -> list[dict]:
    """The mods the slot's base rolls at the item level, each family once at its best tier, to choose the main one:
    the ones the slot plan values first (by value), then the rest."""
    by_lines = crafting.lines_index(db, item["tags"])
    by_id = {m.id: m for m in db.mods}
    value = {}
    scored = [(by_lines.get(tuple(a.template)), a.score) for a in plan.affixes]
    scored += [(by_id.get(c.mod_id), c.score) for c in plan.candidates]
    for mod, score in scored:
        if mod:
            key = (mod.group, mod.patterns)
            value[key] = max(value.get(key, score), score)
    rows = [{"id": m.id, "side": m.type, "label": " / ".join(m.lines), "score": value.get((m.group, m.patterns))}
            for m in db.best_tiers(item["tags"], item_level)]
    return sorted(rows, key=lambda r: (r["score"] is None, -(r["score"] or 0), r["side"], r["label"]))


def _desecration(e, db, cfg: dict, item: dict, mode: str, weights: dict, item_level: int) -> dict | None:
    """The desecrated mods the slot's base can get, each valued on the worn item like the slot plan's candidates
    (its top roll added), and for the one worth most the bone and omens to get it - side, its lord's (weapons and
    jewellery), echoes - with the chance and the price (poe2lab.crafting.desecration_ways)."""
    bone = crafting.bone_for(item["type"], item_level)
    pool = crafting.Pool(db, item["tags"], item_level, sets=("Desecrated",), item_type=item["type"])
    if not bone or not pool.mods:
        return None
    # damage on the skill items are compared on (a main skill PoB gives none, e.g. a triggered one: the strongest used)
    group = _damage_group(e, cfg)
    slot, text, base = item["slot"], e.item_text(item["slot"]), e.what_if(config=cfg, main_socket_group=group)
    found, _ = db.identify([x["line"] for x in item["explicit"]], item["tags"], item["itemLevel"])
    present = {(a.mod.group, a.mod.patterns) for a in found}
    options = []
    for m in db.best_tiers(item["tags"], item_level, sets=("Desecrated",)):
        if (m.group, m.patterns) in present:
            continue
        lines = [max_roll(line) for line in m.lines]
        try:
            out = e.what_if(config=cfg, replace_item=(slot, add_lines(text, lines)), main_socket_group=group)
        except PobError:  # a line PoB cannot take on this item
            continue
        changes = metric_changes(out, base)
        options.append({"id": m.id, "side": m.type, "lines": list(m.lines), "lord": crafting.lord_of(m),
                        "score": report_score(SimpleNamespace(one=changes), mode, weights), "changes": changes})
    options.sort(key=lambda o: -o["score"])
    if not options or options[0]["score"] <= 0:
        return {"options": options[:6], "best": None, "ways": [], "recommended": None,
                "lordOmens": crafting.lord_omens_apply(item["type"])}
    best = next(m for m in db.mods if m.id == options[0]["id"])
    ways = crafting.desecration_ways(pool, best, item["type"], bone)
    prices = session.prices()
    recommended = crafting.price_desecration(ways, prices)
    return {"options": options[:6], "best": options[0], "ways": ways, "recommended": recommended,
            "lordOmens": crafting.lord_omens_apply(item["type"]),
            "prices": {n: prices.describe(prices.get(n)) for w in ways for n in w["n"] if prices and prices.get(n)}}


def _craft_ways(e, db, base: str, item_type: str, tags, item_level: int, targets: list, need: int, grade: str,
                must_main: bool = False) -> dict:
    """Ways to craft an item with `need` of the targets from a white or blue base of its kind: the strategies played
    out on the base's mod pool, with the chance, the currency and its price (see poe2lab.crafting); `must_main`: the
    first target must be among them."""
    if not targets:
        return {"base": base, "targets": [], "strategies": []}
    prices = session.prices()
    # an essence (not Perfect/Corrupted: those work on rares) that guarantees a target at its wanted tier:
    # for the most valuable target it can, the cheapest tier of it
    by_id, essence = {m.id: m for m in db.mods}, None
    usable = [(es["name"], by_id.get(es["mods"].get(item_type, "")))
              for es in sorted(e.export_essences(), key=lambda x: x["tierLevel"])
              if not es["name"].startswith(("Perfect", "Corrupted"))]
    for t in targets:
        essence = next(((name, m) for name, m in usable if m and m.group == t.group and
                        m.patterns == t.patterns and m.level >= t.min_level), None)
        if essence:
            break
    pool = crafting.Pool(db, tags, item_level, item_type=item_type)
    desecrated = crafting.Pool(db, tags, item_level, sets=("Desecrated",), item_type=item_type)
    wanted = max(1, min(need, len(targets)))
    found = crafting.strategies(pool, targets, wanted, grade, essence, desecrated, crafting.bone_for(item_type, item_level),
                                must_main)
    crafting.price(found, prices)
    # cheapest first when priced; otherwise the likeliest
    found.sort(key=lambda x: (x.per_base == 0, x.cost if x.cost is not None and x.priced else 1e9, -x.per_base))
    priced = {}
    for s_ in found:
        for name in s_.use:
            price = prices.get(name) if prices else None
            priced[name] = prices.describe(price) if price else None
    return {"base": base, "itemLevel": item_level, "grade": grade.strip().lower(),
            "need": wanted, "main": must_main, "targets": [asdict(t) | {"patterns": list(t.patterns)} for t in targets],
            "essence": essence[0] if essence else None, "strategies": [asdict(x) for x in found],
            "prices": priced, "exaltedPerDivine": prices.exalted_per_divine if prices else None,
            "league": prices.league if prices else None,
            "estimatedWeights": not crafting.WEIGHTS_FILE.is_file(),
            "budget": crafting.BUDGET}


@app.get("/api/craft/guide")
def craft_guide():
    """Prices of the currency the crafting guide names (the guide's text is the page's own)."""
    prices = session.prices()
    if prices is None:
        return {"prices": {}, "league": None, "exaltedPerDivine": None}
    found = {n: prices.get(n) for n in crafting.GUIDE_ITEMS}
    return {"prices": {n: prices.describe(p) for n, p in found.items() if p},
            "league": prices.league, "exaltedPerDivine": prices.exalted_per_divine}


class MarketChoice(BaseModel):
    """The loot filter's market block: what counts as "very valuable" (top) and "valuable" (low), each in exalted
    or divine orbs."""
    market: bool = True
    top: float = 1.0
    top_unit: str = "div"
    low: float = 50.0
    low_unit: str = "ex"
    demand: bool = True  # the maps' filter: the bases most players craft on
    demand_ilvl: int = lootfilter.DEMAND_ILVL
    demand_min: int = lootfilter.TOP_MIN  # how many of the top characters wear a base for it to go in
    stage: str = "all"  # "leveling" | "maps" | "all" (lootfilter.STAGES)
    # the player's changes to their filter's currency, as JSON {"show": [names], "hide": [names]}
    currency: str = ""
    rarities: str = "normal,magic,rare"  # the gear rarities to see (lootfilter.render)


def _rarities(choice: "MarketChoice | None") -> tuple[str, ...]:
    if not choice:
        return lootfilter.RARITY_KINDS
    picked = {r.strip().capitalize() for r in choice.rarities.split(",") if r.strip()}
    if picked - set(lootfilter.RARITY_KINDS):
        raise HTTPException(400, f"неизвестная редкость: {', '.join(sorted(picked - set(lootfilter.RARITY_KINDS)))}")
    return tuple(r for r in lootfilter.RARITY_KINDS if r in picked)


def _currency_choice(choice: "MarketChoice | None") -> tuple[list[str], list[str]]:
    if not choice or not choice.currency:
        return [], []
    try:
        data = json.loads(choice.currency)
    except ValueError:
        raise HTTPException(400, "выбор валюты не разобран")
    return [str(n) for n in data.get("show") or []], [str(n) for n in data.get("hide") or []]


@app.get("/api/lootfilter")
def loot_filter(mode: str = "balanced", build: str | None = None, market: bool = True, top: float = 1.0,
                top_unit: str = "div", low: float = 50.0, low_unit: str = "ex", demand: bool = True,
                demand_ilvl: int = lootfilter.DEMAND_ILVL, demand_min: int = lootfilter.TOP_MIN, stage: str = "all",
                currency: str = "", rarities: str = "normal,magic,rare"):
    if mode not in MODES:
        raise HTTPException(400, f"неизвестная цель {mode!r}")
    choice = MarketChoice(market=market, top=top, top_unit=top_unit, low=low, low_unit=low_unit, demand=demand,
                          demand_ilvl=demand_ilvl, demand_min=demand_min, stage=stage, currency=currency,
                          rarities=rarities)
    with session.lock:
        session.require(build)
        return _json(_loot(mode, choice) | {"dir": str(lootfilter.filters_dir()), "build": session.path.stem,
                                            "localFilters": lootfilter.local_filters(),
                                            "onlineFilters": lootfilter.online_filters()})


def _loot(mode: str, choice: MarketChoice | None = None) -> dict:
    """Rules and filter block for the open build and the part of the game chosen (caller holds the lock): the
    campaign's with its extras, the maps' with the market and the bases in demand when chosen, or both in one."""
    def compute():
        e, prof = session.engine, session.profile
        weights = defence_weights(survivable_hits(e, prof))
        return lootfilter.slot_rules(e, session.db(), prof.config(), mode, weights)

    stage = choice.stage if choice else "all"
    if stage not in lootfilter.STAGES:
        raise HTTPException(400, f"неизвестная часть игры {stage!r}")
    rules = session.cached(("lootfilter", mode), compute)
    market = _market(choice) if stage != "leveling" and choice and choice.market else None
    extra, out = [], {}
    if stage == "leveling":
        extra, out["leveling"] = _loot_leveling(rules)
    elif stage == "maps" and choice.demand:
        demand = _demand(choice)
        extra, out["demand"] = demand.pop("blocks"), demand
    # the player's currency choices go first among the extras: a filter stops at the first block an item meets
    show, hide = _currency_choice(choice)
    currency = lootfilter.currency_blocks(show, hide, gamedata.base_type_names() or None)
    if stage == "leveling":
        extra = currency + extra
    market_blocks = currency + (market["blocks"] if market else []) if stage != "leveling" else None
    return out | {"rules": rules, "stage": stage,
                  "block": lootfilter.render(rules, session.path.stem, market_blocks, stage, extra, _rarities(choice)),
                  "market": {k: v for k, v in market.items() if k != "blocks"} if market else None}


def _loot_leveling(rules) -> tuple[list[str], dict]:
    """The campaign's extras: the weapon of the way the player levels with (the profile's levelling answers), the
    bases and uniques the build's author put into the levelling plan's gear and weapons (the constructor's
    lv:<stage>:gear and lv:<stage>:weapon)."""
    raw = _profile_raw()
    way = ((raw.get("leveling") or {}).get("way") or "").split(":")[0]
    plan = [tok for bid, b in ((raw.get("author") or {}).get("blocks") or {}).items()
            if bid.startswith("lv:") and bid.endswith((":gear", ":weapon")) for tok in b.get("list", [])]
    by_name = {u["name"]: u["base"] for u in session.cached("unique-catalog", session.engine.unique_catalog)}
    bases = [tok.split(":", 1)[1] for tok in plan if tok.startswith("base:")]
    unique_bases = [by_name[n] for n in (tok.split(":", 1)[1] for tok in plan if tok.startswith("unique:")) if n in by_name]
    return lootfilter.leveling_blocks(None if way == "build" else way, {r.item_class for r in rules},
                                      bases, unique_bases, gamedata.base_type_names() or None)


def _demand(choice: MarketChoice) -> dict:
    """The bases in demand: what the ladder's top characters of each class wear rare (poe.ninja, ladder.top_bases),
    grouped by the kind of gear with how many of all characters wear that kind rare; when the top characters cannot
    be had, each worn kind's end-game bases."""
    if not 1 <= choice.demand_ilvl <= 100 or not 1 <= choice.demand_min <= 40:
        raise HTTPException(400, "уровень предмета — от 1 до 100, персонажей — от 1 до 40")
    valid = gamedata.base_type_names()
    if not valid:
        return {"error": "нет распакованных данных игры, чтобы сверить названия баз — блок востребованных баз не "
                         "добавлен", "blocks": []}
    league = ninja.chosen_league()
    try:
        worn = session.cached(("ladder-worn", league), lambda: ladder.search(league=league))
    except (OSError, ValueError, StopIteration) as err:
        return {"error": f"нет данных ладдера poe.ninja ({err}) — блок востребованных баз не добавлен", "blocks": []}
    hidden = {b["name"] for b in session.engine.item_bases() if b.get("hidden")}
    bases = [b | {"hidden": b["name"] in hidden} for b in _item_data()["bases"]]
    kinds = lootfilter.demand_bases(worn.get("items") or {}, worn.get("total") or 0, bases)
    classes = {c["name"]: [a["name"] for a in c["ascendancies"]] for c in session.cached("classes", lambda: newbuild.classes(session.engine))}
    try:
        top = ladder.top_bases_cached(classes, league)
    except (OSError, ValueError) as err:
        top = {"characters": [], "bases": [], "error": str(err)}
    base_kind = {b["name"]: lootfilter.kind_of_base(b) for b in bases}
    if top["characters"]:
        blocks, used = lootfilter.top_base_blocks(top["bases"], valid, choice.demand_ilvl, choice.demand_min)
        by_kind: dict[str, list] = {}
        for b in used:
            by_kind.setdefault(base_kind.get(b["base"], "Other"), []).append(b)
        total = worn.get("total") or 0
        share = lambda k: round((worn.get("items") or {}).get(f"Rare {k}", 0) / total * 100, 1) if total else 0.0  # noqa: E731
        groups = sorted(({"kind": k, "share": share(k), "bases": v} for k, v in by_kind.items()), key=lambda g: -g["share"])
        return {"blocks": blocks, "source": "top", "groups": groups, "characters": len(top["characters"]),
                "perClass": ladder.TOP_PER_CLASS, "classes": len(classes), "league": top.get("league") or worn.get("league"),
                "ladder": worn.get("total"), "itemLevel": choice.demand_ilvl, "least": choice.demand_min}
    return {"blocks": lootfilter.demand_blocks(kinds, valid, choice.demand_ilvl), "source": "kinds", "kinds": kinds,
            "league": worn.get("league"), "characters": worn.get("total"), "itemLevel": choice.demand_ilvl,
            "note": "топ-персонажей не удалось получить — взяты лучшие базы каждого вида"}


def _market(choice: MarketChoice) -> dict:
    """The market block for the thresholds chosen, priced by poe.ninja in the chosen league."""
    for unit in (choice.top_unit, choice.low_unit):
        if unit not in ("ex", "div"):
            raise HTTPException(400, f"единица цены — ex или div, а не {unit!r}")
    if choice.top <= 0 or choice.low <= 0:
        raise HTTPException(400, "порог цены должен быть больше нуля")
    prices = session.prices()
    if prices is None:
        return {"error": "нет цен poe.ninja (нет связи?) — блок рынка не добавлен", "blocks": []}
    data = session.cached(("market", prices.league), lambda: ninja.market(prices.league))
    rate = data["exaltedPerDivine"] or prices.exalted_per_divine
    if not rate:
        return {"error": "poe.ninja не дал курс exalted/divine — блок рынка не добавлен", "blocks": []}
    valid = gamedata.base_type_names()
    if not valid:
        return {"error": "нет распакованных данных игры, чтобы сверить названия предметов — блок рынка не добавлен "
                         "(с неизвестным игре названием она не примет весь фильтр)", "blocks": []}
    top = choice.top if choice.top_unit == "div" else choice.top / rate
    low = choice.low if choice.low_unit == "div" else choice.low / rate
    blocks, summary = lootfilter.market_blocks(data, top, low, valid)
    return {"blocks": blocks, "league": prices.league, "exaltedPerDivine": rate, "topDiv": top, "lowDiv": low,
            "summary": summary}


class LootFilterSave(MarketChoice):
    mode: str = "balanced"
    source: str = "none"  # "file": a filter in the game's folder, "text": pasted, "none": the block alone
    file: str | None = None
    text: str | None = None
    name: str | None = None


@app.post("/api/lootfilter/pick")
def loot_filter_pick():
    """The player picks their filter in a Windows dialog (the page cannot open a given folder itself)."""
    path = lootfilter.pick_filter()
    if path is None:
        return {"cancelled": True}
    if not path.is_file() or not lootfilter.looks_like_filter(path):
        raise HTTPException(400, f"это не файл лут-фильтра: {path.name}")
    session.picked_filter = path
    online = next((f for f in lootfilter.online_filters() if Path(f["path"]) == path), None)
    return {"path": str(path), "name": online["name"] if online else path.name}


def _filter_source(source: str, file: str | None, text: str | None) -> tuple[str, Path | None, str]:
    """The player's filter as text, its file (None for pasted text) and its name: a file chosen in the dialog, the
    game's copy of an online filter, one of the game's folder by name, or pasted text."""
    if source == "text":
        if "Show" not in (text or "") and "Hide" not in (text or ""):
            raise HTTPException(400, "вставленный текст не похож на лут-фильтр (нет блоков Show/Hide)")
        return text or "", None, "мой фильтр"
    picked = session.picked_filter
    online = {f["path"]: f["name"] for f in lootfilter.online_filters()}
    if picked is not None and file == str(picked):
        src = picked
    elif file in online:
        src = Path(file)
    else:
        src = lootfilter.filters_dir() / Path(file or "").name
    if not src.is_file():
        raise HTTPException(400, f"нет файла фильтра {src}")
    label = online.get(str(src)) or src.stem
    return src.read_text(encoding="utf-8-sig", errors="replace"), src, label


class CurrencyQuery(BaseModel):
    source: str = "file"
    file: str | None = None
    text: str | None = None
    stage: str = "maps"


@app.post("/api/lootfilter/currency")
def loot_filter_currency(req: CurrencyQuery):
    """The currency table: each currency poe.ninja prices, with what the player's filter does with one that drops
    (shown, hidden, shown only from a stack size) at the part of the game chosen."""
    if req.stage not in lootfilter.STAGES:
        raise HTTPException(400, f"неизвестная часть игры {req.stage!r}")
    text, _, label = _filter_source(req.source, req.file, req.text)
    valid = gamedata.base_type_names()
    prices = session.prices()
    data = session.cached(("market", prices.league), lambda: ninja.market(prices.league)) if prices else {"items": {}}
    names = sorted(n for n, x in data["items"].items() if x.get("kind") == "Currency" and (not valid or n in valid))
    states = lootfilter.currency_states(text, names, req.stage)
    rows = [{"name": n, "div": data["items"][n]["div"]} | states[n] for n in names]
    rows.sort(key=lambda r: -r["div"])
    return {"filter": label, "stage": req.stage, "rows": rows,
            "exaltedPerDivine": data.get("exaltedPerDivine") or (prices.exalted_per_divine if prices else 0),
            "league": prices.league if prices else None}


@app.post("/api/lootfilter/save")
def loot_filter_save(req: LootFilterSave):
    """Write "the player's filter + the build block" as a new filter in the game's folder; the player's own file
    is never changed."""
    with session.lock:
        session.require()
        if req.mode not in MODES:
            raise HTTPException(400, f"неизвестная цель {req.mode!r}")
        block = _loot(req.mode, req)["block"]
        folder = lootfilter.filters_dir()
        base, src = "", None
        if req.source in ("file", "text"):
            base, src, label = _filter_source(req.source, req.file, req.text)
            default = f"{label} + poe2lab {session.path.stem}"
        else:
            default = f"poe2lab {session.path.stem}"
        default += {"leveling": " (прокачка)", "maps": " (карты)"}.get(req.stage, "")
        name = lootfilter.safe_name(req.name or default)
        target = folder / f"{name}.filter"
        if src is not None and target.resolve() == src.resolve():
            raise HTTPException(400, "имя совпадает с исходным фильтром — выберите другое, исходный файл не меняется")
        folder.mkdir(parents=True, exist_ok=True)
        target.write_text(lootfilter.merge(block, base) if base else block, encoding="utf-8")
        return {"path": str(target), "name": name}


class OnlineFilterChange(MarketChoice):
    path: str
    action: str = "add"  # "add": the open build's block put in (an older one replaced), "remove": taken out
    mode: str = "balanced"


@app.post("/api/lootfilter/online")
def loot_filter_online(req: OnlineFilterChange):
    """Change the game's copy of an online filter in place, so the filter the player chose in the game keeps
    working with the build's rules in it; the previous file goes to poe2lab-backups. When the filter is updated on
    its site, the game downloads it anew and the block is gone - the list shows that."""
    if req.path not in {f["path"] for f in lootfilter.online_filters()}:
        raise HTTPException(400, "это не онлайн-фильтр из папки игры")
    if req.action not in ("add", "remove"):
        raise HTTPException(400, f"неизвестное действие {req.action!r}")
    block = None
    if req.action == "add":
        if req.mode not in MODES:
            raise HTTPException(400, f"неизвестная цель {req.mode!r}")
        with session.lock:
            session.require()
            block = _loot(req.mode, req)["block"]
    try:
        backup = lootfilter.rewrite_online(Path(req.path), block)
    except (OSError, UnicodeDecodeError, ValueError) as err:
        raise HTTPException(400, f"не удалось изменить фильтр: {err}")
    return {"backup": str(backup), "onlineFilters": lootfilter.online_filters()}


@app.get("/api/versus")
def versus_view(ref: str, build: str | None = None):
    with session.lock:
        session.require(build)
        _, engine, bp = _reference(ref)
        return _json(session.cached(("versus", ref, _build_stamp(ref)), lambda: versus(
            # the reference against the same enemy as the player's character: compared at the player's stage
            session.engine, session.profile, engine,
            replace(session.profile, rage=bp.rage, mana_sustained=bp.mana_sustained))))


@app.get("/api/versus/gear")
def versus_gear(ref: str, build: str | None = None):
    """The reference build's gear as the page shows it (the inventory next to the player's), with who it is."""
    with session.lock:
        session.require(build)
        _, engine, _ = _reference(ref)
        info = engine.info()
        return {"name": ref, "items": engine.equipped_item_details(), "level": info["level"],
                "class": info["class"], "ascendancy": info["ascendancy"], "skill": engine.main_skill()}


@app.get("/api/versus/skills")
def versus_skills(ref: str = RECORDED, build: str | None = None):
    """The reference build's gem groups next to the player's: which gems the build has that the character lacks."""
    with session.lock:
        session.require(build)
        _, engine, _ = _reference(ref)
        return _json({"mine": session.engine.skill_groups(), "ref": engine.skill_groups(), "refSkill": engine.main_skill()})


@app.get("/api/versus/tree")
def versus_tree(ref: str = RECORDED, build: str | None = None):
    """The reference build's passives against the character's: what the build has that the character has not taken
    yet (`missing`) and what the character took that the build does not (`extra`), with both trees' points."""
    starts = ("ClassStart", "AscendClassStart")
    with session.lock:
        session.require(build)
        _, engine, _ = _reference(ref)
        mine = {n["id"]: n for n in session.engine.allocated_nodes() if n["type"] not in starts}
        theirs = {n["id"]: n for n in engine.allocated_nodes() if n["type"] not in starts}
        # each node's lines, from the tree it is in (the build's ascendancy may not be the character's)
        missing = [i for i in theirs if i not in mine]
        extra = [i for i in mine if i not in theirs]
        their_lines = engine.node_lines(missing) if missing else {}
        my_lines = session.engine.node_lines(extra) if extra else {}

        def jewels(e) -> dict:  # a socket's jewel: what the socket is for
            out = {}
            for s in e.jewel_sockets():
                if s["item"]:
                    it = s["item"]
                    out[s["node"]] = {"name": it["name"], "base": it.get("baseName", ""), "rarity": it.get("rarity", ""),
                                      "lines": [x["line"] for k in ("implicit", "explicit") for x in it.get(k, [])]}
            return out
        their_jewels, my_jewels = jewels(engine), jewels(session.engine)
        return _json({"missing": [theirs[i] | {"stats": their_lines.get(i, []), "jewel": their_jewels.get(i)} for i in missing],
                      "extra": [mine[i] | {"stats": my_lines.get(i, []), "jewel": my_jewels.get(i)} for i in extra],
                      "points": session.engine.points_budget(), "refPoints": engine.points_budget()})


@app.get("/api/versus/item")
def versus_item(ref: str, slot: str):
    with session.lock:
        session.require()
        _, engine, _ = _reference(ref)
        return {"text": _errors(lambda: engine.item_text(slot))}


@app.get("/api/item/{slot}")
def item_text(slot: str):
    with session.lock:
        session.require()
        return {"text": _errors(lambda: session.engine.item_text(slot))}


def _english_item(text: str, jewel: bool = False) -> str:
    """PoB reads item text in English only: an item copied from the Russian client is translated first (a jewel
    by the jewel affixes)."""
    if not itemtext.is_russian(text):
        return text
    db, key = (session.jewel_db(), "jewel-names") if jewel else (session.db(), "names")
    if key not in _bare:
        _bare[key] = journal.Names(db)
    uniques = session.cached("unique-catalog", session.engine.unique_catalog)
    try:
        return itemtext.to_english(text, db, _bare[key], uniques)
    except itemtext.TranslationError as err:
        raise HTTPException(400, f"не смог прочитать предмет: {err}")


@app.post("/api/compare")
def compare_item(req: CompareRequest):
    with session.lock:
        session.require()
        cfg = session.profile.config()
        text = _english_item(req.text)
        result = asdict(_errors(lambda: compare(session.engine, cfg, req.slot, text,
                                                main_socket_group=_damage_group(session.engine, cfg))))
        result["item"] = _errors(lambda: session.engine.parse_item(text))  # the candidate as the page shows it
        if req.breakeven:
            res = _errors(lambda: breakeven(session.engine, cfg, req.slot, text, req.breakeven))
            result["breakeven"] = None if res is None else {"factor": res[0], "line": res[1]}
        return _json(result)


@app.get("/api/leagues")
def leagues_view():
    """The PoE2 leagues the trade site knows, the one chosen for prices and trade searches (None: poe.ninja's
    current league), and the one in use now."""
    try:
        names = [l["id"] for l in _trade_data("en", "leagues") if l.get("realm", "poe2") == "poe2"]
    except OSError:
        try:
            names = ninja.leagues()
        except OSError:
            names = []
    # prices do not touch the engine: fetched without holding the build (the first fetch takes a while)
    prices = session.prices() if session.engine is not None else None
    return {"leagues": names, "chosen": ninja.chosen_league(), "current": prices.league if prices else None}


class LeagueChoice(BaseModel):
    league: str | None = None  # None: back to poe.ninja's current league


@app.put("/api/leagues")
def leagues_choose(req: LeagueChoice):
    league = (req.league or "").strip() or None
    ninja.choose_league(league)
    with session.lock:
        session._prices = False  # prices of the new league on the next request
        session.cache = {k: v for k, v in session.cache.items() if k == "db"}  # what was priced in the old one
    return leagues_view()


@app.get("/api/skills/impact")
def skill_impact(group: int, build: str | None = None):
    """Measure actual build DPS separately from the isolated skill's modifier probes."""
    from ..analysis.stats import STATS, mod_line

    with session.lock:
        session.require(build)
        e = session.engine
        cfg = session.profile.config()

        def calculate():
            g = next((g for g in e.skill_groups() if g["index"] == group), None)
            if not g or not g["actives"]:
                raise HTTPException(404, "Unknown skill group")
            with e.kept_main():
                e.set_main_skill(group, 1)
                base = e.what_if(config=cfg)
                rows = []
                for stat in STATS:
                    if stat.group != "offence":
                        continue
                    line = mod_line(stat)
                    after = e.what_if(config=cfg, mods=[line])
                    rows.append({"mod": line, "gain": metric_changes(after, base)["dps"]})
                return {"dps": base.get("CombinedDPS", 0), "mods": sorted(rows, key=lambda x: -x["gain"])}

        return _json(session.cached(("skill-probes", group, len(session.plan["log"]) if session.plan else -1), calculate))


@app.get("/api/skills/buffs")
def skill_buffs(build: str | None = None):
    with session.lock:
        session.require(build)
        e, cfg = session.engine, session.profile.config()
        def calculate():
            total = e.what_if(config=cfg).get("CombinedDPS", 0)
            rows = []
            for g in e.skill_groups():
                if not g["enabled"]:
                    continue
                for gem in g["gems"]:
                    if gem["support"] or not gem["enabled"]:
                        continue
                    if not any(set(a["types"]) & {"Buff", "Aura", "Persistent", "Herald", "Warcry", "Mark", "AppliesCurse"}
                               for a in g["actives"]):
                        continue
                    off = e.what_if(config=cfg, disable_gems=[(g["index"], gem["index"])])
                    without = off.get("CombinedDPS", 0)
                    rows.append({"group": g["index"], "name": gem["name"], "delta": total - without,
                                 "gain": 100 * (total / without - 1) if without > 0 else None})
            return {"rows": rows, "mix": bool(e.damage_mix())}
        return _json(session.cached(("buff-impact", len(session.plan["log"]) if session.plan else -1), calculate))


class TradeRequest(BaseModel):
    currency: str | None = None
    slot: str
    mode: str = "balanced"
    budget: float | None = None
    build: str | None = None
    threshold: float = 15.0  # how much better (score points, % of the build) an item must be to be offered
    status: str = trade.DEFAULT_STATUS


@app.post("/api/trade/search")
def trade_search(req: TradeRequest):
    """A better item for one slot on the trade site: the key mods, then an item made for the build; the cheapest
    listings of each search are put on the build by PoB, and those better by the threshold come first."""
    if req.mode not in MODES:
        raise HTTPException(400, f"неизвестная цель {req.mode!r}")
    if req.status not in trade.STATUSES:
        raise HTTPException(400, f"продавцы: {' или '.join(trade.STATUSES)}, а не {req.status!r}")
    with session.lock:
        session.require(req.build)
        e, prof = session.engine, session.profile
        item = next((i for i in e.equipped_item_details() if i["slot"] == req.slot), None)
        if item is None:
            raise HTTPException(404, f"в слоте {req.slot} ничего нет")
        cat = trade.category(item["type"], item["tags"])
        if cat is None or item["rarity"] not in AFFIX_LIMIT:
            raise HTTPException(400, "поиск замены — для редких и магических вещей экипировки")
        prices = session.prices()
        league = prices.league if prices else (session.bp.league or "Standard")
        level = int(e.info()["level"] or 1)
        cfg, weights = prof.config(), defence_weights(survivable_hits(e, prof))
        gear_cache = session.cache.get(("gear", req.mode))
        plan = next((p for p in gear_cache["slots"] if p["slot"] == req.slot), None) if gear_cache else None
        if plan is None:
            plan = asdict(plan_slot(e, session.db(), cfg, item, req.mode, weights, top=4,
                                    check_mana=not prof.mana_sustained))
        mods = trade.pick_mods(session.db(), plan, item["tags"], level)
        bare = e.what_if(config=cfg, remove_slot=req.slot)
        attributes = {k.lower(): bare.get(k, 0) for k in ("Str", "Dex", "Int")}
    if not mods:
        raise HTTPException(400, "не нашёл, по каким модам искать: PoB не видит у слота ценных модов")

    queries = trade.queries(mods, cat, level, attributes, req.status)
    if req.budget is not None and not 0 < req.budget <= 1e9:
        raise HTTPException(400, "Invalid budget")
    unit = req.currency or ("exalted" if req.budget is not None else None)
    searches = _trade_searches(league, queries, unit, req.budget)
    with session.lock:
        session.require(req.build)
        _trade_score(e, cfg, req.slot, searches, prices, req.mode, weights, req.threshold, req.budget, unit)
    return _json({"slot": req.slot, "league": league, "threshold": req.threshold, "status": req.status,
                  "searches": searches})


def _trade_searches(league: str, queries: list[dict], currency=None, budget=None) -> list[dict]:
    """The searches run on the trade site (fewer of the mods when nothing has them all) and their cheapest
    listings read."""
    if currency is not None and currency not in TRADE_UNITS:
        raise HTTPException(400, "Unknown trade currency")
    searches = []
    for q in queries:
        if currency:
            for body in [q["body"], *(b for _, b in q["relaxed"])]:
                filters = body["query"].setdefault("filters", {})
                price = {"option": currency}
                if budget is not None:
                    price["max"] = budget
                filters.setdefault("trade_filters", {}).setdefault("filters", {})["price"] = price
        entry = {"kind": q["kind"], "mods": q["mods"], "relaxed": False, "total": 0, "url": None, "items": [],
                 "error": None}
        try:
            found = trade.search(league, q["body"])
            for n, body in q["relaxed"]:  # nothing has them all: fewer of them
                if found.get("result"):
                    break
                found, entry["relaxed"] = trade.search(league, body), n
            entry["total"], entry["url"] = found.get("total", 0), trade.search_url(league, found["id"])
            listings = trade.fetch(found["id"], found.get("result", [])[:trade.FETCH])
            entry["listings"] = [x for x in listings if not currency or
                                 ((x.get("listing") or {}).get("price") or {}).get("currency") == currency]
        except trade.TradeError as err:
            entry["error"] = str(err)
        searches.append(entry)
    return searches


def _trade_score(e, cfg: dict, slot: str, searches: list[dict], prices, mode: str, weights, threshold: float, budget=None, currency="exalted"):
    """Each listing of the searches put on the build in the slot by PoB: its changes and score, the attributes it
    needs and the character lacks, better by the threshold or not; the better ones first, cheapest first."""
    if session.engine is not e:  # another build, or the same one read again: its numbers are not these
        raise HTTPException(409, "пока шёл поиск, билд открыли заново — повтори поиск")
    base = e.what_if(config=cfg)
    for entry in searches:
        for listing in entry.pop("listings", []):
            it, text = listing.get("item", {}), trade.item_text(listing.get("item", {}))
            row = {"name": trade.plain(it.get("name", "")), "base": trade.plain(it.get("baseType", "")),
                   "rarity": it.get("rarity", ""), "ilvl": it.get("ilvl"), "corrupted": bool(it.get("corrupted")),
                   "implicit": trade.mod_lines(it.get("implicitMods")) + trade.mod_lines(it.get("runeMods")),
                   "explicit": trade.mod_lines(it.get("fracturedMods")) + trade.mod_lines(it.get("explicitMods"))
                   + trade.mod_lines(it.get("desecratedMods")),
                   "price": trade.price(listing.get("listing"), prices),
                   "whisper": (listing.get("listing") or {}).get("whisper"),
                   "seller": ((listing.get("listing") or {}).get("account") or {}).get("name"),
                   "score": None, "changes": {}, "unmet": [], "better": False}
            try:
                new = e.what_if(config=cfg, replace_item=(slot, text))
            except PobError as err:
                row["error"] = f"PoB не прочитал предмет: {err}"
                entry["items"].append(row)
                continue
            changes = metric_changes(new, base)
            row["changes"], row["score"] = changes, report_score(SimpleNamespace(one=changes), mode, weights)
            row["unmet"] = [a for a in ("Str", "Dex", "Int")
                            if new.get(f"Req{a}", 0) - new.get(a, 0) > max(base.get(f"Req{a}", 0) - base.get(a, 0), 0)]
            row["better"] = row["score"] >= threshold and not row["unmet"]
            if budget and row["better"] and row["score"] > 0:
                price = row.get("price") or {}
                cost = price.get("amount") if price.get("currency") == currency else None
                if cost and 0 < cost <= budget:
                    identity = listing.get("id") or it.get("id") or hashlib.sha256(text.encode()).hexdigest()
                    key = hashlib.sha256(f"{currency}:{slot}:{identity}:{cost}".encode()).hexdigest()
                    pool = session.cache.setdefault(("trade-candidates", currency), {})
                    pool[key] = (slot, identity, cost, text, row["score"])
                    row.update(candidate=key, cost=cost, efficiency=row["score"]/cost)
                    if len(pool) > 2500:
                        pool.pop(next(iter(pool)))
            entry["items"].append(row)
        entry["items"].sort(key=lambda r: (not r["better"], (r["price"] or {}).get("ex") or 1e9))


class BudgetPlan(BaseModel):
    limits: dict[str, float] | None = None
    ranking: str = "score"
    currency: str = "exalted"
    build: str
    mode: str
    budget: float = Field(gt=0, le=1e9)
    candidates: list[str]
    keep_resists: bool = True


@app.post("/api/trade/plan")
def trade_plan(req: BudgetPlan):
    """Shortlist by individual score, then equip each candidate set in PoB temporarily."""
    if req.limits is not None and (set(req.limits) != {"weapon","armour","jewellery"}
            or any(not 0 <= v <= req.budget for v in req.limits.values())
            or not 0 < sum(req.limits.values()) <= req.budget + 1e-8):
        raise HTTPException(400, "Проверь распределение бюджета / Invalid budget allocation")
    if req.ranking not in ("score", "efficiency") or req.mode not in MODES or not 1 <= len(req.candidates) <= 500:
        raise HTTPException(400, "Invalid trade shortlist")
    with session.lock:
        session.require(req.build)
        pool = session.cache.get(("trade-candidates", req.currency), {})
        groups = {item["slot"]:_gear_category(item) for item in session.engine.equipped_item_details()}
        def priority(value, cost):
            return value / cost if req.ranking == "efficiency" and cost else value
        slots = {}
        for key in dict.fromkeys(req.candidates):
            if key not in pool:
                raise HTTPException(409, "Повтори поиск после изменения билда / Repeat search after build changes")
            slot, identity, cost, _, score = pool[key]
            if slot not in groups or (req.limits and cost > req.limits[groups[slot]]):
                continue
            slots.setdefault(slot, []).append((key, identity, cost, score))
        # Keep both high-scoring and low-cost partial sets so cheaper paths can still grow.
        states = [(0., 0., (), frozenset())]
        for slot, offers in slots.items():
            category = groups[slot]
            expanded = list(states)
            for spent, value, keys, used in states:
                remaining = req.budget - spent
                if req.limits:
                    subtotal = sum(pool[k][2] for k in keys if groups[pool[k][0]] == category)
                    remaining = min(remaining, req.limits[category] - subtotal)
                for key, identity, cost, gain in offers:
                    if cost <= remaining + 1e-8 and identity not in used:
                        expanded.append((spent+cost, value+gain, keys+(key,), used | {identity}))
            ranked = sorted(expanded, key=lambda x: (-priority(x[1], x[0]), x[0]))
            frontier, cheapest = [], float("inf")
            for row in ranked:
                if row[0] < cheapest:
                    frontier.append(row)
                    cheapest = row[0]
            states = list(dict.fromkeys(ranked[:80] + frontier[:80] + frontier[-40:]))
        engine, profile = session.engine, session.profile
        cfg = profile.config()
        base = engine.what_if(config=cfg)
        weights = defence_weights(survivable_hits(engine, profile))
        best, checked = None, 0
        singles = [((k,),cost) for offers in slots.values() for k,_,cost,_ in offers if cost <= req.budget]
        choices = [(keys,cost) for cost,_,keys,_ in states if len(keys)>1][:36]
        choices.extend(sorted(singles,key=lambda x:-priority(pool[x[0][0]][4],x[1]))[:12])
        for keys, cost in choices:
            try:
                with engine.swapped_items({pool[k][0]:pool[k][3] for k in keys}):
                    new = engine.what_if(config=cfg)
            except PobError:
                continue
            checked += 1
            if any(new.get(k, 0) < min(0, base.get(k, 0)) for k in ("SpiritUnreserved", "ManaUnreserved")):
                continue
            if any(new.get("Req"+a,0)-new.get(a,0)>max(0,base.get("Req"+a,0)-base.get(a,0)) for a in ("Str","Dex","Int")):
                continue
            resist = {k:new[k+"Resist"]-base[k+"Resist"] for k in ("Fire","Cold","Lightning","Chaos")
                      if k+"Resist" in new and k+"Resist" in base}
            if req.keep_resists and any(v < -0.01 for v in resist.values()):
                continue
            changes = metric_changes(new,base)
            value = report_score(SimpleNamespace(one=changes),req.mode,weights)
            if value > 0 and (best is None or (priority(value,cost),-cost) > (priority(best["score"],best["cost"]),-best["cost"])):
                best = dict(keys=keys,cost=cost,score=value,changes=changes,resist=resist,
                            attributes={k:new.get(k,0)-base.get(k,0) for k in ("Str","Dex","Int")})
        if best and req.limits:
            best["spent"] = {cat:sum(pool[k][2] for k in best["keys"] if groups[pool[k][0]] == cat)
                             for cat in req.limits}
        return _json(dict(best=best,checked=checked))


def _profile_path() -> Path:
    return PROJECT_BUILDS / f"{session.path.stem}.profile.json"


def _profile_raw() -> dict:
    p = _profile_path()
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    # No profile yet: offer what the build itself says, so a fresh build never inherits another build's answers.
    return {"main_skill": {}, "rage": session.bp.rage, "mana_sustained": False, "league": None,
            "corrections": [], "notes": []}


@app.put("/api/profile")
def save_profile(raw: dict):
    with session.lock:
        session.require()
        for c in raw.get("corrections", []):
            if not session.engine.can_parse_mod(c.get("mod", "")):
                raise HTTPException(400, f"PoB не понимает строку поправки: {c.get('mod')!r}")
        path = _profile_path()
        before = path.read_text(encoding="utf-8") if path.exists() else None
        if before:  # the levelling and quest answers are saved by their own pages
            raw = {k: v for k, v in json.loads(before).items()
                   if k in ("leveling", "quests", "author", "conditions", "weapon_sets", "damage_mix")} | raw
        path.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            session.load(str(session.path))
        except (PobError, OSError, ValueError, TypeError, KeyError) as err:
            # a profile the build cannot open with is not kept: the previous one comes back
            if before is None:
                path.unlink(missing_ok=True)
            else:
                path.write_text(before, encoding="utf-8")
            _errors(lambda: session.load(str(session.path)))
            raise HTTPException(400, f"профиль не сохранён: {err}")
        return _json(_summary())


# ---------- the build author's constructor: notes and lists over any block, game things picked by a search ----------
_author_game: dict = {}  # lang -> the game's gems, uniques, bases, runes and terms for the search (the same for every build)


def _author_index(lang: str) -> list[dict]:
    """Everything a token can be: the game's things (read once) and the open build's passives (its own tree)."""
    e = session.engine
    if lang not in _author_game:
        weapons = {g["name"]: g.get("weapons", []) for g in e.gem_catalog()}
        _author_game[lang] = {
            "gems": [{"name": g["name"], "support": g["support"], "tags": g.get("tags", []),
                      "weapons": weapons.get(g["name"], [])} for g in e.gem_texts()],
            "uniques": [{k: u.get(k) for k in ("name", "base", "type", "lines")}
                        for u in session.cached("unique-catalog", e.unique_catalog)],
            "bases": e.item_bases(), "runes": e.rune_catalog(), "terms": glossary.entries(lang),
            "names": gamedata.load_names(lang) if lang != "en" else {}}
    g = _author_game[lang]
    nodes = session.cached(("tree-graph", len(session.plan["log"]) if session.plan else -1), _tree_graph_with_icons)["nodes"]
    return session.cached(("author-index", lang), lambda: author.build_index(
        g["gems"], g["uniques"], g["bases"], g["runes"], nodes, g["terms"], g["names"], local=lang != "en"))


@app.get("/api/lookup")
def lookup(q: str, kinds: str = "", lang: str = "ru", limit: int = 30, build: str | None = None):
    """One search over everything the author can write into a text: gems, uniques, bases, runes, passives, terms."""
    want = [k for k in kinds.split(",") if k in author.KINDS] or None
    with session.lock:
        session.require(build)
        return _errors(lambda: author.search(_author_index(lang), q, want, max(1, min(limit, 60))))


@app.get("/api/lookup/item")
def lookup_item(kind: str, id: str, lang: str = "ru", build: str | None = None):
    """What a token's card shows: a unique's lines, a base's kind and implicit, a rune's lines by item kind, a
    passive's lines, a term's text (a gem's card comes from /api/gems)."""
    with session.lock:
        session.require(build)
        e = session.engine
        if kind == "unique":
            u = next((u for u in session.cached("unique-catalog", e.unique_catalog) if u["name"] == id), None)
            return {"name": id, "base": u["base"], "lines": u["lines"], "level": u["level"]} if u else None
        if kind == "base":
            b = next((b for b in _item_data()["bases"] if b["name"] == id), None)
            return {"name": id, "type": b["type"], "subType": b["subType"], "level": b["level"],
                    "implicit": b["implicit"]} if b else None
        if kind == "rune":
            r = next((r for r in session.cached("rune-catalog", e.rune_catalog) if r["name"] == id), None)
            return r
        if kind == "passive":
            nid = id.split("|")[0]
            graph = session.cached(("tree-graph", len(session.plan["log"]) if session.plan else -1), _tree_graph_with_icons)
            n = next((n for n in graph["nodes"] if str(n["id"]) == nid), None)
            return {"id": n["id"], "name": n["name"], "type": n["type"], "stats": n["stats"], "asc": n["asc"],
                    "img": n.get("img", "")} if n else None
        if kind == "term":
            return glossary.entries(lang).get(id)
        raise HTTPException(400, f"неизвестный вид {kind!r}")


@app.get("/api/author")
def author_get(build: str | None = None):
    """The author's notes and lists of the open build."""
    with session.lock:
        session.require(build)
        doc = _profile_raw().get("author") or {}
        return {"blocks": doc.get("blocks") or {}}


class AuthorBlock(BaseModel):
    id: str
    text: str | None = None  # the note shown at once
    tip: str | None = None  # the one shown over the element
    label: str | None = None  # the author's own label of the note
    items: list[str] | None = Field(None, alias="list")
    links: list[list[str]] | None = None  # a levelling stage's skill links
    level: int | None = None  # a level the author sets (the build's start)
    mods: dict[str, list[str]] | None = None  # a stage's bases -> the mods the author picked for them
    graph: dict | None = None  # the skills' canvas: groups' places, arrows, conditions (the dummy reads it)


@app.put("/api/author/block")
def author_set(req: AuthorBlock, build: str | None = None):
    """One block of the author's layer set (an empty one removed), kept in the build's profile."""
    with session.lock:
        session.require(build)
        path = _profile_path()
        raw = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        try:
            raw["author"] = author.set_block(raw.get("author"), req.id,
                                             {"text": req.text, "tip": req.tip, "label": req.label, "list": req.items,
                                              "links": req.links, "level": req.level, "mods": req.mods,
                                              "graph": req.graph})
        except author.AuthorError as err:
            raise HTTPException(400, str(err))
        journal.write_atomic(path, json.dumps(raw, ensure_ascii=False, indent=2))
        result = {"id": req.id, "block": raw["author"]["blocks"].get(req.id)}
        if req.id == dummy.GRAPH_BLOCK:
            session.cache.clear()
            _first_damage_mix(strict=True)
            _set_damage_mix(session.bp.damage_mix)
            session.cache.clear()
            session.assistant = session.toolbox = None
            result["mix"] = session.bp.damage_mix
        return result


@app.get("/api/constructor/layout")
def constructor_layout(stage: str = "max", build: str | None = None):
    """The character laid out for the author's constructor, by section, each element with the id its notes are
    kept under (poe2lab.constructor). Nothing is calculated. `stage`: the build itself (max) or its Мин (min).
    A build with the player's character in it is laid out as the build, not the character."""
    if stage not in constructor.STAGES:
        raise HTTPException(400, f"неизвестный этап {stage!r}")
    with session.lock:
        session.require(build)
        name = session.path.stem
        minimum = library.min_path(name)

        def compute():
            if stage == "max" and session.main is None:
                return constructor.layout(session.engine)
            source = minimum if stage == "min" else session.path
            if not source.exists():
                raise HTTPException(404, "у билда нет этапа «Мин»: загрузи его из PoB")
            engine = open_build(source, corrections=False, profile_of=session.path)[0]
            return constructor.layout(engine, stage=stage)

        key = ("ctor-layout", stage, minimum.stat().st_mtime if stage == "min" and minimum.exists() else 0)
        return _json(session.cached(key, compute) | {"stages": {"max": True, "min": minimum.exists()}})


def _guide_engine():
    """The build as its file has it (the guide): the open engine, or the recorded build when the player's character
    is in it."""
    return session.engine if session.main is None else _reference(RECORDED)[1]


@app.get("/api/constructor/leveling")
def constructor_leveling(build: str | None = None):
    """What the levelling editor shows before anything is calculated: the stages (levels, penalty, passive points,
    the campaign's resistances by then) and from which level each gem can be had."""
    with session.lock:
        session.require(build)
        return _json(session.cached("ctor-leveling", lambda: constructor.leveling_info(_guide_engine())))


def _guide_switch():
    """When the build starts working and why (poe2lab.analysis.leveling.switch), for the guide."""
    engine = _guide_engine()
    bp = session.bp
    cfg = MapProfile(rage=bp.rage, mana_sustained=bp.mana_sustained).config()
    return session.cached(("ctor-switch",), lambda: leveling.switch(engine, cfg, True, None, None, bp.rage, bp.mana_sustained))


@app.get("/api/constructor/start")
def constructor_start(build: str | None = None):
    """The build's start as the program sees it: the level its mechanics work from, the pieces that hold it there
    (each with the level it can be had from and what the build loses without it) and the build tried at that level."""
    with session.lock:
        session.require(build)
        return _json(_errors(_guide_switch))


class StartCheck(BaseModel):
    level: int


@app.post("/api/constructor/start-check")
def constructor_start_check(req: StartCheck, build: str | None = None):
    """The build tried as a character of the level the author says it starts at: does it work there."""
    if not 1 <= req.level <= 100:
        raise HTTPException(400, "уровень от 1 до 100")
    with session.lock:
        session.require(build)
        sw = _errors(_guide_switch)
        spirit = next((p.get("need", 0) for p in sw["parts"] if p["kind"] == "spirit"), 0)
        bp = session.bp
        return _json(_errors(lambda: leveling.try_level(_guide_engine(), req.level, bp.rage, bp.mana_sustained, spirit)))


class StageCheck(BaseModel):
    level: int
    links: list[list[str]] = []  # each an active gem's token and its supports' ("gem:Maul", "support:Rage I")
    weapon: list[str] = []  # a base or a unique, and runes
    tree: list[str] = []  # passives in the order taken ("passive:<id>|<name>")
    gear: list[str] = []  # the stage's other gear: bases and uniques
    mods: dict[str, list[str]] = {}  # a base's token -> the mods the author picked for it (mod ids)


def _rare_text(name: str, level: int, mod_ids: list[str]) -> str | None:
    """A base with the author's mods as a rare item PoB reads: each mod about as it rolls (the middle of its range),
    the base's own implicit too. None: no mod of these is known."""
    db = session.db()
    by_id = {m.id: m for m in db.mods}
    lines = [mid_roll(line) for i in mod_ids if i in by_id for line in by_id[i].lines]
    if not lines:
        return None
    implicit = [mid_roll(x) for x in ((db.bases.get(name) or {}).get("implicit") or "").split("\n") if x.strip()]
    return "\n".join(["Rarity: RARE", "Picked", name, f"Item Level: {level}", f"Implicits: {len(implicit)}",
                      *implicit, *lines])


@app.get("/api/constructor/base-mods")
def constructor_base_mods(base: str, level: int = 100, build: str | None = None):
    """The mods a base can have at an item level, prefixes and suffixes: each family once, its best tier the level
    allows (poe2lab.data.moddb) - what the author picks a levelling item's mods from."""
    with session.lock:
        session.require(build)
        db = session.db()
        b = db.bases.get(base)
        if not b:
            raise HTTPException(404, f"нет такой базы: {base}")
        rows = sorted(db.best_tiers(b["tags"], max(1, min(level, 100))), key=lambda m: (m.type, m.group, m.lines))
        return _json({"base": base, "type": b["type"], "level": level, "implicit": b.get("implicit") or "",
                      "mods": [{"id": m.id, "type": m.type, "lines": list(m.lines), "level": m.level, "group": m.group,
                                "tags": list(m.tags)} for m in rows]})


@app.post("/api/constructor/stage-check")
def constructor_stage_check(req: StageCheck, build: str | None = None):
    """A levelling stage worked out in PoB: a character of the build's ascendancy at the stage's level with the
    author's links, weapon and passives (poe2lab.constructor.check_stage)."""
    if not 1 <= req.level <= 100:
        raise HTTPException(400, "уровень от 1 до 100")
    with session.lock:
        session.require(build)
        try:
            items = {tok: text for tok, ids in req.mods.items() if tok.startswith("base:")
                     and (text := _rare_text(tok.split(":", 1)[1], req.level, ids))}
            return _json(constructor.check_stage(_guide_engine(), req.level, req.links, req.weapon, req.tree,
                                                 req.gear, items))
        except (PobError, ValueError) as err:
            raise HTTPException(400, f"не удалось собрать этап: {err}")


class LinkPick(BaseModel):
    level: int
    weapons: list[str] | None = None  # the weapon types (and "spell") to try; none given: all


_link_picks: dict = {}  # (build, its state, level, weapons) -> the pick: a minute of work, the same while they hold


@app.get("/api/constructor/link-pick/weapons")
def constructor_link_pick_weapons(level: int, build: str | None = None):
    """The weapons a pick can try at a level: each type with the plain base a character of the level wears, and
    spells - the list the player picks from before the pick (poe2lab.analysis.linkpick.weapon_options)."""
    if not 2 <= level <= 100:
        raise HTTPException(400, "уровень от 2 до 100")
    from ..analysis import linkpick
    with session.lock:
        session.require(build)
        bases = session.cached(("item-bases",), lambda: session.engine.item_bases())
    return _json({"level": level, "weapons": linkpick.weapon_options({"level": level, "bases": bases})})


@app.post("/api/constructor/link-pick")
def constructor_link_pick(req: LinkPick, build: str | None = None):
    """Links for a levelling stage picked by PoB (poe2lab.analysis.linkpick): every skill the level gives with every
    weapon, the best supports, grouped by what the damage is, each theme's 2-3 skills and its first passives. What
    it needs from the build is taken under the lock; the minute of work runs in engines of its own."""
    if not 2 <= req.level <= 100:
        raise HTTPException(400, "уровень от 2 до 100")
    from ..analysis import linkpick
    with session.lock:
        session.require(build)
        chosen = sorted(set(req.weapons)) if req.weapons is not None else None
        if chosen is not None and not chosen:
            raise HTTPException(400, "выбери хотя бы одно оружие")
        key = (session.path.stem, session._state_of(), req.level, tuple(chosen or ()))
        if key in _link_picks:
            return _json(_link_picks[key])
        try:
            ctx = linkpick.inputs(_guide_engine(), req.level)
        except (PobError, ValueError) as err:
            raise HTTPException(400, f"не удалось собрать персонажа: {err}")
    result = linkpick.run(ctx, chosen=chosen)
    _link_picks[key] = result
    return _json(result)


class StageCode(BaseModel):
    code: str  # a PoB code or a pobb.in link


@app.post("/api/constructor/min")
def constructor_set_min(req: StageCode, build: str | None = None):
    """The build's Мин stage loaded from PoB (the previous one to builds/.trash)."""
    with session.lock:
        session.require(build)
        try:
            return library.set_min(session.path.stem, req.code)
        except library.LibraryError as err:
            raise HTTPException(400, str(err))


@app.post("/api/constructor/max")
def constructor_set_max(req: StageCode, build: str | None = None):
    """The build itself (its Макс) brought up to date from PoB - the author played on and changed things: the notes
    stay under their elements' ids (the ones whose element is gone the constructor lists to move or drop). With the
    player's character in the build, it is the build that changes here, not the character."""
    with session.lock:
        session.require(build)
        name = session.path.stem
        try:
            library.replace(name, req.code)
        except library.LibraryError as err:
            raise HTTPException(400, str(err))
        _errors(lambda: session.load(name))
        return _json(_summary())


@app.delete("/api/constructor/min")
def constructor_clear_min(build: str | None = None):
    with session.lock:
        session.require(build)
        try:
            library.clear_min(session.path.stem)
        except library.LibraryError as err:
            raise HTTPException(400, str(err))
        return {"ok": True}


# ---------- every gem the game gives, for the hover card of any gem name (not only the open build's) ----------
_gem_texts: list = []


@app.get("/api/gems")
def gems_all():
    with session.lock:
        session.require()
        if not _gem_texts:  # the game's gems do not change while the server runs
            _gem_texts.extend({k: g[k] for k in ("name", "support", "description", "lines", "tags")}
                              for g in session.engine.gem_texts())
        return _gem_texts


# ---------- the campaign's rewards: which to take (poe2lab.analysis.quests) ----------
@app.get("/api/quests")
def quests_get(mode: str = "balanced", build: str | None = None):
    if mode not in MODES:
        raise HTTPException(400, f"неизвестная цель {mode!r}")
    with session.lock:
        session.require(build)
        return _json(session.cached(("quests", mode), lambda: quest_rewards.rewards(session.engine, session.profile, mode)))


class QuestAnswer(BaseModel):
    var: str
    value: str | bool


@app.post("/api/quests")
def quests_save(req: QuestAnswer | list[QuestAnswer], mode: str = "balanced", build: str | None = None):
    """Validate the entire selection before updating the profile and PoB once."""
    with session.lock:
        session.require(build)
        answers = req if isinstance(req, list) else [req]
        rows = session.engine.quest_rewards()
        if mode not in MODES or not answers or any(
                not quest_rewards.valid(rows, answer.var, answer.value) for answer in answers):
            raise HTTPException(400, "нет такой награды или варианта")
        values = {answer.var: answer.value for answer in answers}
        path = _profile_path()
        raw = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        raw["quests"] = (raw.get("quests") or {}) | values
        path.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
        session.bp.quests = raw["quests"]
        session.engine.set_config_input(values)
        session.cache.clear()  # every number moves with it
        session.ref = None  # a reference build opens with the profile again
        session.assistant = session.toolbox = None
        return _json(session.cached(("quests", mode), lambda: quest_rewards.rewards(session.engine, session.profile, mode)))


# ---------- a skill's weapon set (the game keeps it per skill; the character's data loses it) ----------
class WeaponSetAnswer(BaseModel):
    group: int
    set: int  # 1, 2; 0 - both


@app.post("/api/weapon-set")
def weapon_set_save(req: WeaponSetAnswer, build: str | None = None):
    """Bind a skill group to a weapon set, as the player did in game: kept in the build profile by the group's skills'
    names and set in PoB, so the skill is computed with that set's weapons everywhere."""
    with session.lock:
        session.require(build)
        if req.set not in (0, 1, 2):
            raise HTTPException(400, "набор оружия: 1, 2 или 0 (оба)")
        g = next((g for g in session.engine.socket_groups() if g["index"] == req.group), None)
        if g is None or not g["skills"]:
            raise HTTPException(404, "нет такой группы камней")
        if g["fixedSet"]:
            raise HTTPException(400, "умение даёт предмет: его набор — набор предмета")
        path = _profile_path()
        raw = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        sets = raw.get("weapon_sets") or {}
        for name in g["skills"]:
            sets[name] = req.set
        raw["weapon_sets"] = {k: v for k, v in sets.items() if v}
        path.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
        session.bp.weapon_sets = raw["weapon_sets"]
        session.engine.set_group_weapon_set(req.group, req.set)
        session.cache.clear()  # every number of the skill moves with it
        session.ref = None
        session.assistant = session.toolbox = None
        return _json({"group": req.group, "set": req.set})


# ---------- levelling up to the build (poe2lab.analysis.leveling) ----------
class LevelingAnswers(BaseModel):
    way: str
    trade: bool = True
    pace: str = "fast"  # fast | safe
    novice: bool = False


def _leveling_view():
    """The ways the build's class can level, the player's answers (the build profile's "leveling") and the roadmap
    for them. It is about the build as its file has it - the guide - also when the player's character is in it;
    the character's level then marks where the player is."""
    if session.main is not None:
        _, engine, bp = _reference(RECORDED)
        here = session.engine.info()["level"]
    else:
        engine, bp, here = session.engine, session.bp, None
    answers = _profile_raw().get("leveling") if _profile_path().exists() else None
    ways = session.cached(("leveling-ways",), lambda: leveling.ways(engine))
    road = None
    if answers:
        key = ("leveling", json.dumps(answers, sort_keys=True))
        road = session.cached(key, lambda: leveling.roadmap(engine, bp.rage, bp.mana_sustained, answers, here))
    return _json({"ways": ways, "answers": answers, "roadmap": road, "characterLevel": here})


def _leveling_starter() -> dict | None:
    """The league starter the player levels with: the one chosen as the way (Overview, levelling), else the first
    starter way of the build's class (they come first, most like the build first); its gems step by step. None: no
    starter for the class."""
    engine = _reference(RECORDED)[1] if session.main is not None else session.engine
    ways = session.cached(("leveling-ways",), lambda: leveling.ways(engine))["ways"]
    answers = (_profile_raw().get("leveling") or {}) if _profile_path().exists() else {}
    chosen = next((w for w in ways if w["id"] == answers.get("way") and w.get("starter")), None)
    way = chosen or next((w for w in ways if w.get("starter")), None)
    st = way and next((s for s in starters.load() if "starter:" + s["id"] == way["id"]), None)
    if not st:
        return None
    steps = leveling.starter_gems(st)
    # before a video's own skills drop: the skills of the way most like it, as the levelling plan has them
    early = [s for s in way["skills"] if s.get("until")]
    if early:
        steps = [s | {"before": True} for s in leveling.starter_gems({"skills": early})] + steps
    return {"id": way["id"], "title": st["title"], "url": st.get("url", ""), "source": st["source"],
            "profile": st.get("profile", ""), "mainSkill": st["mainSkill"], "chosen": chosen is not None,
            "steps": steps}


@app.get("/api/leveling")
def leveling_get(build: str | None = None):
    with session.lock:
        session.require(build)
        return _errors(_leveling_view)


@app.post("/api/leveling")
def leveling_save(req: LevelingAnswers, build: str | None = None):
    """The player's answers kept in the build profile, and the roadmap for them."""
    if req.pace not in ("fast", "safe"):
        raise HTTPException(400, f"неизвестный темп {req.pace!r}")
    with session.lock:
        session.require(build)
        path = _profile_path()
        raw = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        raw["leveling"] = req.model_dump()
        path.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
        return _errors(_leveling_view)


@app.post("/api/chat")
def chat(req: ChatRequest):
    cfg = LLMConfig.current()
    if cfg is None:
        raise HTTPException(400, "ИИ не настроен: выберите провайдера и введите ключ на вкладке «Ассистент»")
    with _chat_lock:  # one conversation at a time
        with session.lock:
            session.require()
            if session.assistant is None:
                target, target_text, target_names = _assistant_target()
                # the tools take the build's lock themselves: the model's answer is awaited without holding it
                session.toolbox = Toolbox(session.engine, session.profile, session.db(), target, lock=session.lock)
                names = i18n(req.lang)["names"] if req.lang != "en" else {}
                glossary = build_glossary(session.engine, names, target_names) if names else None
                session.assistant = Assistant(make_client(cfg), session.toolbox,
                                              build_context(session.engine, session.bp, glossary,
                                                            session.profile.config(), target_text),
                                              style=load_settings().get("style", "short"))
            assistant, toolbox = session.assistant, session.toolbox
        start = len(assistant.tool_log)
        try:
            answer = assistant.ask(req.message)
        except LLMError as err:
            raise HTTPException(502, str(err))
        return {"answer": answer, "tools": assistant.tool_log[start:], "proposals": toolbox.proposals}


_chat_lock = threading.Lock()


class PromptRequest(BaseModel):
    question: str
    size: str = "compact"  # compact | full
    style: str = "short"
    lang: str = "ru"


@app.post("/api/chat/prompt")
def chat_prompt(req: PromptRequest):
    """A prompt for any chat AI, no key needed: the question, the rules, the build and PoB's reports for its topic
    (poe2lab.assistant.prompt) - the player copies it into ChatGPT, DeepSeek, Claude, Gemini."""
    if not req.question.strip():
        raise HTTPException(400, "напиши вопрос")
    with session.lock:
        session.require()
        target, target_text, target_names = _assistant_target()
        names = i18n(req.lang)["names"] if req.lang != "en" else {}
        glossary = build_glossary(session.engine, names, target_names) if names else None
        return _json(prompt_builder.make(session.engine, session.bp, session.profile, session.db(), req.question,
                                         size=req.size, style=req.style, lang=req.lang, glossary=glossary,
                                         target=target, target_text=target_text))


def _assistant_target() -> tuple[dict | None, str | None, list[str]]:
    """The build the profile names as the target, loaded (as the comparison reference), its picture next to the
    character's for the assistant's context, and the names it brings (for their official translations);
    (None, None, []) without one or when it cannot be opened."""
    name = session.bp.target if session.bp else None
    if not name and session.main is None:
        return None, None, []
    try:  # with the player's character in the build and no target named, the build itself is the guide
        _, engine, bp = _reference(name or RECORDED)
    except HTTPException:
        return None, None, []
    from ..analysis.target import context_text, summary
    profile = MapProfile.for_level(engine.info()["level"], rage=bp.rage, mana_sustained=bp.mana_sustained)
    name = name or f"{session.path.stem} (гайд)"
    target = {"name": name, "engine": engine, "profile": profile}
    goal = summary(engine, profile.config(), name)
    names = goal["notables"] + goal["ascendancyNotables"] + goal["keystones"] + [s["name"] for s in goal["skills"]]
    return target, context_text(summary(session.engine, session.profile.config(), session.path.stem), goal), names


# ---------- the player's own AI app over MCP (poe2lab.mcpserver, poe2lab.mcpconnect) ----------
@app.get("/api/mcp")
def mcp_status():
    return mcpconnect.status()


@app.post("/api/mcp/claude-desktop")
def mcp_connect():
    try:
        return mcpconnect.connect()
    except mcpconnect.ConnectError as err:
        raise HTTPException(400, str(err))


@app.delete("/api/mcp/claude-desktop")
def mcp_disconnect():
    try:
        return mcpconnect.disconnect()
    except mcpconnect.ConnectError as err:
        raise HTTPException(400, str(err))


@app.post("/api/chat/reset")
def chat_reset():
    session.assistant = session.toolbox = None
    return {"ok": True}


@app.get("/api/atlas")
def atlas_view():
    """The Atlas passive tree from the installed game, and what a beginner takes first (poe2lab.atlas)."""
    with _game_lock:  # the same extractor the texts' unpack uses
        try:
            game = gamedata.game_dir()
            if game is None:
                raise gamedata.GameDataError("Path of Exile 2 не найдена — дерево атласа берётся из файлов игры")
            return atlas.guide(game)
        except (gamedata.GameDataError, OSError) as err:
            raise HTTPException(400, str(err))


@app.get("/api/endgame/mods")
def endgame_mods():
    """Precursor Tablets' and Waystones' modifiers from the installed game, by what they are good for (poe2lab.endgame)."""
    with _game_lock:
        try:
            game = gamedata.game_dir()
            if game is None:
                raise gamedata.GameDataError("Path of Exile 2 не найдена — моды плиток и карт берутся из файлов игры")
            return endgame.guide(game)
        except (gamedata.GameDataError, OSError) as err:
            raise HTTPException(400, str(err))


@app.get("/api/endgame/farm")
def endgame_farm():
    """The farming options ranked by what their loot trades for now on poe.ninja (the chosen league)."""
    try:
        result = endgame.farm()
    except OSError as err:
        raise HTTPException(502, f"нет цен poe.ninja: {err}")
    with _game_lock:
        return endgame.farm_art(result, gamedata.game_dir())


@app.get("/api/endgame/strategies")
def endgame_strategies(lang: str = "ru"):
    """The farming strategies with how to set each up (poe2lab.farmguide), and their pictures."""
    with _game_lock:
        art = endgame.item_art(farmguide.ART.values(), gamedata.game_dir())
    return {"strategies": farmguide.strategies(lang if lang in ("ru", "en") else "ru", art)}


# the poe.ninja categories the strategies' items are in (omens are "Ritual"), and the uniques they hunt (Mageblood)
INCOME_TYPES = ("Currency", "Ritual", "Abyss", "Breach", "Delirium", "Fragments", "Expedition")


@app.get("/api/endgame/income")
def endgame_income(lang: str = "ru"):
    """What each farming strategy brings and costs at poe.ninja's prices now, in the chosen league
    (poe2lab.farmguide.income), with the items' pictures."""
    try:
        league = ninja.chosen_league() or ninja.leagues()[0]
        book = PriceBook.load(league, INCOME_TYPES)
        uniques = ninja.unique_prices(league, ("UniqueAccessories",))
    except (OSError, IndexError) as err:
        raise HTTPException(502, f"нет цен poe.ninja: {err}")

    def price(name: str) -> float | None:
        p = book.get(name)
        return p.divine if p else (uniques.get(name) or {}).get("div")
    with _game_lock:
        art = endgame.item_art(farmguide.income_items(), gamedata.game_dir())
    return {"league": league, "exaltedPerDivine": book.exalted_per_divine, "art": art,
            "strategies": farmguide.income(price, lang if lang in ("ru", "en") else "ru")}


# ---- the dummy: the build's damage per second on dummies laid out by hand, all its skills at once ----

def _dummy_path() -> Path:
    """The dummy's layout of the open build (the page's): beside its profile, apart from it - a dummy moved does not
    count the build's results anew, only a mix that moved does."""
    return PROJECT_BUILDS / f"{session.path.stem}.dummy.json"


def _dummy_scenario() -> dict | None:
    path = _dummy_path()
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    except (OSError, ValueError):
        return None


def _skill_graph() -> dict | None:
    """The author's skills canvas of the open build (the constructor's arrows and conditions): what the dummy reads."""
    path = _profile_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except (OSError, ValueError):
        return None
    return (((raw.get("author") or {}).get("blocks") or {}).get(dummy.GRAPH_BLOCK) or {}).get("graph")


def _with_graph(scenario: dict, catalogue: list[dict]) -> dict:
    return dummy.apply_graph(scenario, catalogue, _skill_graph())


def _dummy_catalogue() -> list[dict]:
    return session.cached("dummy-skills", lambda: dummy.skills(session.engine, _game_texts("ru")))


def _set_damage_mix(mix: list[dict]):
    """The dummy's skills and shares as every number's damage: kept in the build profile, put on the engine."""
    path = _profile_path()
    raw = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    raw["damage_mix"] = [{k: m[k] for k in ("name", "group", "index", "dps", "share", "coef")} for m in mix]
    journal.write_atomic(path, json.dumps(raw, ensure_ascii=False, indent=2))
    session.bp.damage_mix = raw["damage_mix"]
    apply_damage_mix(session.engine, session.bp.damage_mix)
    session.ref = None  # the guide counted the same way: opened anew with the profile


def _layout_key(layout: dict | None) -> str:
    # Preserve skill order: it breaks ties in the rotation. The layout is separate
    # from the profile, so moving a dummy must not invalidate unrelated reports.
    return hashlib.sha256(json.dumps(layout, separators=(",", ":")).encode()).hexdigest()


def _first_damage_mix(strict=False):
    """Restore the initial damage shares, without writing defaults into the profile."""
    saved = _dummy_scenario()
    key = ("dummy-mix-default", _layout_key(saved))

    def compute():
        catalogue = _dummy_catalogue()
        layout = saved or dummy.default_scenario(catalogue)
        scenario = _with_graph(layout, catalogue) | {"config": session.profile.config()}
        result = dummy.calc(session.engine, scenario, catalogue)
        return [{k: m[k] for k in ("name", "group", "index", "dps", "share", "coef")}
                for m in dummy.mix_of(session.engine, catalogue, result, session.profile.config())]

    try:
        # Keep failures outside cached(): a transient PoB error must never become
        # the saved empty rotation on the next launch.
        mix = session.cached(key, compute)
    except Exception as err:
        if strict:
            raise
        log.warning("dummy mix: %s", err)
        mix = []
    session.bp.damage_mix = mix
    apply_damage_mix(session.engine, mix)


@app.get("/api/dummy/skills")
def dummy_skills(build: str | None = None):
    """The build's skills as the dummy uses them (poe2lab.analysis.dummy.skills), the layout kept for the build
    (none yet: the page's own or the default) and what the build's damage is made of now."""
    with session.lock:
        session.require(build)
        with dummy.keep_main(session.engine):
            current = session.engine.what_if(config=session.profile.config())
            catalogue = _dummy_catalogue()
            saved = _dummy_scenario()
            default = dummy.default_scenario(catalogue)
            effective = _with_graph(default, catalogue)
            audit = {k: current.get(k) for k in ("Life", "EnergyShield", "ManaUnreserved", "ManaRegenRecovery",
                                                 "Spirit", "SpiritUnreserved", "FireResist", "ColdResist",
                                                 "LightningResist", "ChaosResist")}
            return _json({"audit": audit, "skills": catalogue, "kinds": list(dummy.KINDS), "states": list(dummy.STATES),
                          "scenario": saved, "defaultScenario": default, "graph": effective.get("graph") or [],
                          "mirrorSpread": dummy.MIRROR_SPREAD,
                          "mix": session.bp.damage_mix})


class DummyScenario(BaseModel):
    scenario: dict


@app.post("/api/dummy/calc")
def dummy_calc(req: DummyScenario, build: str | None = None, preview: bool = False, replay: bool = False,
               breakdown: bool = False):
    """The build's damage per second on the scenario's dummies (poe2lab.analysis.dummy.calc). The layout is kept for
    the build, and its skills' shares become every number's damage when they moved (mixChanged: count all anew)."""
    if len(req.scenario.get("dummies") or []) > 60:
        raise HTTPException(400, "не больше 60 манекенов")
    with session.lock:
        session.require(build)
        # Keep one full fight and one selected-skill replay separately. Skip
        # transient scoring requests (rotation, position and skill comparisons).
        replay_key = "dummy-trial" if preview else "dummy-last"
        if not preview or (replay and not breakdown):
            layout_key = _layout_key(req.scenario)
            state = session._state_of()
            if state and (preview or _dummy_scenario() == req.scenario):
                kept = resultcache.get(state, replay_key)
                if kept is not resultcache.MISS:
                    snapshot, _ = kept
                    if snapshot["layout"] == layout_key:
                        if preview:
                            return _json(snapshot["result"])
                        return _json(snapshot["result"] | {"mix": session.bp.damage_mix, "mixChanged": False})
        with dummy.keep_main(session.engine):
            catalogue = _dummy_catalogue()
            # the enemy the build is counted against (its Rage, its map) under the dummy's own settings
            # the author's canvas on it (its arrows and conditions), then the enemy's config
            scenario = _with_graph(req.scenario, catalogue)
            result = dummy.calc(session.engine, scenario | {"config": session.profile.config(), "_record": not preview or replay}, catalogue)
            if preview and breakdown:
                return _json({"skills": [{"id":row["id"], "dps":row["dps"]} for row in result["skills"]]})
            if preview and replay:
                if state:
                    resultcache.put(state, replay_key, {"layout": layout_key, "result": result})
                return _json(result)
            if preview:
                return _json({"total": result["total"], "best": result["best"]})
            mix = dummy.mix_of(session.engine, catalogue, result, session.profile.config())
        journal.write_atomic(_dummy_path(), json.dumps(req.scenario, ensure_ascii=False))
        changed = dummy.mix_changed(session.bp.damage_mix, mix)
        if changed:
            _set_damage_mix(mix)
            session.cache.clear()  # every damage number moves with it
            session.assistant = session.toolbox = None
        result = result | {"graph": scenario.get("graph") or []}
        # A new mix changes the profile and engine signature. Save against the
        # committed state so it can also supply the initial shares on reopening.
        state = session._state_of()
        if state:
            resultcache.put(state, ("dummy-mix-default", layout_key), session.bp.damage_mix)
            resultcache.put(state, replay_key, {"layout": layout_key, "result": result})
        return _json(result | {"mix": session.bp.damage_mix, "mixChanged": changed})


@app.post("/api/dummy/guide")
def dummy_guide(req: DummyScenario, build: str):
    with session.lock:
        session.require(build)
        if not session.main or not 1 <= len(req.scenario.get("dummies", [])) <= 60:
            raise HTTPException(400, "Для сравнения нужны персонаж, гайд и цели")
        guide = _guide_engine()
        with dummy.keep_main(guide):
            catalogue = dummy.skills(guide, _game_texts("ru"))
            scenario = dummy.default_scenario(catalogue)
            for key in ("level", "dummies", "char", "always", "rotation"):
                if key in req.scenario:
                    scenario[key] = req.scenario[key]
            scenario = _with_graph(scenario, catalogue)
            result = dummy.calc(guide, scenario | {"config":session.profile.config()}, catalogue)
            return _json({"total":result["total"], "best":result["best"]})


class DummyCheck(BaseModel):
    candidates: list[dict]


@app.post("/api/dummy/check")
def dummy_check(req: DummyCheck, build: str | None = None):
    """The best candidates of a quick estimate run on the dummy itself, one by one (poe2lab.analysis.dummy
    .check_on_dummy): mirrors, crystals and pierces counted, what the estimate leaves out."""
    if not 0 < len(req.candidates) <= 10:
        raise HTTPException(400, "от 1 до 10 кандидатов")
    with session.lock:
        session.require(build)
        scenario = _dummy_scenario()
        if scenario is None:
            with dummy.keep_main(session.engine):
                scenario = dummy.default_scenario(_dummy_catalogue())
        bad = [line for c in req.candidates for line in c.get("mods") or [] if not session.engine.can_parse_mod(line)]
        if bad:
            raise HTTPException(400, f"PoB не понимает строку: {bad[0]!r}")
        scenario = _with_graph(scenario, _dummy_catalogue()) | {"config": session.profile.config()}
        return _json(dummy.check_on_dummy(session.engine, scenario, req.candidates, _game_texts("ru")))


@app.get("/api/glossary")
def glossary_view(lang: str = "ru"):
    """The beginner's glossary page: groups of terms in our own words (poe2lab.glossary)."""
    return {"groups": glossary.groups(lang), "terms": glossary.entries(lang)}


# ---------- craft journal: mods rolled in game -> the hidden mod weights (poe2lab.journal) ----------

recorder = journal.Recorder()
_parsed: dict = {}  # journal record id -> its parsed item: records never change, parsing them once is enough


_bare: dict = {}  # the mod data without a build: the journal does not need one open


def _journal_db() -> ModDB:
    if session.engine is not None:
        return session.db()
    if "db" not in _bare:
        _bare["db"] = ModDB.from_engine(PobEngine())
    return _bare["db"]


def _journal_rows():
    """The journal's records read, and the draws of the current mod pool: records from before a patch that changed
    the mods are shown, not counted."""
    db = _journal_db()
    if "names" not in _bare:
        _bare["names"] = journal.Names(db)  # names do not depend on the build
    return journal.interpret(journal.entries(), db, _bare["names"], _parsed, since=journal.pool_since(db.fingerprint()))


def _estimate_summary(est):
    return {k: v for k, v in est.items() if k != "weights"} if est else None


@app.get("/api/journal")
def journal_view(limit: int = 40):
    with session.lock:
        rows, samples = _journal_rows()
        pool = _journal_db().fingerprint()
    est = journal.load_estimate()
    out = {"recording": recorder.on, "available": recorder.available(), "recordedNow": recorder.count,
           "hotkey": recorder.hotkey, "grade": recorder.grade, "estimate": _estimate_summary(est),
           # weights of the mods before a patch: kept, not used by the crafting simulator
           # (an estimate from before pools were kept counts as this pool's, like the records it came from)
           "estimateOld": bool(est and est.get("pool") not in (None, pool)),
           "applied": bool(crafting.applied(pool)), "appliedOld": crafting.WEIGHTS_FILE.is_file() and not crafting.applied(pool),
           "oldRecords": sum(1 for r in rows if r["how"] == "old_pool"), "minApply": journal.MIN_APPLY_DRAWS}
    classes = {}
    for s in samples:
        c = classes.setdefault(s.item_class, {"records": 0, "draws": 0})
        c["records"] += 1
        c["draws"] += len(s.added)
    shown = []
    for r in rows[::-1][:limit]:
        p = r["parsed"]
        shown.append({"id": r["id"], "t": r["t"], "source": r["source"], "how": r["how"], "detail": r["detail"],
                      "draws": r["draws"],
                      "rarity": p.rarity, "base": p.base, "itemLevel": p.item_level, "problems": p.problems,
                      "grade": r["grade"],
                      "mods": [{"side": m.side, "tier": m.tier, "kind": m.kind, "lines": list(m.mod.lines)}
                               for m in p.mods]})
    return _json(out | {"total": len(rows), "draws": sum(len(s.added) for s in samples), "classes": classes,
                        "entries": shown, "plan": journal.plan(rows, samples), "classNames": _class_names()})


def _class_names():
    if "classes" not in _bare:
        _bare["classes"] = journal.class_names()
    return _bare["classes"]


class RecordRequest(BaseModel):
    on: bool


@app.post("/api/journal/record")
def journal_record(req: RecordRequest):
    if req.on and not recorder.available():
        raise HTTPException(400, "запись буфера обмена работает только в Windows")
    recorder.start() if req.on else recorder.stop()
    return {"recording": recorder.on}


class GradeRequest(BaseModel):
    grade: str


@app.post("/api/journal/grade")
def journal_grade(req: GradeRequest):
    if req.grade not in journal.GRADES:
        raise HTTPException(400, f"неизвестный вид сфер: {req.grade}")
    recorder.grade = req.grade
    return {"grade": recorder.grade}


class JournalText(BaseModel):
    text: str


@app.post("/api/journal/add")
def journal_add(req: JournalText):
    if not journal.is_item_text(req.text):
        raise HTTPException(400, "это не текст предмета: в игре наведи на вещь и нажми Ctrl+Alt+C")
    return journal.add(req.text, "manual", recorder.grade)


@app.delete("/api/journal/entry/{entry_id}")
def journal_remove(entry_id: str):
    if not journal.remove(entry_id):
        raise HTTPException(404, "такой записи нет")
    return {"ok": True}


@app.post("/api/journal/estimate")
def journal_estimate():
    with session.lock:
        _, samples = _journal_rows()
        if not samples:
            raise HTTPException(400, "в журнале нет ни одной пробы этой версии игры — сначала запиши несколько вещей")
        try:
            result = journal.estimate(_journal_db(), samples)
        except ValueError as err:  # a fit gone astray: said, the previous estimate kept
            raise HTTPException(400, str(err))
    journal.save_estimate(result)
    return _json(_estimate_summary(result))


def _drop_craft_results():
    for key in [k for k in session.cache if isinstance(k, tuple) and k[0] == "craft"]:
        del session.cache[key]


@app.post("/api/journal/apply")
def journal_apply():
    est = journal.load_estimate()
    if not est or not isinstance(est.get("weights"), dict):
        raise HTTPException(400, "сначала посчитай веса")
    with session.lock:
        pool = _journal_db().fingerprint()
    if est.get("pool") not in (None, pool):  # None: estimated before pools were kept - of the records this pool counts
        raise HTTPException(400, "веса посчитаны для прошлой версии игры (моды с тех пор изменились) — посчитай заново")
    if est.get("draws", 0) < journal.MIN_APPLY_DRAWS:
        raise HTTPException(400, f"мало проб для крафта: {est.get('draws', 0)} из {journal.MIN_APPLY_DRAWS} — "
                                 "с меньшим числом веса почти случайны; запиши ещё")
    applied = dict(est["weights"]) | {"pool": pool}
    # measured thresholds of Greater / Perfect orbs, once there are enough draws to trust them
    applied["grades"] = {g: {"minLevel": journal.crafting_level(t),
                             "lowFamilies": True if t["lowFamilies"] is None else t["lowFamilies"]}
                         for g, t in (est.get("thresholds") or {}).items() if t["draws"] >= journal.MIN_GRADE_DRAWS}
    journal.write_atomic(crafting.WEIGHTS_FILE, json.dumps(applied))
    with session.lock:
        _drop_craft_results()
    return {"applied": True}


@app.delete("/api/journal/apply")
def journal_unapply():
    crafting.WEIGHTS_FILE.unlink(missing_ok=True)
    with session.lock:
        _drop_craft_results()
    return {"applied": False}


@app.get("/api/journal/export")
def journal_export():
    path = journal.journal_path()
    if not path.is_file():
        raise HTTPException(404, "журнал пуст")
    return FileResponse(path, filename="poe2lab-craft-journal.jsonl", media_type="application/jsonl")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
app.mount("/icons", StaticFiles(directory=icons.ICONS, check_dir=False), name="icons")


@app.get("/")
def index():
    # version static URLs by modification time so browsers never run a stale script
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    for name in ("app.js", "ctor.js", "i18n.js", "pob_labels.js", "treeart.js", "ctgraph.js", "insights.js", "atlas.js", "dummy.js", "arena.js", "app.css"):
        html = html.replace(f"/static/{name}", f"/static/{name}?v={int((STATIC / name).stat().st_mtime)}")
    return HTMLResponse(html, headers={"Cache-Control": "no-cache"})
