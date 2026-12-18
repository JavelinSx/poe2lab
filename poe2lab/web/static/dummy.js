// ---------- the dummy: the build's damage per second on dummies laid out by hand (poe2lab.analysis.dummy) ----------
// The field is in metres: the character at 0,0, the dummies, each skill's target point (its area, or the way its
// projectiles fly), the curses' zones and the Mirrors of Refraction - all dragged by hand. Each skill is used the way
// the player sets it: spammed for a share of the time, on its cooldown, every N seconds, at a rate of its own.
const DM_FIELD = { x0: -4, x1: 22, y0: -9, y1: 9 };  // metres shown
const DM_KIND_COLOR = { normal: "#9aa3ad", rare: "#e8c547", boss: "#e0803a", pinnacle: "#d9534f", uber: "#b04ad9" };
const DM_SKILL_COLORS = ["#5fb4ff", "#5fc98d", "#ffb347", "#c38bff", "#ff7aa8", "#7fe0e0", "#e0e070", "#ff8f5f"];
const DM_STATES = ["shock", "freeze", "chill", "ignite", "bleed", "armourBreak", "coldExposure", "fireExposure", "lightningExposure", "electrocute",
  "maim", "intimidate", "blind", "critWeakness", "aggravate", "pinned", "immobilised", "crushed", "ash", "frost", "heavyStun", "unnerved"];
const DM = { cat: null, build: null, sc: null, res: null, timer: 0, token: 0 };

const dmKey = () => "poe2lab.dummy:" + (state.build ? state.build.name : "");
function dmSave() { try { localStorage.setItem(dmKey(), JSON.stringify(DM.sc)); } catch (_) { /* storage blocked */ } }

// the dummies of a preset: one target, or a pack spread in a circle (always the same: the layout is the player's)
function dmPreset(kind, n, boss) {
  if (n === 1) return [{ id: "d1", x: 9, y: 0, kind }];
  const out = [];
  for (let i = 0; i < n; i++) {
    const a = i * 2.39996, r = 0.6 * Math.sqrt(i + 0.5) * 1.15;  // a sunflower: even spacing
    out.push({ id: "d" + (i + 1), x: +(9 + r * Math.cos(a)).toFixed(2), y: +(r * Math.sin(a)).toFixed(2), kind });
  }
  if (boss) out[0].kind = boss;
  return out;
}

// a new scenario for the build (the server's, poe2lab.analysis.dummy.default_scenario): the dummies at the pack, the
// strongest spammable skill spammed, the ones with a cooldown on it, the triggered ones once a second, a fresh copy
const dmDefault = () => JSON.parse(JSON.stringify(DM.def));
function dmMirrorRing() {
  // one on the way to the dummies (you aim through it in the game), the others around you
  return [0, 1, 2, 3].map((i) => ({ x: +(3 * Math.cos(i * Math.PI / 2)).toFixed(2), y: +(3 * Math.sin(i * Math.PI / 2)).toFixed(2) }));
}

TABS.dummy = async (view) => {
  view.replaceChildren(loading(t("dmLoading")));
  const r = await cached("dummy-skills", () => api(`/api/dummy/skills?${buildQuery()}`));
  DM.cat = r.skills;
  DM.audit = r.audit || {};
  DM.def = r.defaultScenario;
  DM.mirrorSpread = r.mirrorSpread;
  DM.mix = r.mix || [];
  if (DM.build !== state.build.name || !DM.sc) {
    DM.res = DM.compare = DM.camera = null;
    DM.trial = null;
    DM.build = state.build.name;
    DM.dpsId = "";
    try { DM.dpsId = localStorage.getItem(dmKey()+":dps") || ""; } catch (_) {}
    DM.expanded = new Set();
    // the layout kept for the build (it is every number's damage), else this browser's older one, else the default
    let local = null;
    try { local = JSON.parse(localStorage.getItem(dmKey()) || "null"); } catch (_) { local = null; }
    DM.sc = r.scenario || (local && local.dummies ? local : null) || dmDefault();
    // skills added to the build since: default placements
    const fresh = dmDefault();
    for (const [k, v] of Object.entries(fresh.skills)) if (!DM.sc.skills[k]) DM.sc.skills[k] = { ...v, share: 0 };
    for (const [k, v] of Object.entries(fresh.curses)) if (!DM.sc.curses[k]) DM.sc.curses[k] = v;
  }
  const root = h("div", { class: "stack dm" });
  const draw = () => {
    const scroll = root.querySelector(".dm-panel")?.scrollTop || 0;
    const panel = dmPanel(draw);
    root.replaceChildren(dmHead(draw), h("div", { class: "dm-main" }, dmField(draw), panel), dmResult());
    panel.scrollTop = scroll;
  };
  DM.redraw = draw;
  draw();
  dmCalc();
  return root;
};

// recount after a change (the last one wins)
function dmChanged(redraw = true) {
  ++DM.token;
  DM.res = DM.trial = null;
  dmSave();
  if (redraw && DM.redraw) DM.redraw();
  else {
    document.querySelector(".dm-arena")?.classList.add("pending");
    document.querySelector(".dm-result")?.replaceWith(dmResult());
  }
  clearTimeout(DM.timer);
  DM.timer = setTimeout(dmCalc, 250);
}
async function dmCalc() {
  const token = ++DM.token;
  try {
    const res = await api(`/api/dummy/calc?${buildQuery()}`, { method: "POST", body: { scenario: DM.sc } });
    if (token !== DM.token) return;
    DM.res = res;
    DM.mix = res.mix || [];
    if (res.mixChanged) {
      // the skills' shares moved: every tab's damage is the new layout's - the header shows it, the tabs count anew
      state.build.damageMix = DM.mix.map((m) => ({ name: m.name, share: m.share, dps: m.dps }));
      const keep = state.cache["dummy-skills"];
      resetCache();
      if (keep) state.cache["dummy-skills"] = keep;
      renderHeader();
      toast(t("mixChanged"), true);
    }
  } catch (e) { if (token !== DM.token) return; DM.res = { error: e.message }; }
  dmSelectDps();
}

// Preview an unused attack without changing the saved scenario or the build-wide damage mix.
async function dmSelectDps() {
  const skill = dmDpsSkill(), base = DM.res;
  const place = skill && DM.sc.skills[skill.id];
  const used = base?.skills?.some(row => row.id === skill?.id && (row.uses || row.dps));
  DM.trial = null;
  if (!base?.skills || !place || (place.on !== false && (place.mode !== "spam" || used))) {
    dmRefreshDps();
    return;
  }
  const trial = DM.trial = {id:skill.id, pending:true};
  const scenario = structuredClone(DM.sc);
  const selected = scenario.skills[skill.id];
  selected.on = true;
  if (selected.mode === "spam") {
    for (const [id,p] of Object.entries(scenario.skills)) {
      if (p.mode === "spam") p.share = id === skill.id ? 100 : 0;
    }
  }
  dmRefreshDps();
  try {
    trial.result = await api("/api/dummy/calc?preview=true&replay=true&"+buildQuery(),
      {method:"POST",body:{scenario}});
  } catch (e) { trial.result = {error:e.message}; }
  trial.pending = false;
  if (DM.trial === trial && DM.res === base) dmRefreshDps();
}

function dmRefreshDps() {
  const box = document.querySelector(".dm-result");
  if (box) box.replaceWith(dmResult());
  // the field anew: where the count stood the character, whether it is surrounded
  const field = document.querySelector(".dm-field-card");
  if (field && DM.redraw) field.replaceWith(dmField(DM.redraw));
  dmDrawCrystals();
  const result = dmDpsView();
  document.querySelectorAll(".dm-dummy").forEach((el) => {
    const d = result?.dummies ? result.dummies.find((x) => x.id === el.dataset.id) : null;
    el.querySelector("title").textContent = d ? t("dmDummyTip", fmt(d.dps), d.states.map((x) => t("dmSt_" + x)).join(", ") || "—") : "";
  });
}

// the crystals one use of each ice-crystal skill puts (the server lays them out from the gems)
function dmDrawCrystals() {
  const g = document.querySelector(".dm-crystals"), m = DM.fieldMap;
  if (!g || !m) return;
  const spots = (DM.res && DM.res.crystalSpots) || {};
  g.replaceChildren(...Object.values(spots).flat().map(([x, y]) => m.el("circle", { cx: m.X(x), cy: m.Y(y), r: 3, class: "dm-crystal" })));
}

// how wide a dummy is: the player's, else its kind's (a pinnacle boss is a big target)
const DM_KIND_RADIUS = { normal: 0.6, rare: 0.8, boss: 2.0, pinnacle: 2.5, uber: 2.5 };
const dmRadius = (d) => d.r || DM_KIND_RADIUS[d.kind] || 0.6;

// presets, the dummies' kind, the enemy's level
function dmAudit() {
  const a = DM.audit, tr = dmText;
  const rows = DM.cat.filter(s => s.kind === "damage" && dmIncluded(s));
  const ignored = rows.filter(s => {
    const p = DM.sc.skills[s.id];
    return p?.on && p.mode === "spam" && !p.share;
  });
  const stat = (name, value) => h("span", {class:"chip"}, name, " ", value);
  return h("details", {}, h("summary", {}, tr("Сверка с персонажем · PoB", "Character check · PoB")),
    h("div", {class:"row small"}, stat(tr("Жизнь","Life"),fmt(a.Life)), stat(tr("Щит","ES"),fmt(a.EnergyShield)),
      stat(tr("Мана","Mana"), fmt(a.ManaUnreserved) + " (+" + fmt(a.ManaRegenRecovery,1) + "/s)"),
      stat(tr("Дух","Spirit"),fmt(a.SpiritUnreserved) + "/" + fmt(a.Spirit)),
      ["Fire","Cold","Lightning","Chaos"].map(k=>stat(t("dmgFull_"+k),fmt(a[k+"Resist"])+"%"))),
    ignored.length ? h("p", {class:"warn small"}, tr("На применение выделено 0% времени · ","Zero time allocated · "),ignored.map(s=>trName(s.name)).join(", ")) : null,
    h("div",{class:"stack small"},rows.filter(s=>s.clip||s.mana||s.cooldown).map(s=>h("div",{},trName(s.name)," · ",
      [s.mana ? fmt(s.mana)+tr(" маны"," mana") : "",s.clip ? tr("Магазин ","Magazine ")+fmt(s.clip,1)+" · "+tr("перезарядка ","reload ")+fmt(s.reload,2)+" s" : "",
       s.cooldown ? tr("Откат ","Cooldown ")+fmt(s.cooldown,2)+" s" : ""].filter(Boolean).join(" · ")))),
    h("p",{class:"muted small"},tr("Расчёт по данным PoB. В ротации учитывается регенерация маны, без флаконов и похищения. Время срабатываний и попаданий оценивается.", "PoB estimates. Mana regeneration excludes flasks and leech. Trigger and hit timing is approximate.")));
}

function dmHead(draw) {
  const sc = DM.sc;
  const preset = (label, fn) => h("button", { class: "chip mt-filter", onclick: () => { sc.dummies = fn(); dmChanged(); } }, label);
  const kind = h("select", { onchange: (e) => { sc.dummies.forEach((d) => { d.kind = e.target.value; delete d.r; }); dmChanged(); } },
    ["normal", "rare", "boss", "pinnacle", "uber"].map((k) => h("option", { value: k, selected: sc.dummies.every((d) => d.kind === k) }, t("dmKind_" + k))));
  const level = h("input", { type: "number", min: 1, max: 100, value: sc.level, style: "width:64px",
    onchange: (e) => { sc.level = Math.max(1, Math.min(100, +e.target.value || 83)); dmChanged(false); } });
  const always = h("div", { class: "row at-chips" }, h("span", { class: "muted small" }, t("dmAlways")),
    DM_STATES.map((k) => h("button", { class: "chip mt-filter" + (sc.always.includes(k) ? " on" : ""),
      onclick: () => { sc.always = sc.always.includes(k) ? sc.always.filter((x) => x !== k) : [...sc.always, k]; dmChanged(); } }, t("dmSt_" + k))));
  return h("div", { class: "card stack" }, h("div", { class: "row" }, h("h3", {}, I("target"), " ", t("dmTitle")),
    preset(dmText("Босс", "Boss"), () => dmPreset("pinnacle", 1)),
    preset(dmText("Редкий противник", "Rare enemy"), () => dmPreset("rare", 1)),
    preset(dmText("Зачистка", "Clear"), () => dmPreset("normal", 20)),
    h("label", {class:"row small"}, h("input", {type:"checkbox", checked:sc.rotation,
      onchange:e=>{sc.rotation=e.target.checked; dmChanged();}}), dmText("Ротация с расходом маны", "Rotation with mana costs")),
    preset(t("dmPackRare"), () => dmPreset("normal", 20, "rare")),
    h("label", { class: "row small" }, t("dmKind"), kind),
    h("label", { class: "row small", title: t("dmRadiusHint") }, t("dmRadius"), h("input", { type: "number", min: 0.2, max: 10, step: 0.1,
      value: sc.dummies.length ? dmRadius(sc.dummies[0]) : 0.6, style: "width:60px",
      onchange: (e) => { const r = Math.max(0.2, Math.min(10, +e.target.value || 0.6)); sc.dummies.forEach((d) => { d.r = r; }); dmChanged(); } })),
    h("label", { class: "row small" }, t("dmLevel"), level)),
    h("div", { class: "sub" }, t("dmSub")), always, dmAudit());
}

// the field: metres to the SVG, everything draggable
function dmDpsOptions() {
  return DM.cat.filter(s => s.kind === "damage" && dmIncluded(s));
}

function dmDpsSkill() {
  return dmDpsOptions().find(s => s.id === DM.dpsId);
}

// Project the completed rotation onto one damage source without changing the scenario.
function dmDpsView() {
  const focus = dmDpsSkill();
  const r = DM.trial && DM.trial.id === focus?.id ? DM.trial.result : DM.res;
  if (!r?.skills || !focus) return r;
  const skills = r.skills.filter(s => s.id === focus.id || s.id === focus.id + ":x");
  const dummies = r.dummies.map(d => ({...d,
    dps: skills.reduce((sum,s) => sum + (s.dummies[d.id] || 0), 0)}));
  return {...r, skills, dummies, mirrorShare:null,
    total:skills.reduce((sum,s) => sum + s.dps, 0), best:Math.max(0,...dummies.map(d => d.dps))};
}

function dmDpsPicker(r) {
  const focus = dmDpsSkill(), tr = dmText;
  const select = h("select", {onchange:e => {
    DM.dpsId = e.target.value;
    try { localStorage.setItem(dmKey()+":dps", DM.dpsId); } catch (_) {}
    dmSelectDps();
    document.querySelector(".dm-picker select")?.focus({preventScroll:true});
  }}, h("option",{value:""},tr("Все умения","All skills")),
    dmDpsOptions().map(s => h("option",{value:s.id},
      dmEffectName(s) + " #" + s.group + (DM.sc.skills[s.id]?.on ? "" : tr(" · выключено"," · disabled")))));
  select.value = focus?.id || "";
  const p = focus && DM.sc.skills[focus.id];
  const trial = DM.trial && DM.trial.id === focus?.id;
  let hint = trial ? (p.mode === "spam"
    ? tr("Пробный расчёт · 100% времени основной атаки. Ротация билда не изменена.","Preview · 100% of primary attack time. Saved rotation unchanged.")
    : tr("Пробный расчёт с включённым умением. Ротация не изменена.","Preview with skill enabled. Saved rotation unchanged."))
    : tr("Вклад умения по всем целям в текущей ротации.","Skill contribution across all targets in this rotation.");
  if (focus && r?.skills && !r.total) {
    hint += " " + (!r.dummies.length ? tr("Добавьте цель.","Add a target.")
      : r.skills.some(s=>s.uses) ? tr("Нет урона за 10–20 с. Проверьте дальность и попадания.","No damage at 10–20s. Check range and hits.")
      : tr("Нет применений за 10–20 с. Проверьте ману, заряды и условия срабатывания.","No uses at 10–20s. Check mana, charges and trigger requirements."));
  }
  return h("div",{class:"dm-picker"},
    h("label",{class:"dm-tools"},h("b",{},tr("Показывать DPS","Show DPS for")),select,
      h("strong",{"aria-live":"polite"},r?.skills ? fmt(r.total)+" DPS" : r?.error ? "—" : t("dmCounting"))),
    focus ? h("div",{class:"small muted"},r?.error || hint) : null);
}

function dmField(draw) {
  const sc = DM.sc, W = 620, H = Math.round(W * (DM_FIELD.y1 - DM_FIELD.y0) / (DM_FIELD.x1 - DM_FIELD.x0));
  const k = W / (DM_FIELD.x1 - DM_FIELD.x0);
  const X = (m) => (m - DM_FIELD.x0) * k, Y = (m) => (m - DM_FIELD.y0) * k;
  const NS = "http://www.w3.org/2000/svg";
  const el = (tag, attrs, ...kids) => { const e = document.createElementNS(NS, tag); for (const [a, v] of Object.entries(attrs)) e.setAttribute(a, v); kids.forEach((c) => c && e.append(c)); return e; };
  const svg = el("svg", { viewBox: `0 0 ${W} ${H}`, class: "dm-field" });
  const at = sc.char || DM.trial?.result?.char || DM.res?.char || { x: 0, y: 0 };
  DM.fieldMap = { X, Y, el };
  for (let m = Math.ceil(DM_FIELD.x0); m <= DM_FIELD.x1; m++) svg.append(el("line", { x1: X(m), y1: 0, x2: X(m), y2: H, class: m % 5 ? "dm-grid" : "dm-grid5" }));
  for (let m = Math.ceil(DM_FIELD.y0); m <= DM_FIELD.y1; m++) svg.append(el("line", { x1: 0, y1: Y(m), x2: W, y2: Y(m), class: m % 5 ? "dm-grid" : "dm-grid5" }));
  // drag: the point follows the pointer (in metres); the field is drawn anew and the damage counted on release
  const drag = (node, get, set) => {
    node.style.cursor = "grab";
    node.addEventListener("pointerdown", (e) => {
      e.preventDefault();
      node.setPointerCapture(e.pointerId);
      e.stopPropagation();
      let moved = false;
      const move = (ev) => {
        const pt = new DOMPoint(ev.clientX, ev.clientY).matrixTransform(svg.getScreenCTM().inverse());
        const mx = DM_FIELD.x0 + pt.x / k, my = DM_FIELD.y0 + pt.y / k;
        moved = true;
        svg.classList.add("dragging");
        set(+mx.toFixed(2), +my.toFixed(2));
        if (node.tagName === "rect") {
          node.setAttribute("x", X(mx) - 6); node.setAttribute("y", Y(my) - 6);
          node.setAttribute("transform", `rotate(45 ${X(mx)} ${Y(my)})`);
        } else { node.setAttribute("cx", X(mx)); node.setAttribute("cy", Y(my)); }
      };
      const up = () => {
        node.removeEventListener("pointermove", move);
        node.removeEventListener("pointerup", up);
        node.removeEventListener("pointercancel", up);
        if (moved) dmChanged();
      };
      node.addEventListener("pointercancel", up);
      node.addEventListener("pointermove", move);
      node.addEventListener("pointerup", up);
    });
  };
  const dmg = DM.cat.filter((s) => s.kind === "damage" || s.kind === "warcry");
  // curses: their zone (around the character when Blasphemy carries them)
  DM.cat.filter((s) => s.kind === "curse").forEach((s) => {
    const p = sc.curses[s.id];
    if (!p || !p.on || !dmIncluded(s)) return;
    const cx = s.inAura ? at.x : p.x, cy = s.inAura ? at.y : p.y;
    svg.append(el("circle", { cx: X(cx), cy: Y(cy), r: (s.radius || 2) * k, class: "dm-curse" }, el("title", {}, `${trName(s.name)} · ${fmt(s.radius, 1)} м`)));
    if (!s.inAura) {
      const c = el("circle", { cx: X(cx), cy: Y(cy), r: 6, class: "dm-curse-pin" }, el("title", {}, trName(s.name)));
      drag(c, () => p, (x, y) => { p.x = x; p.y = y; });
      svg.append(c);
    }
  });
  // each skill: its area at its target, or its projectiles' way from the character
  dmg.forEach((s, i) => {
    const p = sc.skills[s.id];
    if (!p || !p.on || !dmIncluded(s)) return;
    const color = DM_SKILL_COLORS[i % DM_SKILL_COLORS.length];
    if (s.projectile) {
      const a = Math.atan2(p.y - at.y, p.x - at.x), len = Math.min(p.range || 15, s.duration > 0 ? s.duration * (p.speed || 4) * (s.speedMod || 1) : Infinity);
      svg.append(el("line", { x1: X(at.x), y1: Y(at.y), x2: X(at.x + len * Math.cos(a)), y2: Y(at.y + len * Math.sin(a)), stroke: color, class: "dm-ray" }));
    } else {
      svg.append(el("circle", { cx: X(p.x), cy: Y(p.y), r: (s.radius || s.radius2 || 1) * k, stroke: color, fill: color, class: "dm-area" },
        el("title", {}, `${trName(s.name)} · ${fmt(s.radius || s.radius2 || 1, 1)} м`)));
    }
    const pin = el("circle", { cx: X(p.x), cy: Y(p.y), r: 7, fill: color, class: "dm-pin" }, el("title", {}, trName(s.name)));
    drag(pin, () => p, (x, y) => { p.x = x; p.y = y; });
    svg.append(pin);
  });
  // the ice crystals of one use of each crystal skill (where the last count put them)
  svg.append(el("g", { class: "dm-crystals" }));
  // mirrors
  // at random: where they may appear, a circle around you (no spots to drag)
  if (sc.mirrorPlace !== "fixed" && DM.cat.some((s) => s.kind === "mirror" && dmIncluded(s))) {
    svg.append(el("circle", { cx: X(at.x), cy: Y(at.y), r: (DM.mirrorSpread || 4) * k, class: "dm-mirror-zone" }, el("title", {}, t("dmMirrorZone"))));
  }
  (sc.mirrorPlace === "fixed" && DM.cat.some(s => s.kind === "mirror" && dmIncluded(s)) ? sc.mirrors : []).forEach((m, i) => {
    const d = el("rect", { x: X(m.x) - 6, y: Y(m.y) - 6, width: 12, height: 12, transform: `rotate(45 ${X(m.x)} ${Y(m.y)})`, class: "dm-mirror" },
      el("title", {}, t("dmMirror")));
    d.addEventListener("dblclick", () => { sc.mirrors.splice(i, 1); dmChanged(); });
    drag(d, () => m, (x, y) => { m.x = x; m.y = y; });
    svg.append(d);
  });
  // the dummies
  sc.dummies.forEach((d) => {
    const c = el("circle", { cx: X(d.x), cy: Y(d.y), r: dmRadius(d) * k, fill: DM_KIND_COLOR[d.kind] || "#999", class: "dm-dummy", "data-id": d.id }, el("title", {}, ""));
    drag(c, () => d, (x, y) => { d.x = x; d.y = y; });
    svg.append(c);
  });
  // the character: where the player put it, else where the count stood it (beside the melee target); dragged - by hand
  const me = el("circle", { cx: X(at.x), cy: Y(at.y), r: 8, class: "dm-player" + (sc.char ? "" : " auto") }, el("title", {}, t(sc.char ? "dmYou" : "dmYouAuto")));
  drag(me, () => (sc.char = sc.char || { x: at.x, y: at.y }), (x, y) => { sc.char = { x, y }; });
  svg.append(me);
  const r = DM.res;
  return h("div", { class: "card dm-field-card" }, dmLabTools(), dmArena(svg, W, H, k, at, dmg),
    h("div", { class: "row small" }, h("span", { class: "muted" }, t(sc.char ? "dmCharHand" : "dmCharAuto")),
      sc.char ? h("button", { class: "ghost small", onclick: () => { delete sc.char; dmChanged(); } }, t("dmCharToAuto")) : null,
      r && r.surrounded !== undefined ? h("span", { class: "chip small" + (r.surrounded ? " ok" : "") }, t(r.surrounded ? "dmSurrounded" : "dmNotSurrounded", r.around)) : null),
    h("div", { class: "hint" }, t("dmFieldHint")));
}

// a projectile skill flown tick by tick: its speed and range (PoB knows only the speed's modifier), the crit chance
// a pierce adds (from gear), and the gem's "more damage after piercing"
function dmFlight(s, p) {
  const num = (key, step, title) => h("input", { type: "number", min: 0, step, value: p[key] ?? "", title, style: "width:60px",
    onchange: (e) => { p[key] = +e.target.value; dmChanged(false); } });
  return h("div", { class: "dm-flight stack" },
    h("label", { class: "row small" }, h("input", { type: "checkbox", checked: p.sim !== false, onchange: (e) => { p.sim = e.target.checked; dmChanged(); } }), t("dmSim")),
    p.sim !== false && DM.cat.some((x) => x.crystal) ? h("label", { class: "row small", title: t("dmCrystalPierceHint") },
      h("input", { type: "checkbox", checked: p.crystalPierce !== false, onchange: (e) => { p.crystalPierce = e.target.checked; dmChanged(false); } }), t("dmCrystalPierce")) : null,
    p.sim !== false && DM.cat.some((x) => x.kind === "mirror") ? h("label", { class: "row small", title: t("dmMirrorPierceHint") },
      h("input", { type: "checkbox", checked: p.mirrorPierce !== false, onchange: (e) => { p.mirrorPierce = e.target.checked; dmChanged(false); } }), t("dmMirrorPierce")) : null,
    p.sim !== false ? h("div", { class: "row small" },
      t("dmBaseSpeed"), num("speed", 0.5, t("dmBaseSpeedHint")), h("span", { class: "muted" }, `×${fmt(s.speedMod, 2)}`),
      t("dmRange"), num("range", 1, t("dmRangeHint")), s.duration > 0 ? h("span", { class: "muted", title: t("dmLifeHint") }, t("dmLife", fmt(s.duration, 2))) : null, t("dmWidth"), num("width", 0.1, t("dmWidthHint")), t("dmCritPierce"), num("critPerPierce", 5, t("dmCritPierceHint"))) : null,
    p.sim !== false && (s.flight || []).length ? h("div", { class: "stack dm-beyond" }, h("div", { class: "muted small" }, t("dmFlightCounted")),
      s.flight.map((f) => h("div", { class: "small" }, h("b", {}, t("dmWhen_" + f.when)), " ", f.local || f.text,
        h("span", { class: "muted" }, ` — ${f.item ? trItem(f.from) : trName(f.from)}${f.scale !== 1 ? ` ×${fmt(f.scale, 2)} → ${f.line}` : ""}`)))) : null);
}

// what PoB leaves out of the skill (its gems' stats, its weapon set's gear lines) and the dummy cannot count either
function dmNotCounted(s) {
  const rows = s.notCounted || [];
  if (!rows.length) return null;
  return h("details", { class: "dm-beyond" }, h("summary", { class: "muted small" }, t("dmNotCounted", rows.length)),
    rows.map((n) => h("div", { class: "small" }, n.local || n.text, h("span", { class: "muted" }, ` — ${n.item ? trItem(n.from) : trName(n.from)}`))));
}

// the panel: each skill's use and what it puts on the dummies in its area, the curses, the mirrors
function dmEffectName(s) {
  if (s.name !== "Living Lightning") return trName(s.name);
  const type = s.effectId?.includes("Attack") ? "attack" : s.effectId?.includes("Spell") ? "spell" : null;
  return trName(s.name) + " · " + t("dmSummon") + " · " + (type ? t("scKind_" + type) : "#" + s.index);
}

// Keep each effect's calculation and settings under a single support heading.
function dmEffectGroups(rows, render, results = false) {
  const groups = new Map(), out = [];
  rows.forEach((s, i) => {
    if (!["Living Lightning", "Living Bolt (Attack)", "Living Bolt (Spell)"].includes(s.name)) {
      out.push(render(s, i));
      return;
    }
    const group = s.id.split(":")[0];
    if (!groups.has(group)) {
      const bucket = [];
      groups.set(group, bucket);
      out.push(bucket);
    }
    groups.get(group).push({ s, i });
  });
  return out.map(item => {
    if (!Array.isArray(item)) return item;
    const children = item.map(({ s, i }) => render(s, i)).filter(Boolean);
    if (!children.length) return null;
    const key = (results ? "result:" : "support:") + item[0].s.id.split(":")[0];
    const total = item.reduce((n, { s }) => n + (s.dps || 0), 0);
    return h("details", { class: "dm-skill", open: DM.expanded.has(key), ontoggle: ({ target }) => {
      if (target.isConnected) target.open ? DM.expanded.add(key) : DM.expanded.delete(key);
    } }, h("summary", {}, icon("Living Lightning"), h("b", {}, trName("Living Lightning")),
      results ? fmt(total) + " DPS" : t("skTipSupport")), h("div", { class: "stack" }, children));
  });
}
function dmIncluded(s) { return !DM.sc.excluded?.includes(s.id); }

function dmPanel(draw) {
  const sc = DM.sc;
  // the damaging skills, and the warcries with none of their own: how often they go off counts (for each warcry
  // recently, the corpses each one explodes)
  const dmg = DM.cat.filter((s) => s.kind === "damage" || s.kind === "warcry");
  const excluded = new Set(sc.excluded || []);
  const change = (s, remove) => {
    if (remove) excluded.add(s.id);
    else excluded.delete(s.id);
    sc.excluded = [...excluded];
    dmChanged();
  };
  const removed = DM.cat.filter(s => excluded.has(s.id));
  const roles = savedSkillRoles();
  const roleOf = s => roles[s.group + ":" + skillLabel(s.owner || s.name)] || "srPool";
  const skill = (s, enabled, ...controls) => {
    if (excluded.has(s.id)) return null;
    const expanded = DM.expanded ??= new Set();
    const elements = s.damageTypes || [];
    return h("details", { class: "dm-skill" + (enabled ? "" : " off"), open: expanded.has(s.id),
      ontoggle: ({ target }) => {
        if (!target.isConnected) return;
        if (target.open) expanded.add(s.id);
        else expanded.delete(s.id);
      } },
      h("summary", {}, icon(s.name) || h("span", { class: "ico" }, "◆"),
        h("span", {}, h("b", {}, dmEffectName(s)), h("span", { class: "dm-elements small muted" },
          elements.length ? elements.map((el) => h("span", { class: el }, t("dmgFull_" + el)))
            : t(s.kind === "damage" ? "dmUnknownDamage" : "dmNoHit")))),
      h("div", { class: "stack" }, ...controls,
        h("button", { class: "ghost small neg", onclick: () => change(s, true) }, t("dmExclude"))));
  };
  const card = (s, i) => {
    const p = sc.skills[s.id];
    const color = DM_SKILL_COLORS[i % DM_SKILL_COLORS.length];
    const mode = h("select", { onchange: (e) => { p.mode = e.target.value; dmChanged(); } },
      ["spam", "cooldown", "interval", "rate", "sustain", ...(s.corpses ? ["warcry"] : []), ...(s.event ? ["event"] : []), ...(s.consumes ? ["charges"] : []),
        ...(Object.keys(s.gains || {}).length ? ["generator"] : [])].map((m) => h("option", { value: m, selected: p.mode === m }, t("dmMode_" + m))));
    // a skill spending charges: which skill refills them and how many a use of it gains (the build's lines; the player's)
    const gens = s.consumes ? dmg.filter((x) => x.id !== s.id && !x.triggered && (x.gains || {})[s.consumes]) : [];
    const charges = p.mode === "charges" ? h("div", { class: "row small", title: t("dmChargesHint") },
      t("dmChargesFrom"), h("select", { onchange: (e) => { p.generator = e.target.value; dmChanged(); } },
        h("option", { value: "", selected: !p.generator }, "—"),
        gens.map((x) => h("option", { value: x.id, selected: p.generator === x.id }, trName(x.name)))),
      t("dmChargesGain"), h("input", { type: "number", min: 0.1, step: 0.1, style: "width:60px",
        value: p.gain ?? ((gens.find((x) => x.id === p.generator) || {}).gains || {})[s.consumes] ?? "",
        onchange: (e) => { p.gain = e.target.value === "" ? undefined : +e.target.value; dmChanged(false); } }),
      h("span", { class: "muted" }, t("dmChargesOf", s.charges, fmt(s.burst)))) : null;
    const field = p.mode === "spam" ? h("input", { type: "number", min: 0, max: 100, value: p.share, title: t("dmShareHint"), onchange: (e) => { p.share = +e.target.value; dmChanged(false); } })
      : p.mode === "interval" ? h("input", { type: "number", min: 0.1, step: 0.1, value: p.interval, onchange: (e) => { p.interval = +e.target.value; dmChanged(false); } })
        : p.mode === "rate" ? h("input", { type: "number", min: 0, step: 0.1, value: p.rate, onchange: (e) => { p.rate = +e.target.value; dmChanged(false); } }) : null;
    const unit = { spam: "%", interval: t("dmSec"), rate: t("dmPerSec") }[p.mode] || "";
    const states = h("div", { class: "row at-chips" }, DM_STATES.filter((k, n) => n < 6 || (p.states || []).includes(k)).map((k) => h("button", { class: "chip mt-filter small" + ((p.states || []).includes(k) ? " on" : ""),
      onclick: () => { p.states = (p.states || []).includes(k) ? p.states.filter((x) => x !== k) : [...(p.states || []), k]; dmChanged(); } }, t("dmSt_" + k))));
    const facts = [s.projectile ? t("dmProj", s.projectiles, s.pierce >= 100 ? t("dmPierceAll") : s.pierce ? t("dmPierceN", s.pierce) : "") : t("dmArea", fmt(s.radius || s.radius2 || 1, 1)),
      s.returns ? t("dmReturns") : null, s.cooldown ? t("dmCd", fmt(s.cooldown, 2)) : t("dmSpeed", fmt(s.speed, 2)),
      s.kind === "warcry" ? t("dmWarcryOnly") : t("dmPerUse", fmt(s.perUse))].filter(Boolean).join(" · ");
    return skill(s, p.on,
      h("div", { class: "row" }, h("input", { type: "checkbox", checked: p.on, onchange: (e) => { p.on = e.target.checked; dmChanged(); } }),
        h("span", { class: "dm-dot", style: `background:${color}` }), trName(s.name), s.triggered ? h("span", { class: "chip tag small" }, t("dmTriggered")) : null,
        weaponSetPicker(s.group, s.boundSet, s.fixedSet)),
      h("div", { class: "muted small" }, facts),
      s.detonationSet ? h("label", {class:"small"}, h("input", {type:"checkbox", checked:p.detonate!==false,
        onchange:e=>{p.detonate=e.target.checked;dmChanged();}}), dmText("Оценка детонации в ротации. Луч или детонатор в той же зоне взрывает болты, выпущенные до него.", "Rotation estimate. A beam or detonator in the same area triggers previously fired bolts.")) : null,
      s.crystal ? h("div", { class: "muted small", title: t("dmCrystalHint") }, t("dmCrystals", s.crystal.perUse, fmt(s.crystal.life),
        fmt(s.crystal.explosionRadius, 1), fmt(s.crystal.duration, 1))) : null,
      p.on ? h("div", { class: "row small" }, mode, field, unit,
        h("label", { class: "row small", title: t("dmSplitHint") }, h("input", { type: "checkbox", checked: !!p.split, onchange: (e) => { p.split = e.target.checked; dmChanged(false); } }), t("dmSplit"))) : null,
      p.on ? charges : null,
      (s.gearRules || []).length || s.aftershock || s.splash || s.event ? h("div", { class: "small dm-gear" }, h("span", { class: "muted" }, t("dmGearRules"), " "),
        [...new Map((s.gearRules || []).map((r) => [r.line, r])).values()].map((r) => h("span", { class: "chip small", title: `${r.from || ""}\n${r.line}` },
          t("dmGear_" + r.kind), r.states ? `: ${r.states.map((k) => t("dmSt_" + k)).join(", ")}` : "", r.skill ? `: ${trName(r.skill)}` : "")),
        s.aftershock ? h("span", { class: "chip small" }, t("dmAftershock", s.aftershock)) : null,
        s.splash ? h("span", { class: "chip small" }, t("dmSplash", 1.5)) : null,
        s.event ? h("span", { class: "chip small" }, t("dmEvent_" + s.event.event)) : null) : null,
      // its weapon's attacks spend a charge to crit (Nebuloch): the share counted from the build's charges, or the player's
      p.on && s.critCharge ? h("label", { class: "row small", title: t("dmCritChargeHint", t("dmCharge_" + s.critCharge)) }, t("dmCritCharge"),
        h("input", { type: "number", min: 0, max: 100, step: 5, style: "width:60px", placeholder: t("dmAuto"), value: p.critShare ?? "",
          onchange: (e) => { p.critShare = e.target.value === "" ? undefined : +e.target.value; dmChanged(false); } }), "%") : null,
      p.on ? states : null,
      p.on && s.projectile && !s.sustained ? dmFlight(s, p) : null,
      dmNotCounted(s));
  };
  const curse = (s) => {
    const p = sc.curses[s.id];
    return skill(s, p.on, h("div", { class: "row" },
      h("input", { type: "checkbox", checked: p.on, onchange: (e) => { p.on = e.target.checked; dmChanged(); } }), trName(s.name),
      h("span", { class: "muted small" }, s.inAura ? t("dmAura", fmt(s.radius, 1)) : t("dmZone", fmt(s.radius, 1)))));
  };
  const mirror = DM.cat.find((s) => s.kind === "mirror");
  const mirrors = mirror ? skill(mirror, true, h("div", { class: "row" },
    h("span", { class: "muted small" }, t("dmMirrorRate", fmt(mirror.cooldown, 2), sc.mirrors.length))),
  h("label", { class: "row small", title: t("dmMirrorCopiesHint", mirror.copies) }, t("dmMirrorCopies"),
    h("input", { type: "number", min: 1, max: 20, value: sc.mirrorCopies || mirror.copies, style: "width:56px",
      onchange: (e) => { sc.mirrorCopies = Math.max(1, Math.min(20, +e.target.value || mirror.copies)); dmChanged(false); } }),
    h("span", { class: "muted" }, t("dmMirrorCopiesGem", mirror.copies))),
  // where they appear: at random around you (the game's way, the default) or at the spots put by hand
  h("div", { class: "seg small" }, [["random", t("dmMirrorRandom")], ["fixed", t("dmMirrorFixed")]].map(([k, label]) =>
    h("button", { class: (sc.mirrorPlace || "random") === k ? "active" : "", onclick: () => { sc.mirrorPlace = k; dmChanged(); } }, label))),
  sc.mirrorPlace === "fixed" ? h("div", { class: "row" }, h("button", { class: "ghost small", onclick: () => { sc.mirrors.push({ x: 4 + sc.mirrors.length, y: 0.2 * (sc.mirrors.length % 2 ? -1 : 1) }); dmChanged(); } }, "+ ", t("dmAddMirror")),
    h("button", { class: "ghost small", onclick: () => { sc.mirrors = dmMirrorRing(); dmChanged(); } }, t("dmMirrorRing")),
    sc.mirrors.length ? h("button", { class: "ghost small", onclick: () => { sc.mirrors = []; dmChanged(); } }, t("dmNoMirrors")) : null) : null,
  h("div", { class: "hint" }, t("dmMirrorHint"))) : null;
  const reset = h("button", { class: "ghost small", onclick: () => { DM.sc = dmDefault(DM.cat); dmChanged(); } }, t("dmReset"));
  const sections = SKILL_ROLES.map(role => {
    const rows = DM.cat.filter(s => roleOf(s) === role && dmIncluded(s));
    const cards = dmEffectGroups(rows.filter(s => dmg.includes(s)), s => card(s, dmg.indexOf(s)));
    cards.push(...rows.filter(s => s.kind === "curse").map(curse));
    if (mirror && rows.includes(mirror)) cards.push(mirrors);
    const passive = new Set();
    if (role !== "srPool") for (const s of rows) {
      if (s.kind !== "other" || s.name !== s.owner || passive.has(s.owner)) continue;
      passive.add(s.owner);
      cards.push(h("div", { class: "row small" }, gemName(s.name), h("span", { class: "muted" }, t("dmNoHit"))));
    }
    return cards.length ? [h("div", { class: "section-title" }, t(role)), ...cards] : [];
  });
  return h("div", { class: "card stack dm-panel" }, h("div", { class: "row" }, h("h3", {}, t("dmLinks")), reset), sections,
    removed.length ? h("details", {}, h("summary", {}, t("dmRestore"), " (", removed.length, ")"),
      h("div", { class: "row" }, removed.map(s => h("button", { class: "ghost small", onclick: () => change(s, false) }, "+ ", dmEffectName(s))))) : null,
    );
}

// the answer: in all, the best single dummy, each skill
function dmResult() {
  const r = dmDpsView();
  if (!r) return h("div", { class: "card dm-result" }, loading(t("dmCounting")));
  if (r.error) return h("div", { class: "card dm-result" }, h("p", { class: "bad" }, r.error));
  const top = Math.max(1, ...r.skills.map((s) => s.dps));
  return h("div", { class: "card stack dm-result" },
    dmDpsSkill() ? h("b",{},dmEffectName(dmDpsSkill())+" · DPS") : null,
    h("div", { class: "row dm-kpis" }, h("div", { class: "dm-kpi" }, h("b", {}, fmt(r.total)), h("span", {}, t("dmTotal", r.dummies.length))),
      h("div", { class: "dm-kpi" }, h("b", {}, fmt(r.best)), h("span", {}, t("dmBest"))),
      r.mirrorShare !== null && r.mirrorShare !== undefined ? h("div", { class: "dm-kpi" }, h("b", {}, `${fmt(r.mirrorShare * 100)}%`), h("span", {}, t("dmMirrorShare"))) : null),
    h("div", { class: "stack" }, dmEffectGroups(r.skills, (s) => h("div", { class: "dm-bar" }, h("span", { class: "dm-bar-n" }, s.name === "Living Lightning" ? dmEffectName(DM.cat.find(c => c.id === s.id) || s) : gemName(s.name), s.explosions ? ` — ${t("dmExplosions")}` : ""),
      h("span", { class: "dm-bar-v" }, h("i", { style: `width:${Math.max(1, s.dps / top * 100)}%` })),
      h("b", {}, fmt(s.dps)), h("span", { class: "muted small" }, t("dmUses", fmt(s.uses, 2), s.hit),
        s.sim ? h("div", { class: "small" }, t("dmSimStats", fmt(s.sim.shattered, 1), fmt(s.sim.copiesPerCast, 1), fmt(s.sim.hitsPerCast, 1), fmt(s.sim.avgPierced, 1), s.sim.maxPierced, Math.max(0, ...(s.sim.inAir || [0])))) : null,
        s.sim && s.sim.crystalsPierced ? h("div", { class: "small" }, t("dmCrystalsPierced", fmt(s.sim.crystalsPierced, 1))) : null,
        s.crystals ? h("div", { class: "small" }, t("dmCrystalStats", s.crystals.perUse, fmt(s.crystals.broken, 1), s.crystals.alive)) : null,
        (s.gearStates || []).length ? h("div", { class: "small" }, t("dmGearStates", s.gearStates.map((k) => t("dmSt_" + k)).join(", "))) : null,
        s.critShare !== undefined ? h("div", { class: "small" }, t("dmCritShare", Math.round(s.critShare * 100), t("dmCharge_" + s.critCharge))) : null,
        s.cycle ? h("div", { class: "small" }, t("dmCycle", s.cycle.refill, fmt(s.cycle.gain, 1), fmt(s.cycle.burst), fmt(s.cycle.time, 2))) : null)), true)),
    // what happened "recently", decided by the layout (on: ticked for PoB, off: not)
    r.recent ? h("div", { class: "small" }, h("b", {}, t("dmRecent")), " ",
      Object.entries(r.recent).map(([k, v]) => h("span", { class: "chip small" + (v ? " ok" : "") }, (v ? "✓ " : "✗ ") + t("dmRecent_" + k)))) : null,
    // counts the uniques' lines give PoB, worked out from the layout's rates
    Object.keys(r.stacks || {}).length ? h("div", { class: "small" }, h("b", {}, t("dmStacks")), " ",
      Object.entries(r.stacks).map(([k, v]) => `${t("dmStack_" + k)} ${v}`).join(", ")) : null,
    // what the constructor's canvas put on the layout (its arrows and conditions)
    (r.graph || []).length ? h("div", { class: "small" }, h("b", {}, "🔗 ", t("dmGraph")), h("ul", { class: "dm-graph" }, r.graph.map((g) =>
      h("li", {}, t("dmGraphRow", g.kind === "node" ? t("cgNodeTitle", "").replace(/:\s*$/, "") : t("cgKind_" + g.kind), g.from ? trName(g.from) : "", trName(g.to)),
        [...g.states, ...g.conds].length ? h("span", { class: "muted" }, " — ", [...g.states, ...g.conds].map(cgCondName).join(", ")) : null,
        g.note ? h("span", { class: "muted" }, ` («${g.note}»)`) : null)))) : null,
    (DM.mix || []).length ? h("div", { class: "action" }, t("mixNote", DM.mix.map((m) => `${trName(m.name)} ${Math.round(m.share * 100)}%`).join(", "))) : null,
    h("div", { class: "hint" }, t("dmHonest")));
}
