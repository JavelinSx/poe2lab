// Static layout, optional playback of recorded tick geometry. Camera never changes the scenario.
const dmText = (ru, en) => LANG === "ru" ? ru : en;
const dmBtn = (label, onclick) => h("button", { class: "ghost small", onclick }, label);
function dmArena(svg, W, H, k, at, skills) {
  const { X, Y, el } = DM.fieldMap, r = dmDpsView(), sc = DM.sc, tr = dmText;
  const cam = DM.camera ||= { x: 0, y: 0, z: 1 };
  const view = () => svg.setAttribute("viewBox", [cam.x, cam.y, W / cam.z, H / cam.z].join(" "));
  const zoom = (factor, x = .5, y = .5) => {
    const old = cam.z;
    cam.z = Math.max(.65, Math.min(5, old * factor));
    cam.x += x * W * (1 / old - 1 / cam.z);
    cam.y += y * H * (1 / old - 1 / cam.z);
    view();
  };
  view();
  svg.addEventListener("wheel", e => {
    e.preventDefault();
    const rect = svg.getBoundingClientRect();
    zoom(e.deltaY < 0 ? 1.18 : 1 / 1.18, (e.clientX - rect.left) / rect.width, (e.clientY - rect.top) / rect.height);
  }, { passive: false });
  svg.onpointerdown = e => {
    const start = { ...cam }, scale = W / svg.getBoundingClientRect().width / cam.z;
    svg.setPointerCapture(e.pointerId);
    svg.onpointermove = p => {
      cam.x = start.x + (e.clientX - p.clientX) * scale;
      cam.y = start.y + (e.clientY - p.clientY) * scale;
      view();
    };
    svg.onlostpointercapture = () => { svg.onpointermove = null; };
  };
  const layer = name => el("g", { class: "dm-overlay " + name });
  const marks = layer("dm-marks"), fx = layer("dm-fx");
  svg.append(marks, fx);
  const modes = [tr("Цели","Targets"), "DPS", tr("Охват","Coverage"), tr("Пересечение","Overlap"), tr("Состояния","States"),tr("Попадания","Hits")];
  const info = h("div", { class: "dm-info" });
  const targets = new Map(sc.dummies.map(d => [d.id, d]));
  const rows = r?.dummies || [];
  const count = rows.filter(d => d.dps > 0).length;
  const highlight = id => {
    const d = rows.find(v => v.id === id), p = targets.get(id);
    if (!d || !p) return;
    const pos = fmt(Math.hypot(p.x - at.x, p.y - at.y), 1);
    const lines = r.skills.filter(s => s.dummies[id]).map(s => trName(s.name) + " " + fmt(s.dummies[id]));
    info.replaceChildren(h("b", {}, t("dmKind_" + p.kind) + " · " + pos + tr(" м"," m") + " · " + fmt(d.dps) + " DPS · " + fmt(d.hitsPerSecond,1) + tr(" поп./с за всю ротацию"," hits/s across rotation")),
      h("div", {}, [...d.states.map(x => t("dmSt_" + x)), ...d.curses.map(x => trName(DM.cat.find(s => s.id === x)?.name || x)), ...lines].join(" · ")));
  };
  const label = (x, y, text, size = 10) => el("text", { x, y, "font-size": size, "text-anchor":"middle" }, text);
  const legend = h("span", { class:"small muted" });
  const paint = () => {
    marks.replaceChildren();
    for (let x = 0; x <= 20; x += 5) marks.append(label(X(x), H - 9, x + tr(" м"," m")));
    for (const rad of [2, 5, 10]) marks.append(el("circle", { cx:X(at.x), cy:Y(at.y), r:rad*k, class:"dm-distance" }));
    const mode = DM.mode || 0;
    legend.textContent = [tr("Цвет цели · тип противника","Target colour · enemy type"),
      tr("Урон по цели · максимум ","Damage per target · peak ") + fmt(r?.best || 0),
      tr("Бирюзовый · есть урон   /   Серый · нет","Teal · damaged   /   Grey · untouched"),
      tr("Число источников урона","Damage source count"),tr("Число состояний и проклятий","States and curses"),tr("Попадания в секунду · все умения","Hits per second · all skills")][mode];
    svg.querySelectorAll(".dm-dummy").forEach(node => {
      const id = node.dataset.id, p = targets.get(id), d = rows.find(v => v.id === id);
      if (!p) return;
      const x = X(p.x), y = Y(p.y), radius = dmRadius(p)*k;
      const value = mode === 5 ? (d?.hitsPerSecond || 0) : mode === 4 ? (d?.states.length || 0) + (d?.curses.length || 0) : r?.skills?.filter(s => s.dummies[id] > 0).length || 0;
      const power = mode === 1 ? (d?.dps || 0) / Math.max(1,r?.best || 0) : mode === 2 ? +(d?.dps > 0) : Math.min(1,value / (mode===5 ? Math.max(1,...rows.map(v=>v.hitsPerSecond)) : 4));
      const color = !mode ? DM_KIND_COLOR[p.kind] : !power ? "#485462" : mode === 2 ? "#50ddc9" : "hsl(" + (185 - 173 * power) + " 85% 58%)";
      node.setAttribute("fill", color);
      node.style.stroke = color;
      node.onpointerenter = node.onclick = () => highlight(id);
      marks.append(el("circle", { cx:x, cy:y, r:radius*.72, fill:"none", stroke:color, opacity:.7 }));
      if (mode >= 3 || mode === 1 && radius >= 24) marks.append(label(x, y+4, mode === 1 ? fmt(d?.dps || 0) : String(value), 11));
      else if (p.kind !== "normal") marks.append(el("path", { d:"M-7 -4L-4 4H4L7 -4L3 0L0 -6L-3 0Z", transform:"translate("+x+" "+y+")", fill:"#ffefbb" }));
      else marks.append(el("circle", {cx:x,cy:y,r:2.5,fill:color}));
    });
    const focus = dmDpsSkill() || skills.find(s=>sc.skills[s.id]?.on && s.kind==="damage");
    const aim = focus && sc.skills[focus.id];
    const angle = aim ? 90 + Math.atan2(aim.y-at.y,aim.x-at.x)*180/Math.PI : 90;
    marks.append(el("path", {d:"M0 -12L9 9L0 5L-9 9Z",fill:"#fff2c4",stroke:"#422711", transform:"translate("+X(at.x)+" "+Y(at.y)+") rotate("+angle+")"}));
  };
  paint();
  if (rows.length) highlight(rows.reduce((a,b) => a.dps >= b.dps ? a : b).id);
  const controls = h("div", {class:"dm-tools"},
    h("select", { "aria-label":tr("Режим поля","Field mode"), onchange:e=>{ DM.mode=+e.target.value; paint(); }},
      modes.map((name,i)=>h("option",{value:i,selected:i===DM.mode},name))),
    dmBtn(tr("Сетка","Grid"),()=>svg.classList.toggle("no-grid")),
    dmBtn(tr("Зоны","Zones"),()=>svg.classList.toggle("no-zones")),
    dmBtn("−",()=>zoom(1/1.3)), dmBtn("+",()=>zoom(1.3)),
    dmBtn("1:1",()=>{Object.assign(cam,{x:0,y:0,z:1}); view();}));
  const ready = !!r?.replay && rows.length > 0;
  return h("div",{class:"dm-arena"},dmDpsPicker(r), controls, legend, svg,
    ready ? h("div",{class:"dm-tools dm-summary"},h("b",{},(dmDpsSkill() ? dmEffectName(dmDpsSkill())+" · " : "")+fmt(r.total)+" DPS"),
      h("span",{},tr("С уроном ","Damaged ")+count+"/"+rows.length), h("span",{},tr("Пик на цели ","Peak target ")+fmt(r.best))) : null,
    info,
    ready ? dmPlayback(svg,fx,targets,skills,k,r) : null,
    ready && dmDpsSkill() ? h("b",{},tr("Сравнение · все умения","Comparison · all skills")) : null,
    ready ? dmCompare(DM.res,sc,at) : null);
}
function dmPlayback(svg,fx,targets,skills,k,r) {
  const { X,Y,el } = DM.fieldMap, tr = dmText;
  const raw = DM.res, focus = dmDpsSkill();
  const { frames,tick,warmup,sampled } = r.replay;
  const {bins,baseline} = focus ? r.replay.series?.[focus.id] ||
    {bins:r.replay.bins.map(()=>r.total),baseline:r.total} : r.replay;
  const events = (r.replay.events || []).filter(e=>!focus || e[1]===focus.id);
  const reasons = {mana:tr("Не хватает маны","Insufficient mana"),charges:tr("Ожидание зарядов","Waiting for charges"),
    recovery:tr("Откат или заданный интервал","Cooldown or configured interval"), reload:tr("Перезарядка","Reload")};
  const notes = [];
  for (const [id,wait] of Object.entries(r.replay.waits || {})) {
    if (focus && focus.id !== id) continue;
    const skill = DM.cat.find(s=>s.id===id);
    const parts = Object.entries(wait).map(([key,v])=>reasons[key]+" "+fmt(v,2)+" s");
    const casts = events.filter(e=>e[1]===id && e[2]==="cast").length;
    if (skill?.detonationSet && casts && DM.sc.skills[id]?.detonate!==false) {
      const blasts = events.filter(e=>e[1]===id && e[2]==="detonate").length;
      if (blasts<casts) parts.push(tr("Без детонации до конца расчёта","Undetonated at end")+" "+(casts-blasts)+"/"+casts);
    }
    if(parts.length) notes.push(h("div",{},h("b",{},skill ? dmEffectName(skill) : id)," · ",parts.join(" · ")));
  }
  for(const s of DM.cat) {
    if((!focus || focus.id===s.id) && s.triggered && dmIncluded(s) && DM.sc.skills[s.id]?.on &&
        !r.skills.some(x=>x.id===s.id && x.uses>0))
      notes.push(h("div",{class:"neg"},dmEffectName(s),tr(" · Нет срабатываний. Проверьте источник и частоту триггера."," · No activations. Check trigger source and rate.")));
  }
  const colors = new Map(skills.map((s,i)=>[s.id,DM_SKILL_COLORS[i%DM_SKILL_COLORS.length]]));
  const readout = h("b"), detail = h("span");
  let time=0, rate=1, running=false, last=0, handle, numbers=true;
  const slider = h("input",{type:"range",min:0,max:bins.length,step:"any","aria-label":tr("Время","Time"),oninput:e=>seek(+e.target.value)});
  const max = Math.max(1,...bins);
  const bars = bins.map((v,i)=>h("button",{title:i+"–"+(i+1)+" s · "+fmt(v)+" DPS",onclick:()=>seek(i),
    class:i<warmup?"early":"",style:"height:"+Math.max(4,v/max*100)+"%"}));
  function seek(t) {
    time=Math.max(0,Math.min(t,bins.length));
    slider.value=time;
    const sec=Math.min(bins.length-1,Math.floor(time));
    readout.textContent=time.toFixed(2)+" s";
    detail.textContent=fmt(bins[sec])+" DPS";
    bars.forEach((b,i)=>b.classList.toggle("current",i===sec));
    const index=Math.min(frames.length-1,Math.floor(time/tick));
    if(index<0){
      // Illustrate average use rates only. No fictional damage events.
      const rings=[];
      for(const row of r.skills){
        const p=DM.sc.skills[row.id], skill=skills.find(s=>s.id===row.id);
        if(!p || !skill || skill.projectile || !row.uses || !row.dps) continue;
        const phase=(time*row.uses)%1;
        rings.push(el("circle",{cx:X(p.x),cy:Y(p.y),r:k*(skill.radius || skill.radius2 || 1)*Math.sqrt(phase),
          stroke:colors.get(row.id),opacity:1-phase,fill:"none","stroke-width":2}));
      }
      fx.replaceChildren(...rings);
      return;
    }
    const f=frames[index], elems=[];
    svg.classList.add("replaying");
    for(const [x,y] of f.ice) elems.push(el("circle",{cx:X(x),cy:Y(y),r:3,class:"dm-crystal"}));
    for(const [x,y] of f.mirrors) elems.push(el("path",{d:"M0 -8L6 0L0 8L-6 0Z",fill:"#bceaff",transform:"translate("+X(x)+" "+Y(y)+")"}));
    for(const [sid,x,y,u,v] of f.paths) {
      if(focus && focus.id!==sid) continue;
      const color=colors.get(sid)||"#fff";
      elems.push(el("line",{x1:X(x),y1:Y(y),x2:X(u),y2:Y(v),stroke:color,"stroke-width":3}),
        el("circle",{cx:X(u),cy:Y(v),r:2.4,fill:"#fcffff",stroke:color}));
    }
    const hits=new Map();
    for(let i=index;i>=Math.max(0,index-7);i--){
      const age=index-i;
      for(const [x,y,rad,sid] of frames[i].bursts) if(!focus || focus.id===sid) elems.push(el("circle",{cx:X(x),cy:Y(y),r:rad*k*(age+1)/8,fill:"#78dbff20",stroke:"#afffff",opacity:1-age/8}));
      for(const [id,n,sid] of frames[i].hits) if(!focus || focus.id===sid) hits.set(id,(hits.get(id)||0)+n);
    }
    for(const [id,n] of hits){
      const p=targets.get(id);
      if(!p) continue;
      elems.push(el("circle",{cx:X(p.x),cy:Y(p.y),r:dmRadius(p)*k,fill:"#fff5bd55",stroke:"#fff8c4"}));
      if(numbers) elems.push(el("text",{x:X(p.x),y:Y(p.y)-dmRadius(p)*k-4,"font-size":11,"text-anchor":"middle"},fmt(n)));
    }
    fx.replaceChildren(...elems);
  }
  function stop(){
    running=false; cancelAnimationFrame(handle); play.textContent="▶";
  }
  function advance(now){
    if(!svg.isConnected || svg.classList.contains("dragging") || DM.res!==raw) return stop();
    seek(time+(now-last)*rate/1000); last=now;
    if(time>=bins.length) stop();
    else handle=requestAnimationFrame(advance);
  }
  const play=dmBtn("▶",()=>{
    if(running) return stop();
    if(time>=bins.length) seek(0);
    running=true; last=performance.now(); play.textContent="Ⅱ"; handle=requestAnimationFrame(advance);
  });
  const step = n=>{stop();seek(time+n*tick);};
  seek(0);
  svg.classList.remove("replaying"); fx.replaceChildren();
  const avg=n=>bins.slice(0,n).reduce((a,b)=>a+b,0)/n;
  const bosses=r.dummies.filter(d=>["boss","pinnacle","uber"].includes(d.kind));
  const target=h("select",{"aria-label":tr("Цель","Target"),onchange:()=>updateTime()},
    (bosses.length?bosses:r.dummies).map(d=>h("option",{value:d.id},t("dmKind_"+d.kind)+" #"+d.id+" · "+fmt(d.dps)+" DPS")));
  function updateTime() {
    const row=r.dummies.find(d=>String(d.id)===target.value);
    const value=hp.valueAsNumber;
    if(!(value>0) || !row){duration.textContent="—";return;}
    let left=value;
    if(r.dummies.length===1) for(let i=0;i<bins.length;i++){
      if(bins[i]>0 && left<=bins[i]) {
        duration.textContent="≈ "+fmt(i+left/bins[i],2)+" s";
        return;
      }
      left-=bins[i];
    }
    duration.textContent=row.dps>0 ? "≈ "+fmt((r.dummies.length===1?bins.length:0)+left/row.dps,2)+" s" : "—";
  }
  const hp=h("input",{type:"number",min:1,placeholder:"HP","aria-label":"HP",style:"width:110px",oninput:updateTime});
  const duration=h("b",{},"—");
  return h("div",{class:"dm-replay"},
    h("div",{class:"dm-tools"},h("b",{},tr("Урон по секундам · ","Damage per second · ")+(focus ? dmEffectName(focus) : tr("Все умения","All skills"))),readout,detail),
    h("div",{class:"dm-tools"},tr("Взрывной DPS за первые 3 с","Opening 3s DPS"),h("b",{},fmt(avg(3))),
      tr("Постоянный DPS за 10–20 с","Sustained DPS at 10–20s"),h("b",{},fmt(r.total))),
    h("div",{class:"dm-chart"},bars),slider,
    notes.length ? h("details",{open:true,class:"small"},h("summary",{},tr("Что ограничивает ротацию","Rotation limits")),
      h("div",{class:"muted"},tr("Ожидание за 20 с по каждому умению. В это время могут работать другие умения. Времена не суммируются.","Waits per skill over 20s. Other skills may act during waits. Times overlap.")),notes) : null,
    events.length ? h("details",{},h("summary",{},tr("Расчётная ротация по времени","Simulated rotation")),
      h("div",{class:"dm-events"},events.map(([step,id,kind,mana])=>{
        const skill=skills.find(s=>s.id===id);
        return h("button",{class:"ghost small",onclick:()=>{stop();seek(step*tick);}},
          fmt(step*tick,2)+"s · ",kind==="reload"?tr("Перезарядка · ","Reload · "):kind==="detonate"?tr("Взрыв · ","Explosion · "):"",trName(skill?.name||id),
          mana==null?"":" · "+mana+tr(" маны"," mana"));
      }))) : null,
    h("div",{class:"dm-tools"},dmBtn("↤",()=>{stop();seek(0);fx.replaceChildren();svg.classList.remove("replaying");}),
      dmBtn("−1t",()=>step(-1)),play,dmBtn("+1t",()=>step(1)),
      h("select",{"aria-label":tr("Скорость","Speed"),onchange:e=>rate=+e.target.value},[.25,.5,1,2,4].map(v=>h("option",{value:v,selected:v===1},v+"×"))),
      frames.length ? dmBtn(tr("Цифры","Numbers"),()=>{numbers=!numbers;seek(time);}) : null),
    frames.length ? h("div",{class:"dm-tools"},[1,3,10].map(n=>h("span",{},n+" s · ",h("b",{},fmt(avg(n))))), "10–20 s · "+fmt(r.total)+" DPS", "≈ 60 s · "+fmt((avg(20)+2*r.total)/3)+" DPS") : null,
    h("div",{class:"small muted"},tr("Первые 10 с — разгон. Эффекты без точного времени попаданий учтены как постоянный вклад","First 10s warm up. Effects without hit timestamps contribute a constant")+" "+fmt(baseline)+" DPS.",
      sampled?tr(" Показана часть эффектов."," Some effects omitted."):""),
    h("div",{class:"dm-tools"},tr("Время убийства","Time to kill"),target,hp,duration, h("span",{class:"muted"},r.dummies.length===1?tr("По шкале, затем по постоянному DPS","Timeline then sustained DPS"):tr("По постоянному DPS цели","Sustained DPS on target"))));
}

function dmCompare(r,sc,at) {
  const tr=dmText, output=h("div",{class:"dm-tools"}), buttons=h("div",{class:"dm-tools"});
  const root=h("div",{class:"dm-compare"},buttons,output);
  const compare=()=>{
    const a=DM.compare;
    if(!a) return;
    if (JSON.stringify([sc.dummies,sc.level]) !== JSON.stringify([a.sc.dummies,a.sc.level])) {
      history.replaceChildren(dmBtn(tr("Сравнить на целях A","Use targets from A"),()=>{
        sc.dummies=structuredClone(a.sc.dummies);sc.level=a.sc.level;dmChanged();
      }));
      return;
    }
    const delta=r.total-a.total;
    history.replaceChildren("A "+fmt(a.total)+" → B "+fmt(r.total)+" DPS",
      h("b",{class:delta>=0?"ok":"bad"},(delta>0?"+":"")+fmt(delta)+(a.total?" ("+(100*delta/a.total).toFixed(1)+"%)":"")),
      tr("Лучшая цель ","Best target ")+fmt(a.best)+" → "+fmt(r.best),
      dmBtn(tr("Вернуть A","Restore A"),()=>{DM.sc=structuredClone(a.sc);dmChanged();}));
  };
  const save=()=>{DM.compare={sc:structuredClone(sc),total:r.total,best:r.best};compare();};
  let active=false, cancelled=false;
  const history=h("div",{class:"dm-tools"});
  root.append(history);
  const choices = [{label:tr("Персонаж","Character"), point:at, apply:char=>({...sc,char})}];
  for(const skill of DM.cat){
    if (!dmIncluded(skill)) continue;
    const p=sc.skills[skill.id];
    if(!p?.on || skill.kind!=="damage") continue;
    choices.push({label:tr("Прицел · ","Aim · ")+trName(skill.name), point:p,
      apply:point=>({...sc,skills:{...sc.skills,[skill.id]:{...p,...point}}})});
  }
  if(sc.mirrorPlace==="fixed" && DM.cat.some(s=>s.kind==="mirror" && dmIncluded(s))) sc.mirrors.forEach((point,i)=>{
    choices.push({label:tr("Зеркало ","Mirror ")+(i+1),point,
      apply:pos=>({...sc,mirrors:sc.mirrors.map((v,j)=>i===j?pos:v)})});
  });
  const choose=h("select",{"aria-label":tr("Что переместить","Move"),style:"max-width:180px"},
    choices.map((choice,i)=>h("option",{value:i},choice.label)));
  const search=dmBtn(tr("Подобрать позицию","Find position"),async()=>{
    if(active){cancelled=true;return;}
    active=true; cancelled=false; choose.disabled=true;
    const token=DM.token;
    const valid=()=>active && !cancelled && root.isConnected && DM.token===token && DM.res===r;
    const start=search.textContent;
    search.textContent=tr("Остановить","Stop");
    const choice=choices[+choose.value], positions=[];
    for(const dist of [1,3]) for(let i=0;i<8;i++){
      const x=+(choice.point.x+dist*Math.cos(i*Math.PI/4)).toFixed(2);
      const y=+(choice.point.y+dist*Math.sin(i*Math.PI/4)).toFixed(2);
      if(choice!==choices[0] || sc.dummies.every(d=>Math.hypot(d.x-x,d.y-y)>dmRadius(d))) positions.push({x,y});
    }
    let best=r.total, pick=null;
    try{
      for(const [i,char] of positions.entries()){
        if(!valid()) return;
        output.textContent=tr("Проверка ","Checking ")+(i+1)+"/"+positions.length+" · "+fmt(best)+" DPS";
        const v=await api("/api/dummy/calc?preview=true&"+buildQuery(),{method:"POST",body:{scenario:choice.apply(char)}});
        if(v.total>best){best=v.total;pick=char;}
      }
      if(!valid()) return;
      output.replaceChildren(pick ? [pick.x,pick.y].join(", ")+" m · "+fmt(best)+" DPS (+"+fmt(best-r.total)+")" :
        tr("Среди проверенных позиций лучше нет.","No improvement among sampled positions."));
      if(pick) output.append(dmBtn(tr("Применить","Apply"),()=>{save();DM.sc=choice.apply(pick);dmChanged();}));
    }catch(e){if(valid()) output.textContent=e.message;}
    finally{if(cancelled){output.replaceChildren();compare();}active=false;choose.disabled=false;search.textContent=start;}
  });
  choose.onchange=()=>output.replaceChildren();
  buttons.append(dmBtn(tr("Запомнить A","Save A"),save),choose,search);
  compare();
  const missed=r.skills.filter(s=>s.uses>0 && !s.hit && DM.cat.some(c=>c.id===s.id && c.kind==="damage"));
  if(missed.length) root.append(h("div",{class:"bad small"},tr("Нет попаданий · ","No hits · ")+missed.map(s=>trName(s.name)).join(", ")));
  return root;
}
