// Trade queries stay sequential so the existing trade client can pace requests.
const labText = (ru, en) => LANG === "en" ? en : ru;
let tradeUnit="exalted";
try {tradeUnit=localStorage.getItem("poe2lab.currency")||tradeUnit;}catch(_){}
const gearCurrency=()=>Object.hasOwn(TRADE_CURRENCY,tradeUnit)?tradeUnit:"exalted";
function gearCurrencyPicker(){
  const tr=labText;
  const label=tr("Валюта поиска","Trade currency");
  return h("select",{"aria-label":label,title:label,onchange:e=>{
    tradeUnit=e.target.value;
    try{localStorage.setItem("poe2lab.currency",tradeUnit);}catch(_){}
    for(const key of Object.keys(tradeState))delete tradeState[key];
    switchTab("gear");
  }},Object.entries(TRADE_CURRENCY).map(([id,name])=>h("option",{value:id,selected:id===gearCurrency()},trName(name))));
}
function budgetSearch(slots) {
  const currency=gearCurrency(), unit=trName(TRADE_CURRENCY[currency]);
  const txt = labText, build = state.build.name;
  const picker=gearCurrencyPicker(), key="poe2lab.budget."+currency;
  let amount=currency==="divine"?50:currency==="mirror"?1:20;
  try {amount=Number(localStorage.getItem(key))||amount;}catch(_){}
  const price=h("input",{type:"number",min:0.000001,max:1e9,step:"any",value:amount,style:"width:90px",
    "aria-label":txt("Бюджет","Budget"),oninput:e=>{
      if(e.target.validity.valid && e.target.valueAsNumber>0)try{localStorage.setItem(key,e.target.value);}catch(_){}
    }});
  const bundle=h("div",{class:"stack"}), result = h("div", { class: "stack" }), status = h("span", { class: "small muted" });
  const label = txt("Подобрать замену", "Find upgrades");
  let redraw = ()=>{};
  const rank = h("select",{"aria-label":txt("Приоритет","Rank by"),onchange:()=>redraw()},
    h("option",{value:"score"},txt("Максимум в бюджете","Best within budget")),
    h("option",{value:"efficiency"},txt("Польза за единицу","Gain per unit")));
  const categories={
    weapon:txt("Оружие","Weapons"),armour:txt("Броня","Armour"),jewellery:txt("Бижутерия","Jewellery")
  };
  const ids=Object.keys(categories);
  const split=h("select",{"aria-label":txt("Распределение бюджета","Budget allocation")},
    h("option",{value:"auto"},txt("Общий бюджет","Shared budget")),
    ...ids.map(id=>h("option",{value:id},txt("Приоритет · ","Prioritize · ")+categories[id])),
    h("option",{value:"custom"},txt("Вручную","Custom")));
  const fields={}, balance=h("span",{class:"small",role:"status"});
  const editor=h("div",{class:"stack budget-split"},
    h("div",{class:"lab-grid"},ids.map(id=>{
      fields[id]=h("input",{type:"number",min:0,max:1e9,step:"any",oninput:()=>{
        split.value="custom";update();
      }});
      const names=slots.filter(x=>x.category===id).map(x=>slotName(x.slot));
      return h("label",{class:"stack small"},h("b",{},categories[id]),fields[id],
        h("span",{class:"muted"},names.join(" · ")||txt("Нет доступных слотов","No eligible slots")));
    })),balance);
  const getLimits=()=>split.value==="auto"?null:Object.fromEntries(ids.map(id=>[id,fields[id].valueAsNumber]));
  const round=v=>Math.round(v*1e6)/1e6;
  function distribution(){
    const total=price.valueAsNumber, limits=getLimits();
    if(!limits)return total>0;
    const valid=ids.every(id=>Number.isFinite(limits[id]) && limits[id]>=0);
    const rest=round(total-ids.reduce((n,id)=>n+limits[id],0));
    const good=valid && rest>=0 && rest<total && total>0;
    balance.className="small "+(good?"muted":"bad");
    balance.textContent=!valid||!Number.isFinite(rest)?txt("Заполни все суммы","Enter all amounts"):
      rest<0?txt("Превышение · ","Over budget · ")+(-rest)+" "+unit:
      txt("Не распределено · ","Unallocated · ")+rest+" "+unit+txt(" · Остаток между категориями не переносится."," · Unused funds stay in their category.");
    return good;
  }
  function preset(){
    const total=price.valueAsNumber;
    if(ids.includes(split.value) && total>0){
      const other=round(total/5);
      for(const id of ids)fields[id].value=id===split.value?round(total-2*other):other;
    }else if(split.value==="custom" && ids.every(id=>fields[id].value==="")){
      split.value="weapon";preset();split.value="custom";
    }
  }
  function update(){
    editor.hidden=split.value==="auto";
    button.disabled=!distribution();
    status.textContent="";
    bundle.replaceChildren();result.replaceChildren();redraw=()=>{};
    if(!button.disabled)try{localStorage.setItem(key+".allocation",JSON.stringify({split:split.value,limits:getLimits()}));}catch(_){}
  }
  split.onchange=()=>{preset();update();};
  price.addEventListener("input",()=>{preset();update();});
  let running = false, stop = false;
  const method=purchasePicker(()=>{
    if(running)stop=true;
    update();
    rank.onchange=()=>redraw();
  });
  const button = h("button", { class: "primary small", onclick: async () => {
    if (running) { stop = true; return; }
    const budget = price.valueAsNumber, mode = state.mode, purchase=tradeStatus();
    if (!price.reportValidity() || !distribution()) return;
    const limits=getLimits();
    const eligible=slots.filter(s=>!limits || limits[s.category]>0)
      .sort((a,b)=>limits?limits[b.category]-limits[a.category]:0);
    if(!eligible.length){status.textContent=txt("Нет слотов с выделенным бюджетом","No eligible slots with a budget");return;}
    method.disabled=split.disabled=editor.inert=true;
    running = true; stop = false; picker.disabled = price.disabled = true; button.textContent = txt("Остановить", "Stop");
    const offers = [], failed = [];
    bundle.replaceChildren();
    redraw = () => {
      const compare = (a,b)=>b[rank.value]-a[rank.value] || a.cost-b.cost;
      const best = offers.map(items=>items.sort(compare)[0]).sort(compare);
      result.replaceChildren(...best.map((item, i) => h("div", { class:"stack" },
        h("div", { class:"row" }, h("b", {}, (i+1) + ". " + slotName(item.slot)),
          chip("tag",fmt(item.cost,2)+" "+unit+" · "+fmt(item.score,2)+txt(" балла"," score")),
          chip("ok", fmt(item.efficiency, 2) + txt(" балла / ", " score / ")+unit),
          h("a", { href:item.url, target:"_blank", rel:"noopener noreferrer" }, txt("Открыть поиск","Open search"))),
        tradeList([item], true))));
    };
    result.replaceChildren();
    try {
      for (const [i,{slot,category}] of eligible.entries()) {
        if (stop || !result.isConnected || state.build?.name !== build || state.mode !== mode) break;
        status.textContent = slotName(slot) + " · " + (i+1) + "/" + eligible.length;
        try {
          const data = await api("/api/trade/search", { method:"POST", body:{ slot, mode, currency, budget:limits?limits[category]:budget, build, threshold:0, status:purchase } });
          const candidates = data.searches.flatMap(q => q.items.filter(i => i.efficiency > 0).map(i => ({...i, url:q.url, slot})));
          if (stop || !result.isConnected || state.build?.name !== build || state.mode !== mode) { stop=true; break; }
          if (candidates.length) offers.push(candidates);
          for (const q of data.searches) if (q.error) failed.push(slotName(slot) + " · " + q.error);
        } catch (e) { failed.push(slotName(slot) + " · " + e.message); }
        redraw();
      }
      if(purchase!==tradeStatus())return;
      status.textContent = stop ? txt("Остановлено", "Stopped") : offers.length ? txt("Подходящих слотов · ", "Matching slots · ") + offers.length : txt("Подходящих замен не найдено", "No matching upgrades");
      if (!stop && offers.length) {
        const items=new Map(offers.flat().filter(x=>x.candidate).map(x=>[x.candidate,x]));
        const keep=h("input",{type:"checkbox",checked:true});
        const summary=h("div",{class:"stack"});
        const calc=h("button",{class:"primary small",onclick:async()=>{
          calc.disabled=rank.disabled=true;
          keep.disabled=true;
          summary.replaceChildren(loading(t("counting")));
          try{
            const {best,checked}=await api("/api/trade/plan",{method:"POST",body:{
              build,mode,currency,budget,limits,ranking:rank.value,keep_resists:keep.checked,candidates:[...items.keys()].slice(0,500)}});
            summary.replaceChildren(h("div",{class:"muted small"},txt("Проверено наборов в PoB · ","Sets checked in PoB · ")+checked));
            if(!best)summary.append(txt("Нет подходящих наборов среди проверенных.","No matching sets among those checked."));
            else summary.append(h("b",{},fmt(best.cost,2)+" / "+fmt(budget,2)+" "+unit),
              ...(limits?[h("div",{class:"row"},ids.map(id=>chip("tag",categories[id]+" · "+round(best.spent[id])+" / "+limits[id]))),
                h("div",{class:"muted small"},txt("Остаток · ","Remaining · ")+round(budget-best.cost)+" "+unit)]:[]),
              deltas(best.changes,METRIC,0.01),
              h("div",{class:"small"},Object.entries({...best.attributes,...best.resist}).map(([k,v])=>
                h("span",{class:v<0?"neg":"muted"},(k in best.resist?t("dmgFull_"+k):k)+" "+(v>0?"+":"")+fmt(v,1)+(k in best.resist?"%":"")+"  "))),
              ...best.keys.map(key=>{const x=items.get(key);return h("details",{},h("summary",{},slotName(x.slot)+" · "+(x.name||x.base)+" · "+fmt(x.cost,2)+" "+unit),
                tradeList([x],true),h("a",{href:x.url,target:"_blank",rel:"noopener noreferrer"},txt("Открыть поиск","Open search")));}));
          }catch(e){summary.textContent=e.message;}finally{calc.disabled=keep.disabled=rank.disabled=false;}
        }},txt("Распределить бюджет","Allocate budget"));
        rank.onchange=()=>{redraw();summary.replaceChildren();};
        keep.onchange=()=>summary.replaceChildren();
        bundle.replaceChildren(h("div",{class:"row"},calc,h("label",{class:"row small"},keep,txt("Не снижать сопротивления","Keep resistances"))),
          h("div",{class:"small muted"},txt("Общий бюджет поиска ","Search budget ")+budget+" "+unit+" · "+txt("PoB проверит до 48 вариантов из найденных улучшений.","PoB checks up to 48 options from the upgrades found.")),summary);
      }
      if (failed.length) result.append(h("details", {}, h("summary", {}, txt("Пропущенные запросы", "Skipped requests")), failed.map(msg => h("div", {class:"small"}, msg))));
    } finally { running = false; method.disabled=split.disabled=editor.inert=picker.disabled=price.disabled=false; button.textContent = label; }
  } }, label);
  try {
    const saved=JSON.parse(localStorage.getItem(key+".allocation"));
    if(saved && [...ids,"custom"].includes(saved.split)){
      split.value=saved.split;
      for(const id of ids)fields[id].value=saved.limits[id];
      preset();
    }
  }catch(_){}
  update();
  return h("div", { class:"card stack" }, h("div", { class:"row" }, h("h3", {}, txt("Бюджет на экипировку", "Gear budget")), price, picker, method, split, rank, button, status),editor,
    h("div", {class:"small muted"}, txt("Поиск по слотам только в выбранной валюте. Ниже — отдельные предложения по слотам. Нажми «Распределить бюджет», чтобы проверить их вместе с учётом лимитов.", "Search by slot in the selected currency only. Individual offers by slot. Choose Allocate budget to evaluate sets within the limits.")), bundle, result);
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


function labDiagnostics() {
  const tr=labText, output=h("div",{class:"stack"});
  const run=h("button",{class:"ghost small",onclick:async()=>{
    run.disabled=true;
    output.replaceChildren(loading(t("counting")));
    const checks=await Promise.allSettled([
      cached("dummy-skills",()=>api("/api/dummy/skills?"+buildQuery())), DATA.skills("build"), DATA.tree()]);
    if(!output.isConnected) return;
    const [dummy,skills,tree]=checks.map(x=>x.value);
    if(skills?.terms) Object.assign(TERMS,skills.terms);
    const issues=[];
    function add(tab,title,advice,warning=true,terms=[]) {
      issues.push(h("div",{class:"lab-line"},h("div",{},h("b",{class:warning?"bad":""},title),
        h("div",{class:"small"},advice),termChips(terms)),h("button",{class:"ghost small",onclick:()=>switchTab(tab)},t("tab_"+tab))));
    }
    const a=dummy?.audit||{};
    if(a.SpiritUnreserved<0) add("skills",tr("Не хватает духа","Spirit deficit")+" · "+fmt(-a.SpiritUnreserved),
      tr("Проверь награды кампании, комплект оружия и включённые ауры.","Check campaign rewards, weapon set and active auras."));
    if(a.ManaUnreserved<0) add("skills",tr("Не хватает маны","Mana deficit")+" · "+fmt(-a.ManaUnreserved),
      tr("Уменьши резерв маны.","Reduce mana reservation."));
    for(const s of dummy?.skills||[]) {
      const sc=dummy.scenario||dummy.defaultScenario;
      if(s.kind!=="damage" || !sc.skills[s.id]?.on || sc.excluded?.includes(s.id) || s.triggered) continue;
      if(s.mana>0 && a.ManaUnreserved!=null && s.mana>a.ManaUnreserved)
        add("dummy",trName(s.name),tr("Стоимость выше свободной маны. Проверь поддержки.","Cost exceeds free mana. Check supports.")+" "+fmt(s.mana)+" > "+fmt(a.ManaUnreserved));
      if(s.consumes && sc.skills[s.id].mode==="charges" && (!sc.skills[sc.skills[s.id].generator]?.on || sc.excluded?.includes(sc.skills[s.id].generator)))
        add("dummy",trName(s.name),tr("Для серии нужен активный генератор зарядов.","Enable a charge generator for this burst."));
    }
    for(const g of skills?.groups||[]) {
      if(g.enabled===false) continue;
      const active=g.gems.filter(x=>x.enabled);
      if(g.meta?.missing?.length) add("skills",trName(g.meta.gem),t("metaMissing",g.meta.missing.map(k=>t("metaSrc_"+k)).join(", ")));
      if(g.meta?.kind==="energy" && !g.meta.socketed.length) add("skills",trName(g.meta.gem),
        tr("Нет вложенного умения для срабатывания. Добавь совместимый камень.","No skill to trigger. Socket a compatible gem."));
      for(const gem of active) {
        if(gem.dead) add("skills",trName(gem.name),gem.dead.name+" · "+tr("Проверь совместимость поддержки с умением.","Check support compatibility."));
        if(!gem.support) continue;
        const text=[gem.description,...(gem.stats||[])].join(" ").toLowerCase();
        for(const [key,pattern] of Object.entries({freeze:/cannot freeze|cannot_freeze|never_freeze/,shock:/cannot shock|never_shock|cannot_shock/,ignite:/cannot ignite|never_ignite|cannot_ignite/,poison:/cannot poison|cannot_poison/,bleed:/cannot cause bleeding|cannot_bleed/})) {
          if(!pattern.test(text))continue;
          const source=active.find(x=>!x.support && x.mechanics?.creates?.includes(key));
          const link=skills.links.find(l=>l.key===key && l.uses.length);
          if(source && link) add("skills",trName(source.name)+" · "+trName(gem.name),
            tr("Поддержка может блокировать эффект «","Support may prevent “")+(LANG==="ru"?link.name:MECH_EN[key]||key)+tr("». Проверь другой источник для ","”. Check another source for ")+link.uses.map(x=>trName(x.gem)).join(", "));
        }
      }
    }
    for(const l of skills?.links||[]) if(l.missing) add("skills",l.uses.map(x=>trName(x.gem)).join(", "),
      tr("Проверь источник механики · ","Check mechanic source · ")+(LANG==="ru"?l.name:MECH_EN[l.key]||l.key),true,l.terms);
    for(const x of skills?.triggers||[]) if(!x.fed?.length && !x.rate)
      add("skills",x.skills.map(s=>trName(s.name)).join(", "),tr("Не удалось подтвердить источник триггера. Проверь условия срабатывания.","Trigger source unconfirmed. Check activation conditions."),false);
    for(const n of (tree?.respec||[]).slice(0,3)) add("tree",trName(n.name),
      tr("Есть более выгодные пути за очко. Сравни результат перед заменой.","Higher value paths available. Preview the swap first."),false);
    if(tree?.unseen?.length) add("tree",tr("PoB не видит численного эффекта","No measured effect in PoB"),
      tree.unseen.slice(0,4).map(n=>trName(n.name)).join(", ")+tr(". Проверь условия вручную перед снятием.",". Verify utility before removing."),false);
    output.replaceChildren(...issues,...checks.filter(x=>x.status==="rejected").map(x=>h("div",{class:"bad"},x.reason.message)));
    if(!output.childElementCount) output.textContent=tr("В проверенных механиках проблем не найдено.","No issues detected in checked mechanics.");
    run.disabled=false;
  }},tr("Проверить билд","Check build"));
  return h("div",{class:"card stack lab-diagnostics"},h("div",{class:"row"},h("h3",{},tr("Диагностика","Diagnostics")),run),output);
}


function dmLabTools() {
  const r=DM.res, tr=labText;
  if (!r?.skills || !r.dummies.length) return null;
  const panel=h("div",{class:"stack small"});
  const info=h("div",{class:"stack"});
  const options=dmDpsOptions().filter(s=>DM.sc.skills[s.id]?.on && !s.travel && !s.triggered && DM.sc.skills[s.id].mode==="spam");
  const scenario=()=>({...structuredClone(DM.sc),char:DM.sc.char || {x:r.char.x,y:r.char.y}});
  const valid=()=>panel.isConnected && DM.res===r;
  const action=(label,fn)=>h("button",{class:"ghost small",onclick:async()=>{
    panel.querySelectorAll("button").forEach(b=>b.disabled=true);
    info.replaceChildren(loading(t("counting")));
    try {await fn();} catch(err){info.textContent=err.message;}
    finally {panel.querySelectorAll("button").forEach(b=>b.disabled=false);}
  }},label);
  const rotate=action(tr("Подобрать ротацию","Find rotation"),async()=>{
    const initial=scenario();
    initial.rotation=true;
    const cases=[{label:tr("Текущие доли","Current shares"),sc:initial}];
    function add(a,b) {
      const sc=structuredClone(initial);
      for(const s of options) sc.skills[s.id].share=s===a?(b?50:100):s===b?50:0;
      cases.push({skill:a,label:dmEffectName(a)+(b?" + "+dmEffectName(b)+" · 50/50":" · 100%"),sc});
    }
    options.forEach(s=>add(s));
    const evaluate=async c=>{
      info.textContent=tr("Считаю · ","Calculating · ")+c.label;
      const data=await api("/api/dummy/calc?preview=true&"+buildQuery(),{method:"POST",body:{scenario:c.sc}});
      c.total=data.total;
    };
    for(const c of cases){if(!valid())return; await evaluate(c);}
    const top=cases.slice(1).sort((a,b)=>b.total-a.total).slice(0,3);
    for(let i=0;i<top.length;i++) for(const other of top.slice(i+1)){
      if(!valid())return;
      add(top[i].skill,other.skill);
      await evaluate(cases.at(-1));
    }
    if(!valid())return;
    const before=cases[0].total;
    cases.sort((a,b)=>b.total-a.total);
    const best=cases[0];
    info.replaceChildren(h("b",{},tr("Вся ротация с расходом маны · ","Full rotation with mana costs · ")+fmt(before)+" → "+fmt(best.total)+" DPS"),
      ...cases.map(c=>h("div",{},c.label+" · "+fmt(c.total)+" DPS")),
      h("button",{class:"primary small",onclick:()=>{
        if(!valid())return;
        DM.sc.rotation=true;
        for(const s of options) DM.sc.skills[s.id].share=best.sc.skills[s.id].share;
        DM.dpsId="";
        try {localStorage.removeItem(dmKey()+":dps");}catch(_){}
        dmChanged();
      }},tr("Применить лучший вариант","Apply best option")));
  });
  const guide=action(tr("Сравнить с гайдом","Compare with guide"),async()=>{
    const g=await api("/api/dummy/guide?"+buildQuery(),{method:"POST",body:{scenario:scenario()}});
    info.replaceChildren(h("b",{},tr("Персонаж / гайд · все умения","Character / guide · all skills")),
      h("div",{},"DPS · "+fmt(r.total)+" / "+fmt(g.total)+" · "+tr("Пик на цели ","Peak target ")+fmt(r.best)+" / "+fmt(g.best)),
      h("div",{class:"muted"},tr("Одинаковые цели и позиция. У гайда стандартная ротация.","Same targets and position. Guide uses default rotation.")));
  });
  const compare=action(tr("Сравнить умения","Compare skills"),async()=>{
    const rows=[];
    for(const s of dmDpsOptions()){
      if(!valid())return;
      const sc=scenario(), p=sc.skills[s.id];
      if(!p) continue;
      p.on=true;
      if(p.mode==="spam") for(const [id,x] of Object.entries(sc.skills)) if(x.mode==="spam") x.share=id===s.id?100:0;
      info.textContent=dmEffectName(s);
      const data=await api("/api/dummy/calc?preview=true&breakdown=true&"+buildQuery(),{method:"POST",body:{scenario:sc}});
      rows.push({s,dps:data.skills.filter(x=>x.id===s.id||x.id===s.id+":x").reduce((n,x)=>n+x.dps,0)});
    }
    info.replaceChildren(h("b",{},tr("Отдельные пробы · основной атаке выделено 100%","Individual previews · 100% primary attack time")),
      ...rows.sort((a,b)=>b.dps-a.dps).map(x=>h("div",{class:"lab-line"},dmEffectName(x.s),h("b",{},fmt(x.dps)+" DPS"))));
  });
  const parts=Object.entries(dmDpsSkill()?.hitParts||{}).filter(([,n])=>n>0);
  const sum=parts.reduce((n,[,v])=>n+v,0);
  panel.append(h("div",{class:"dm-tools"},compare,...(options.length>1?[rotate]:[]),...(state.build.main?[guide]:[])),info);
  if(sum)panel.append(h("div",{class:"dm-tools"},tr("Средний удар PoB без периодического урона","PoB average hit excluding DoT"),
    parts.map(([k,v])=>chip("tag",t("dmgFull_"+k)+" "+fmt(100*v/sum,1)+"%"))));
  return panel;
}


function ninjaGearCard() {
  const tr=labText, b=state.build, asc=b.info.ascendancy, currency=gearCurrency(), unit=trName(TRADE_CURRENCY[currency]);
  const card=h("div",{class:"card stack peer-card"},h("h3",{},tr("Что носят похожие персонажи","Gear on similar characters")," · poe.ninja"));
  if(!asc) {
    card.append(h("div",{class:"muted"},tr("Для поиска нужно возвышение.","Choose an ascendancy to search.")));
    return card;
  }
  const names=[...new Set([b.mainSkill,...(b.groups||[]).filter(g=>g.enabled).flatMap(g=>g.skills)].map(skillLabel).filter(Boolean))];
  const skills=h("select",{"aria-label":tr("Основное умение","Main skill")},
    h("option",{value:""},tr("Только возвышение","Ascendancy only")),
    names.map(n=>h("option",{value:n,selected:n===skillLabel(b.mainSkill)},trName(n))));
  const extra=h("select",{"aria-label":tr("Дополнительное умение","Additional skill")},
    h("option",{value:""},tr("Без дополнительного умения","No extra skill")),names.map(n=>h("option",{value:n},trName(n))));
  const order=h("select",{"aria-label":tr("Выборка","Sample")},
    h("option",{value:"all"},tr("Все найденные","All matches")),
    h("option",{value:"level"},tr("По уровню · до 10","By level · up to 10")),
    h("option",{value:"dps"},tr("По DPS · до 10","By DPS · up to 10")));
  const weapon=h("input",{type:"checkbox",onchange:()=>{if(weapon.checked && order.value==="all") order.value="level";}});
  order.onchange=()=>{if(order.value==="all")weapon.checked=false;};
  const budget=h("input",{type:"number",min:0.000001,max:1e9,step:"any",placeholder:tr("Без лимита","No limit"),style:"width:112px"});
  const result=h("div",{class:"stack"});
  const controls=h("div",{class:"row peer-controls"},chip("tag",trName(asc)),skills,extra,order,
    h("label",{class:"row small"},weapon,tr("Мой тип оружия","My weapon type")),
    h("label",{class:"row small"},tr("До","Up to"),budget,unit));
  const run=h("button",{class:"primary small",onclick:async()=>{
    if(!budget.reportValidity())return;
    const required=[...new Set([skills.value,extra.value].filter(Boolean))];
    const request={build:b.name,skills:required,currency,order:order.value,weapon:weapon.checked,budget:budget.value?budget.valueAsNumber:null};
    controls.inert=true;
    result.replaceChildren(loading(tr("Получаю статистику и примеряю предметы в PoB…","Fetching statistics and evaluating items in PoB…")));
    try {
      const r=await api("/api/gear/peers",{method:"POST",body:request});
      if(!card.isConnected)return;
      const ratio=n=>n+"/"+r.total+" · "+fmt(n*100/r.total,1)+"%";
      const header=h("div",{class:"row"},h("b",{},r.league+" · "+trName(r.asc)),
        required.map(n=>chip("tag",trName(n))),chip("tag",tr("Найдено · ","Matches · ")+r.found),
        r.profiles?chip("tag",tr("Разобрано · ","Inspected · ")+r.total):null,
        request.weapon?chip("tag",trName(r.weapon)):null);
      result.replaceChildren(header);
      if(!r.total) {
        result.append(tr("Нет подходящих профилей. Попробуй убрать один из фильтров.","No matching profiles. Try removing a filter."));
        return;
      }
      result.append(h("div",{class:"small muted"},tr("Частота среди персонажей. PoB примеряет стандартный вариант предмета. Цены ориентировочные.","Character frequency. PoB uses the default item variant. Prices are estimates.")));
      if(!r.priced)result.append(h("div",{class:"warn small"},tr("Нет курса или цен в этой лиге.","No prices or exchange rate for this league.")));
      if(request.budget)result.append(h("div",{class:"small muted"},tr("Предметы без цены исключены.","Unpriced items excluded.")));
      function assessment(x) {
        if(x.worn)return chip("tag",tr("Уже надето","Equipped"));
        if(x.level>b.info.level)return chip("warn",t("level",x.level));
        if(!x.changes)return chip("tag",tr("Нет точной примерки","No reliable preview"));
        if(x.unmet.length)return chip("must",tr("Не хватает · ","Missing · ")+x.unmet.map(k=>({SpiritUnreserved:tr("духа","Spirit"),ManaUnreserved:tr("маны","Mana")})[k]||k).join(", "));
        if(x.unread?.length)return chip("warn",tr("Часть свойств не учтена","Some mods not modeled"));
        const {dps,ehp}=x.changes;
        if(dps>0.1 && ehp>=-0.1 || ehp>0.1 && dps>=-0.1)return chip("ok",tr("Есть прирост","Upgrade"));
        if(dps<=0 && ehp<=0 && x.score<-.1)return chip("must",tr("Потери","Downgrade"));
        return chip("tag",tr("Альтернатива","Sidegrade"));
      }
      for(const x of r.rows){
        const row=h("div",{class:"peer-item stack"},
          h("div",{class:"row"},itemIcon(x.name,x.base,"unique"),h("b",{},trName(x.name)),
            chip("tag",ratio(x.count)),x.slot?slotName(x.slot):trName(x.base),assessment(x),
            h("span",{class:"muted small"},x.price==null?tr("Цена неизвестна","Price unknown"):"≈ "+fmt(x.price,x.price<.01?5:2)+" "+unit)),
          x.changes?deltas(x.changes,METRIC,0.1):null,
          h("details",{},h("summary",{class:"small"},tr("Свойства","Modifiers")),
            x.lines.map(l=>h("div",{class:"small"+(x.unread.includes(l)?" warn":"")},trMod(l)))));
        if(!r.profiles) {
          const links=h("div",{class:"small stack"});
          const related=h("button",{class:"ghost small",onclick:async()=>{
            related.disabled=true;
            const params=new URLSearchParams({ascendancy:r.asc,item:x.name,limit:"1",league:r.league});
            required.forEach(n=>params.append("skill",n));
            links.replaceChildren(loading(t("counting")));
            try{
              const set=await api("/api/ladder/top?"+params);
              const group=(title,rows)=>rows.length?h("div",{},h("b",{},title+" · "),
                rows.slice(0,5).map(v=>trName(v.name)+" ("+fmt(100*v.count/set.total,1)+"%)").join(", ")):null;
              links.replaceChildren(h("div",{class:"muted"},tr("Персонажей с этим предметом · ","Characters wearing this item · ")+set.total));
              if(set.total)for(const part of [
                group(tr("Другие уники","Other uniques"),set.uniques.filter(u=>u.name!==x.name)),
                group(tr("Ключевые пассивы","Keystones"),set.keystones),
                group(tr("Другие умения","Other skills"),set.skills.filter(u=>!required.includes(u.name)))
              ])if(part)links.append(part);
              related.remove();
            }catch(e){links.textContent=e.message;related.disabled=false;}
          }},tr("С чем носят","Common combinations"));
          row.append(h("div",{class:"row"},related),links);
        }
        result.append(row);
      }
      if(!r.rows.length)result.append(tr("Нет подходящих уников в каталоге PoB с этими фильтрами.","No matching uniques in the PoB catalog."));
      if(r.profiles){
        if(r.combos.length)result.append(h("b",{},tr("Носят вместе · совместная примерка","Worn together · combined preview")),
          ...r.combos.map(x=>h("div",{class:"peer-item stack"},h("div",{class:"row"},
            h("b",{},x.names.map(n=>trName(n)).join(" + ")),ratio(x.count),assessment(x)),
            h("div",{class:"small muted"},x.slots.map(s=>slotName(s)).join(" + ")),deltas(x.changes,METRIC,0.1))));
        result.append(h("details",{},h("summary",{},tr("Редкие вещи · базы и свойства","Rare gear · bases and modifiers")),
          [...r.bases,...r.mods].map(([line,n])=>h("div",{class:"lab-line small"},line.includes("#")?trMod(line):trName(line),ratio(n)))),
          h("details",{},h("summary",{},tr("Просмотренные персонажи","Inspected characters")),r.profiles.map(c=>h("div",{},
            h("a",{href:c.url,target:"_blank",rel:"noopener noreferrer"},c.name+" · "+t("level",c.level)+" · "+trName(c.skill))))));
      }
    } catch(e){result.replaceChildren(h("div",{class:"bad"},e.message));}
    finally {controls.inert=false;}
  }},tr("Проанализировать","Analyze"));
  controls.append(run);
  controls.addEventListener("change",()=>result.replaceChildren());
  card.append(controls,h("div",{class:"small muted"},tr("Выбери сортировку по уровню или DPS для анализа связок и редких вещей среди профилей, возвращённых poe.ninja.","Select level or DPS to inspect pairs and rare gear within profiles returned by poe.ninja.")),result);
  return card;
}
