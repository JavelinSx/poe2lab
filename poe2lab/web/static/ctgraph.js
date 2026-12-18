// The constructor's skills canvas: each link group a card (its skills and supports) the author places, arrows
// between them - what one does for another (puts a state on the enemies, gains charges, sets it off, buffs it, a
// combo), a short note "what, where, why" and the conditions it brings. The dummy counts them
// (poe2lab.analysis.dummy.apply_graph); the block is kept with the build's author notes. The same canvas stands in
// the Skills tab, its cards with the skills' numbers and supports' worth (opts.extra), one graph for both.
const CG_BLOCK = "ct:skillgraph";
const CG_KINDS = ["applies", "charges", "triggers", "buff", "combo"];
const CG_ICON = { applies: "❄", charges: "⚡", triggers: "↻", buff: "▲", combo: "➜" };
const CG_W = 205, CG_H = 120, CG_GAP_X = 55, CG_GAP_Y = 45, CG_COLS = 3;
const CG = { linkFrom: null, conds: null, redraw: null, w: CG_W, height: null };

const cgGraph = () => JSON.parse(JSON.stringify(auBlock(CG_BLOCK).graph || { nodes: {}, edges: [] }));
const cgSave = (g) => ctSet(CG_BLOCK, { graph: g });

// the character conditions the build's damage reacts to (the report's Configuration audit), loaded once
async function cgConditions() {
  if (CG.conds) return CG.conds;
  try { CG.conds = ((await report()).conditions || []).map((c) => ({ var: c.var, label: c.label, dps: c.dps_pct })); } catch (_) { CG.conds = []; }
  return CG.conds;
}
const cgCondName = (v) => {
  if (DM_STATES.includes(v)) return t("dmSt_" + v);
  const c = (CG.conds || []).find((x) => x.var === v);
  return c ? conditionLabel(c.label) : v;
};

// where each group stands: the author's place, else a grid (the main group first)
// a card's height before it is drawn (the page's own estimate when its cards hold more)
const cgHeight = (grp) => (CG.height ? CG.height(grp) : 84 + 72 * Math.max(1, grp.actives.length));
function cgPlaces(groups, g) {
  const order = [...groups].sort((a, b) => (b.main ? 1 : 0) - (a.main ? 1 : 0));
  const out = {};
  let y = 16;
  for (let r = 0; r * CG_COLS < order.length; r++) {
    const row = order.slice(r * CG_COLS, (r + 1) * CG_COLS);
    row.forEach((grp, i) => {
      const n = g.nodes[grp.id];
      out[grp.id] = n ? { x: n.x, y: n.y } : { x: 16 + i * (CG.w + CG_GAP_X), y };
    });
    y += Math.max(...row.map(cgHeight)) + CG_GAP_Y;
  }
  return out;
}

// opts: redraw (the page's own: the constructor's by default), width of a card, extra(grp) - more in a card,
// height(grp) - a card's height estimate for the first layout
function ctSkillGraph(d, opts = {}) {
  if (!opts.extra) {
    const build = state.build.name;
    DATA.skills("build").then(data => {
      if (state.build?.name !== build) return;
      TERMS = { ...TERMS, ...data.terms };
      for (const g of data.groups) for (const gem of g.gems) GEM_TIPS.set(gem.name, gem);
    }).catch(() => loadAllGems());
  }
  CG.redraw = opts.redraw || ctDraw;
  CG.w = opts.width || CG_W;
  CG.height = opts.height || null;
  const CW = CG.w;
  d = { ...d, skills: d.skills.map(group => ({ ...group, actives: visibleSkills(group) })) };
  const groups = d.skills.filter((x) => x.enabled && x.actives.length);
  const g = cgGraph();
  const at = cgPlaces(groups, g);
  const w = Math.max(...Object.values(at).map((p) => p.x + CW), 600) + 20;
  const hgt = Math.max(...groups.map((grp) => at[grp.id].y + cgHeight(grp)), 200) + 60;
  const board = h("div", { class: "cg-board", style: `width:${w}px;height:${hgt}px` });
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", "cg-lines");
  svg.setAttribute("width", "100%");
  svg.setAttribute("height", "100%");
  svg.innerHTML = `<defs>${CG_KINDS.map((k) => `<marker id="cg-arrow-${k}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" class="cg-m ${k}"/></marker>`).join("")}</defs>`;
  board.append(svg);

  const nodeEls = {};
  const detected = [];
  const drawLines = () => {
    // Include dragged cards and the lower bend of return arrows in the scrollable area.
    let right = 600, bottom = 200;
    for (const [id, node] of Object.entries(nodeEls)) {
      right = Math.max(right, at[id].x + CW);
      bottom = Math.max(bottom, at[id].y + (node.offsetHeight || CG_H));
    }
    board.style.width = (right + 20) + "px";
    board.style.height = (bottom + 80) + "px";
    for (const el of board.querySelectorAll(".cg-label")) el.remove();
    for (const el of svg.querySelectorAll("path.cg-edge")) el.remove();
    [...g.edges, ...detected].forEach((e, i) => {
      const a = at[e.from], b = at[e.to];
      if (!a || !b) return;
      const ha = nodeEls[e.from]?.offsetHeight || CG_H, hb = nodeEls[e.to]?.offsetHeight || CG_H;
      const ax = a.x + CW, ay = a.y + ha / 2, bx = b.x, by = b.y + hb / 2;
      const back = bx < ax;  // to a card on the left or below: from its bottom to the other's bottom
      const [x1, y1, x2, y2] = back ? [a.x + CW / 2, a.y + ha, b.x + CW / 2, b.y + hb] : [ax, ay, bx, by];
      const dx = Math.max(60, Math.abs(x2 - x1) / 2);
      const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
      path.setAttribute("d", back ? `M${x1},${y1} C${x1},${y1 + 70} ${x2},${y2 + 70} ${x2},${y2}` : `M${x1},${y1} C${x1 + dx},${y1} ${x2 - dx},${y2} ${x2},${y2}`);
      path.setAttribute("class", "cg-edge " + e.kind + (e.detected ? " inferred" : "") + (e.broken ? " broken" : ""));
      path.setAttribute("marker-end", `url(#cg-arrow-${e.kind})`);
      svg.append(path);
      const mx = back ? (x1 + x2) / 2 : (x1 + x2) / 2, my = back ? Math.max(y1, y2) + 52 : (y1 + y2) / 2;
      const conds = [...(e.states || []), ...(e.conds || [])];
      board.append(h("button", { class: "cg-label " + e.kind + (e.broken ? " broken" : ""), style: `left:${mx}px;top:${my}px`, title: e.note || t("cgKind_" + e.kind),
        onclick: () => {
          if (!e.detected) return cgEdgeDialog(d, g, i);
          const draft = structuredClone(g);
          const { detected: _, ...edge } = e;
          draft.edges.push(edge);
          cgEdgeDialog(d, draft, draft.edges.length - 1, true);
        } },
      CG_ICON[e.kind], " ", e.note ? (e.note.length > 34 ? e.note.slice(0, 33) + "…" : e.note) : t("cgKind_" + e.kind),
      conds.length ? h("span", { class: "cg-conds" }, conds.map(cgCondName).join(", ")) : null));
    });
  };

  for (const grp of groups) {
    const p = at[grp.id];
    const n = g.nodes[grp.id] || {};
    const sups = grp.gems.filter((x) => x.support && x.enabled);
    const chips = [...(n.states || []), ...(n.conds || [])];
    const el = h("div", { class: "cg-node" + (grp.main ? " main" : "") + (CG.linkFrom === grp.id ? " linking" : ""), style: `left:${p.x}px;top:${p.y}px;width:${CW}px` },
      h("div", { class: "cg-head" }, grp.actives.map((a) => canvasGem(h("span", { class: "cg-skill" }, icon(a), h("b", {}, trName(a))), a, grp.g?.gems.find(x => skillLabel(x.name) === a)))),
      opts.extra ? null : h("div", { class: "cg-sups" }, sups.map((x) => canvasGem(h("span", {}, icon(x.name) || trName(x.name)), x.name))),
      opts.extra ? opts.extra(grp) : null,
      chips.length ? h("div", { class: "cg-chips" }, chips.map((c) => h("span", { class: "chip small" }, cgCondName(c)))) : null,
      h("div", { class: "cg-tools" },
        h("button", { class: "ghost small", title: t("cgLinkHint"), onclick: (ev) => { ev.stopPropagation(); CG.linkFrom = CG.linkFrom === grp.id ? null : grp.id; CG.redraw(); } },
          CG.linkFrom === grp.id ? t("cgLinkCancel") : "➜ " + t("cgLink")),
        h("button", { class: "ghost small", title: t("cgNodeHint"), onclick: (ev) => { ev.stopPropagation(); cgNodeDialog(grp, g, p); } }, "⚙")));
    // pressed after "link" on another card: the arrow from there to here
    el.addEventListener("click", (ev) => {
      if (!CG.linkFrom || CG.linkFrom === grp.id || ev.target.closest("button")) return;
      const from = CG.linkFrom;
      CG.linkFrom = null;
      g.edges.push({ from, to: grp.id, kind: "applies" });
      cgEdgeDialog(d, g, g.edges.length - 1, true);
    });
    // dragged by its head: the place kept
    const head = el.querySelector(".cg-head");
    head.addEventListener("pointerdown", (ev) => {
      ev.preventDefault();
      head.setPointerCapture(ev.pointerId);
      const sx = ev.clientX, sy = ev.clientY, ox = p.x, oy = p.y;
      let moved = false;
      const move = (m) => {
        if (!moved && Math.hypot(m.clientX - sx, m.clientY - sy) < 4) return;
        moved = true;
        p.x = Math.max(0, Math.round(ox + m.clientX - sx));
        p.y = Math.max(0, Math.round(oy + m.clientY - sy));
        el.style.left = p.x + "px";
        el.style.top = p.y + "px";
        drawLines();
      };
      const up = () => {
        head.removeEventListener("pointermove", move);
        head.removeEventListener("pointerup", up);
        if (!moved && !CG.linkFrom) cgExplain(grp, grp.actives[0]);
        if (p.x !== ox || p.y !== oy) {
          for (const [id, q] of Object.entries(at)) g.nodes[id] = { ...(g.nodes[id] || {}), x: q.x, y: q.y };
          cgSave(g);
        }
      };
      head.addEventListener("pointermove", move);
      head.addEventListener("pointerup", up);
    });
    nodeEls[grp.id] = el;
    board.append(el);
  }
  const arrange = () => {
    const order = [...groups].sort((a,b) => {
      const flow = id => [...g.edges, ...detected].reduce((n,e) => n + (e.from === id) - (e.to === id), 0);
      return flow(b.id) - flow(a.id);
    });
    let y = 16;
    for (let i = 0; i < order.length; i += CG_COLS) {
      const row = order.slice(i, i + CG_COLS);
      row.forEach(({id}, col) => {
        const x = 16 + col * (CW + CG_GAP_X);
        g.nodes[id] = { ...g.nodes[id], x, y };
      });
      y += Math.max(...row.map(x => nodeEls[x.id].offsetHeight)) + CG_GAP_Y + 32;
    }
    cgSave(g);
    CG.redraw();
  };
  if (opts.extra) cgDetect(groups, g, nodeEls, detected, drawLines);
  const cardSizes = new ResizeObserver(drawLines);
  for (const node of Object.values(nodeEls)) cardSizes.observe(node);
  requestAnimationFrame(drawLines);
  cgConditions().then(() => drawLines());
  return h("div", { class: "card stack cg-card" },
    h("div", { class: "row" }, h("b", {}, "🔗 ", t("cgTitle")), h("span", { class: "hint" }, CG.linkFrom ? t("cgPickTarget") : t("cgHint"))),
    h("div", { class: "cg-legend small muted" }, CG_KINDS.map((k) => h("span", { class: "cg-leg " + k }, CG_ICON[k], " ", t("cgKind_" + k)))),
    h("div", { class:"row" }, h("button", { class:"ghost small", onclick: arrange }, labText("Расставить автоматически", "Auto arrange")),
      opts.extra ? h("span", { class:"small muted" }, labText("Пунктир — возможная связь. Нажмите на стрелку, чтобы настроить и применить её. Нажмите на умение для разбора.", "Click a dashed suggestion to configure and apply it. Click a skill to inspect it.")) : null),
    skillRoleBoard(d.skills),
    h("div", { class: "cg-scroll" }, board),
    h("div", { class: "small muted" }, t("cgDummyNote")));
}

// conditions to tick: the enemy's states (the dummy's) and the character's (the build's Configuration that moves its damage)
function cgCondPicker(sel, withChar = true) {
  const box = h("div", { class: "stack" });
  const chip = (v, label, extra) => h("button", { class: "chip mt-filter small" + (sel.has(v) ? " on" : ""), title: extra || "",
    onclick: (e) => { if (sel.has(v)) sel.delete(v); else sel.add(v); e.currentTarget.classList.toggle("on"); } }, label);
  box.append(h("div", { class: "small muted" }, t("cgEnemyStates")), h("div", { class: "row at-chips" }, DM_STATES.map((k) => chip(k, t("dmSt_" + k)))));
  if (withChar) {
    const char = h("div", { class: "row at-chips" }, loading(""));
    box.append(h("div", { class: "small muted" }, t("cgCharConds")), char);
    cgConditions().then((list) => char.replaceChildren(...list.slice().sort((a, b) => b.dps - a.dps).slice(0, 30)
      .map((c) => chip(c.var, conditionLabel(c.label), c.dps ? `${c.dps > 0 ? "+" : ""}${fmt(c.dps, 1)}% DPS` : ""))));
  }
  return box;
}

function cgDialog(title, body, buttons) {
  const back = h("div", { class: "ask-back", onclick: (e) => { if (e.target === back) back.remove(); } },
    h("div", { class: "ask card stack cg-dialog", role: "dialog", "aria-modal": "true" }, h("h3", {}, title), ...body, h("div", { class: "row" }, ...buttons(() => back.remove()))));
  document.body.append(back);
  return back;
}

function cgEdgeDialog(d, g, i, fresh = false) {
  const e = g.edges[i];
  const byId = Object.fromEntries(d.skills.map((x) => [x.id, x]));
  const a = byId[e.from], b = byId[e.to];
  if (!a || !b) return;
  const sel = new Set([...(e.states || []), ...(e.conds || [])]);
  let kind = e.kind;
  const kinds = h("div", { class: "cg-kinds" }, CG_KINDS.map((k) => h("button", { class: "cg-kind " + k + (k === kind ? " on" : ""),
    onclick: (ev) => { kind = k; for (const x of kinds.children) x.classList.toggle("on", x === ev.currentTarget); per.hidden = k !== "triggers"; } },
  h("b", {}, CG_ICON[k], " ", t("cgKind_" + k)), h("span", { class: "small muted" }, t("cgKindHint_" + k)))));
  const pick = (grp, cur) => (grp.actives.length > 1 ? h("select", {}, grp.actives.map((x) => h("option", { value: x, selected: x === cur }, trName(x)))) : null);
  const fromSel = pick(a, e.fromSkill), toSel = pick(b, e.toSkill);
  const per = h("label", { class: "row small", hidden: kind !== "triggers" }, t("cgPer"),
    h("input", { type: "number", min: 0.1, max: 100, step: 0.5, value: e.per || 1, style: "width:70px" }));
  const note = h("textarea", { rows: 2, maxlength: 300, placeholder: t("cgNotePh") }, e.note || "");
  const done = (close, keep) => {
    if (keep) {
      const states = [...sel].filter((x) => DM_STATES.includes(x)), conds = [...sel].filter((x) => !DM_STATES.includes(x));
      g.edges[i] = { from: e.from, to: e.to, kind, note: note.value.trim() || undefined,
        fromSkill: fromSel ? fromSel.value : undefined, toSkill: toSel ? toSel.value : undefined,
        states: states.length ? states : undefined, conds: conds.length ? conds : undefined,
        per: kind === "triggers" ? +per.querySelector("input").value || 1 : undefined };
      g.edges[i] = Object.fromEntries(Object.entries(g.edges[i]).filter(([, v]) => v !== undefined));
    } else if (fresh) g.edges.splice(i, 1);
    close();
    if (keep || fresh) { cgSave(g); CG.redraw(); }
  };
  cgDialog(t("cgEdgeTitle", a.actives.map(trName).join(" + "), b.actives.map(trName).join(" + ")),
    [kinds, fromSel || toSel ? h("div", { class: "row small" }, fromSel ? [t("cgFromSkill"), fromSel] : null, toSel ? [t("cgToSkill"), toSel] : null) : null,
      per, h("div", { class: "small muted" }, t("cgNoteLabel")), note, cgCondPicker(sel)],
    (close) => [h("button", { class: "primary", onclick: () => done(close, true) }, t("cgSave")),
      !fresh ? h("button", { class: "ghost danger", onclick: () => { g.edges.splice(i, 1); close(); cgSave(g); CG.redraw(); } }, t("cgDelete")) : null,
      h("button", { class: "ghost", onclick: () => done(close, false) }, t("cancel"))]);
}

// a group's own conditions: what its skills put on the enemies they hit, what the character has while using them
function cgNodeDialog(grp, g, p) {
  const n = g.nodes[grp.id] || {};
  const sel = new Set([...(n.states || []), ...(n.conds || [])]);
  cgDialog(t("cgNodeTitle", grp.actives.map(trName).join(" + ")), [h("div", { class: "hint" }, t("cgNodeHint")), cgCondPicker(sel)],
    (close) => [h("button", { class: "primary", onclick: () => {
      const states = [...sel].filter((x) => DM_STATES.includes(x)), conds = [...sel].filter((x) => !DM_STATES.includes(x));
      const pos = g.nodes[grp.id] || {};
      g.nodes[grp.id] = { x: pos.x ?? p.x, y: pos.y ?? p.y, ...(states.length ? { states } : {}), ...(conds.length ? { conds } : {}) };
      close(); cgSave(g); CG.redraw();
    } }, t("cgSave")), h("button", { class: "ghost", onclick: close }, t("cancel"))]);
}
