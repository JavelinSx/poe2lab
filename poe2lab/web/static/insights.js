// Trade queries stay sequential so the existing trade client can pace requests.
const labText = (ru, en) => LANG === "en" ? en : ru;
function budgetSearch(slots) {
  const txt = labText, build = state.build.name;
  const price = h("input", { type: "number", min: 0.01, step: 0.01, value: 20, style: "width:90px" });
  const result = h("div", { class: "stack" }), status = h("span", { class: "small muted" });
  const label = txt("Подобрать замену", "Find upgrades");
  let redraw = ()=>{};
  const rank = h("select",{"aria-label":txt("Приоритет","Rank by"),onchange:()=>redraw()},
    h("option",{value:"score"},txt("Максимум в бюджете","Best within budget")),
    h("option",{value:"efficiency"},txt("Польза за exalt","Gain per exalt")));
  let running = false, stop = false;
  const button = h("button", { class: "primary small", onclick: async () => {
    if (running) { stop = true; return; }
    const budget = price.valueAsNumber, mode = state.mode;
    if (!price.reportValidity() || !(budget > 0)) return;
    running = true; stop = false; price.disabled = true; button.textContent = txt("Остановить", "Stop");
    const offers = [], failed = [];
    redraw = () => {
      const compare = (a,b)=>b[rank.value]-a[rank.value] || a.cost-b.cost;
      const best = offers.map(items=>items.sort(compare)[0]).sort(compare);
      result.replaceChildren(...best.map((item, i) => h("div", { class:"stack" },
        h("div", { class:"row" }, h("b", {}, (i+1) + ". " + slotName(item.slot)),
          chip("tag",fmt(item.cost,2)+" exalt · "+fmt(item.score,2)+txt(" балла"," score")),
          chip("ok", fmt(item.efficiency, 2) + txt(" балла / exalt", " score / exalt")),
          h("a", { href:item.url, target:"_blank", rel:"noopener noreferrer" }, txt("Открыть поиск","Open search"))),
        tradeList([item], true))));
    };
    result.replaceChildren();
    try {
      for (const { slot } of slots) {
        if (stop || !result.isConnected || state.build?.name !== build || state.mode !== mode) break;
        status.textContent = slotName(slot) + " · " + (slots.findIndex(s => s.slot === slot) + 1) + "/" + slots.length;
        try {
          const data = await api("/api/trade/search", { method:"POST", body:{ slot, mode, budget, build, threshold:0, status:"online" } });
          const candidates = data.searches.flatMap(q => q.items.filter(i => i.efficiency > 0).map(i => ({...i, url:q.url, slot})));
          if (stop || !result.isConnected || state.build?.name !== build || state.mode !== mode) { stop=true; break; }
          if (candidates.length) offers.push(candidates);
          for (const q of data.searches) if (q.error) failed.push(slotName(slot) + " · " + q.error);
        } catch (e) { failed.push(slotName(slot) + " · " + e.message); }
        redraw();
      }
      status.textContent = stop ? txt("Остановлено", "Stopped") : offers.length ? txt("Подходящих слотов · ", "Matching slots · ") + offers.length : txt("Подходящих замен не найдено", "No matching upgrades");
      if (failed.length) result.append(h("details", {}, h("summary", {}, txt("Пропущенные запросы", "Skipped requests")), failed.map(msg => h("div", {class:"small"}, msg))));
    } finally { running = false; price.disabled = false; button.textContent = label; }
  } }, label);
  return h("div", { class:"card stack" }, h("div", { class:"row" }, h("h3", {}, txt("Бюджет на один предмет", "Single item budget")), price, "exalt", rank, button, status),
    h("div", {class:"small muted"}, txt("Поиск по слотам на торговой площадке. Лучшая найденная замена для каждого слота. Сортировку можно менять без повторного поиска.", "Search trade by slot. Best match per slot. Change ranking without repeating the search.")), result);
}

function cgExplain(grp, skill) {
  const txt = labText, box = h("div", { class:"stack" }, loading(t("counting")));
  const dialog = cgDialog(trName(skill), [box], close => [h("button", {class:"ghost", onclick:close}, "×")]);
  dialog.querySelector(".cg-dialog").classList.add("cg-analysis");
  Promise.all([DATA.skills("build"), cached("probes:" + grp.index, () => api("/api/skills/impact?group=" + grp.index + "&" + buildQuery()))]).then(([data, impact]) => {
    const group = data.groups.find(g => g.index === grp.index);
    const gem = group?.gems.find(x => skillLabel(x.name) === skill);
    const related = data.links.filter(l => [...l.uses,...l.creates].some(r => r.group === grp.index));
    const links = related.map(l => {
      const sources = [...new Set(l.creates.map(x => trName(x.gem)))];
      return h("div", { class:l.missing ? "neg" : "small" }, h("b", {}, LANG === "en" ? MECH_EN[l.key] || l.key : l.name),
        " · ", sources.length ? sources.join(", ") : txt("Источник в билде не найден", "No source found in this build"),
        " → ", [...new Set(l.uses.map(x => trName(x.gem)))].join(", "), LANG === "ru" && typeof l.explain === "string" ? h("div", {}, l.explain) : null);
    });
    const range = ([a,b])=>a===b ? fmt(a,2) : fmt(a,2)+"–"+fmt(b,2);
    const triggers = (data.triggers || []).filter(x=>x.group===grp.index ||
      x.fed?.some(f=>skillLabel(f.skill)===skill)).map(x=>h("div",{class:"stack small"},
        h("b",{},t("trgTitle")," · ",x.skills.map(s=>trName(s.name)).join(", ")),
        (x.fed||[]).map(f=>h("div",{},t("trgFed",t("trgEvent_"+f.event),trName(f.skill),fmt(f.perSecond,2)))),
        x.rate ? h("div",{},t("trgRate",range(x.rate.boss),range(x.rate.pack))) :
          h("div",{class:"muted"},txt("Частоту срабатываний определить не удалось.","Trigger rate unavailable.")),
        x.unknown?.length ? h("div",{class:"muted"},t("trgUnknown",x.unknown.map(k=>t("trgEvent_"+k)).join(", "))) : null));
    const good = impact.mods.filter(x => x.gain >= .05);
    const rest = impact.mods.filter(x => x.gain < .05);
    const rows = list => list.map(x => h("div", {class:"row small"}, trMod(x.mod), h("b", {class:x.gain < 0 ? "neg" : x.gain > .05 ? "pos" : "muted"}, pct(x.gain))));
    box.replaceChildren(...[gemTipCard(skill, null, true, gem), ...triggers, ...links,
      ...(group?.gems || []).filter(g => g.dead && g.enabled).map(g => h("div",{class:"neg"},trName(g.name)," · ",g.dead.name)),
      impact.dps > 0 ? h("div", {class:"stack"}, h("b", {}, txt("Что усиливает умение", "Skill DPS gains")), ...rows(good),
        h("details", {}, h("summary", {}, txt("Без прироста DPS в текущих условиях", "No DPS gain under current conditions")), ...rows(rest)))
        : h("div", {class:"muted"}, txt("PoB не показывает прямой DPS. Эффект проверяйте по связям и изменению общего урона.", "PoB reports no direct DPS. Check interactions and the change in overall damage."))].filter(Boolean));
  }).catch(e => { box.textContent = e.message; });
}

async function cgDetect(groups, graph, nodes, detected, draw) {
  const txt = labText, byIndex = new Map(groups.map(g => [g.index, g]));
  const add = (a,b,kind,note) => {
    if (!a || !b || a.id === b.id || [...graph.edges,...detected].some(e => e.from === a.id && e.to === b.id && e.kind === kind)) return;
    detected.push({from:a.id,to:b.id,kind,note,detected:true});
  };
  const problem = (g, msg) => {
    if (!g) return;
    const node = nodes[g.id];
    node.classList.add("broken");
    node.append(h("div",{class:"small neg"},msg));
  };
  const data = await DATA.skills("build");
  for (const link of data.links) for (const consumer of link.uses) {
    const b = byIndex.get(consumer.group);
    const label = LANG === "en" ? MECH_EN[link.key] || link.key : link.name;
    const kind = ["power","frenzy","endurance"].includes(link.key) ? "charges" : "applies";
    if (link.missing) problem(b, txt("Нет источника · ","Missing source · ") + label);
    for (const maker of link.creates) add(byIndex.get(maker.group), b, kind, label);
  }
  const desc = g => g.g.actives.map(a => a.description || "").join(" ").toLowerCase();
  for (const target of groups.filter(g => desc(g).includes("lightning beams") && desc(g).includes("detonator"))) {
    const sources = groups.filter(g => g !== target && (g.g.actives.some(a => a.types.includes("Detonator")) ||
      (desc(g).includes("emit") && desc(g).includes("lightning beams"))));
    if (!sources.length) problem(target, txt("Нет луча или детонатора", "Missing beam or detonator"));
    for (const source of sources) add(source, target, "combo", txt("Детонация в ротации", "Rotation detonation"));
  }
  for (const trigger of data.triggers || []) for (const fed of trigger.fed || []) {
    const source = groups.find(g => g.actives.includes(skillLabel(fed.skill)));
    add(source,byIndex.get(trigger.group),"triggers",t("trgEvent_"+fed.event));
  }
  for (const g of groups) for (const gem of g.g.gems) if (gem.dead && gem.enabled) problem(g,trName(gem.name)+" · "+gem.dead.name);
  for (const edge of graph.edges) {
    const src = groups.find(g => g.id === edge.from), dest = groups.find(g => g.id === edge.to);
    if (!src || !dest) { problem(src || dest,txt("Связанное умение отключено","Linked skill unavailable")); continue; }
    if (edge.kind === "charges") {
      const keys = g => g.g.gems.filter(x=>x.enabled).map(x=>x.mechanics);
      const charges = ["power","frenzy","endurance"];
      const has = (g,k) => charges.filter(c=>keys(g).some(m=>m?.[k]?.includes(c)));
      const made = has(src,"creates"), used = has(dest,"uses");
      if (made.length && used.length && !made.some(c=>used.includes(c))) {
        Object.defineProperty(edge,"broken",{value:true,configurable:true});
        problem(dest,txt("Не совпадает тип зарядов","Charge types do not match"));
      }
    }
  }
  draw();
  try {
    const buffs = await cached("buff-impact", () => api("/api/skills/buffs?" + buildQuery()));
    for (const row of buffs.rows) {
      const g = byIndex.get(row.group);
      if (!g) continue;
      const value = row.gain == null ? (row.delta > 0 ? "+" : "") + fmt(row.delta) : pct(row.gain);
      nodes[g.id].append(h("div",{class:"small " + (row.delta > 0 ? "pos" : row.delta < 0 ? "neg" : "muted")},
        trName(row.name), " · ", buffs.mix ? txt("общий DPS ","combined DPS ") : txt("DPS основного умения ","main DPS "),value));
      if (row.delta > 0 && g.g.actives.some(a=>a.types.some(k=>["Buff","Aura","Warcry","Mark","AppliesCurse"].includes(k))))
        add(g,groups.find(x=>x.main),"buff",value);
    }
    draw();
  } catch (e) { toast(e.message); }
}
