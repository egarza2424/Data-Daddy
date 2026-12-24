/* Approved editorial sit/caution recommendations only. Does not modify model rankings or projections. */
(() => {
  "use strict";
  const root = document.getElementById("sit-caution"), grid = document.getElementById("sitCautionGrid");
  if (!root || !grid) return;
  const buttons = Array.from(root.querySelectorAll("[data-sit-position]"));
  let payload, selected = "ALL";
  const el = (tag, cls, value) => { const n = document.createElement(tag); if(cls) n.className = cls; if(value != null) n.textContent = value; return n; };
  const pos = p => p === "DST" ? "D/ST" : p;
  const matches = p => selected === "ALL" || selected === p.position;
  function metric(parent,label,value,cls) {
    const node = el("div"), v = el("strong",cls,value);
    node.append(el("span","",label),v); parent.append(node);
  }
  function card(p, watch = false) {
    const featured = !watch && payload.featured.includes(p.name);
    const node = el("article","sleeper-card"+(featured?" sit-card-featured":""));
    const top = el("div","sleeper-card-top",pos(p.position)+" • "+(watch?"INJURY WATCH":featured?"TOP 5 SIT / CAUTION":"WEEK "+payload.week+" SIT / CAUTION"));
    if(watch) top.classList.add("sit-watch");
    const metrics = el("div","sleeper-metrics");
    metric(metrics,"DD RANK",p.dd == null ? "NR" + (p.dd_min_rank ? " (outside top "+(p.dd_min_rank-1)+")" : "") : pos(p.position)+p.dd);
    metric(metrics,"ESPN RANK",pos(p.position)+p.espn);
    if(!watch) {
      metric(metrics,"RANK GAP",p.gap_is_lower_bound ? p.gap+" or lower" : String(p.gap),"sit-gap");
      metric(metrics,"MATCHUP SCORE",p.matchup == null ? "Unavailable" : p.matchup+"/80");
      metric(metrics,p.position==="DST"?"PROJECTED POINTS":"PROJECTED PPR",p.ppr == null ? "Unavailable" : p.ppr.toFixed(2));
    } else metric(metrics,"ESPN INJURY STATUS",p.injury_status,"sit-watch");
    node.append(top,el("h3","",p.name),el("p","",p.team+" • "+p.opponent),metrics,el("p","sleeper-reason",p.reason)); return node;
  }
  function render() {
    if(!payload) return;
    grid.replaceChildren();
    const groups = [
      ["Ranked picks",payload.rankings.filter(p=>p.dd!=null && matches(p)),false],
      ["Unranked DD comparisons",payload.rankings.filter(p=>p.dd==null && matches(p)),false],
      ["Injury watch — separate from ranked picks",payload.injury_watch.filter(matches),true]
    ];
    for(const [title,rows,watch] of groups) {
      if(!rows.length) continue;
      grid.append(el("h3","sit-group",title+" ("+rows.length+")"));
      for(const p of rows) grid.append(card(p,watch));
    }
    if(!grid.children.length) grid.append(el("p","sleepers-loading","No approved Week "+payload.week+" sit / caution picks for this position."));
  }
  buttons.forEach(b=>b.addEventListener("click",()=>{selected=b.dataset.sitPosition; buttons.forEach(x=>{const active=x===b;x.classList.toggle("active",active);x.setAttribute("aria-pressed",String(active));});render();}));
  fetch("./data/2026-week16-editorial-sit-caution.json?v=20261224",{cache:"no-store"})
    .then(r=>{if(!r.ok)throw new Error("Data unavailable");return r.json();})
    .then(d=>{if(d.status!=="approved_pregame_editorial"||d.week!==16||!Array.isArray(d.rankings)||!Array.isArray(d.injury_watch)||!Array.isArray(d.featured)||d.rankings.some(p=>p.gap>-8))throw new Error("Unapproved or invalid data");payload=d;document.getElementById("sitCautionWeek").textContent="WEEK "+d.week;render();})
    .catch(()=>{grid.replaceChildren(el("p","sleepers-loading","Week 16 sit / caution recommendations are temporarily unavailable. Please refresh to try again."));});
})();
