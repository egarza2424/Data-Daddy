(function () {
  "use strict";
  const root = document.getElementById("weeklyPerformanceTracker");
  if (!root) return;
  const state = { category: "rankings", position: "ALL", week: null, reports: {} };
  const esc = value => String(value ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
  const number = value => Number(value);
  const parseCSV = source => {
    const rows = []; let row = [], cell = "", quoted = false;
    for (let i = 0; i < source.length; i++) {
      const c = source[i];
      if (c === '"' && quoted && source[i+1] === '"') { cell += '"'; i++; }
      else if (c === '"') quoted = !quoted;
      else if (c === "," && !quoted) { row.push(cell); cell = ""; }
      else if ((c === "\n" || c === "\r") && !quoted) {
        if (c === "\r" && source[i+1] === "\n") i++;
        row.push(cell); if (row.some(Boolean)) rows.push(row); row=[];cell="";
      } else cell += c;
    }
    row.push(cell); if (row.some(Boolean)) rows.push(row);
    const headers = rows.shift() || [];
    return rows.map(values => Object.fromEntries(headers.map((h,i)=>[h,values[i]||""])));
  };
  async function load(path) {
    const response = await fetch(path + "?t=" + Date.now(), {cache:"no-store"});
    if (!response.ok) throw new Error("Missing report: " + path);
    return parseCSV(await response.text());
  }
  const card = (title, detail, footer) => '<article class="tracker-result-card"><strong>'+esc(title)+'</strong><p>'+esc(detail)+'</p><p>'+esc(footer)+'</p></article>';
  function renderAccuracyChart(rows, week) {
    const chart = document.getElementById("trackerAccuracyChart");
    if (!chart) return;
    if (Number(week) === 7) {
      chart.removeAttribute("role");
      chart.innerHTML = '<p class="tracker-chart-week">Week 7 · QB/TE Top 24 · RB/WR Top 36</p>' +
        '<p>View confirmed AI Score vs. PPR top-position hits and average ranking error in the <a href="#model-explainer">AI Score vs. Projected PPR</a> section below. Results are provisional while unmatched players are reviewed.</p>';
      return;
    }
    const positions = ["QB", "RB", "WR", "TE"];
    const results = positions.map(position => {
      const cohort = rows.filter(r => r.position === position &&
        Number.isFinite(number(r.position_rank)) &&
        Number.isFinite(number(r.actual_ppr)) &&
        r.actual_ppr !== "");
      const cutoff = position === "RB" || position === "WR" ? 36 : 24;
      const sorted = [...cohort].sort((a,b) => number(b.actual_ppr) - number(a.actual_ppr));
      const actualTop = new Set((Number(week)===14?cohort.filter(r=>number(r.actual_position_rank)<=cutoff):sorted.slice(0,cutoff)).map(r => r.player_id));
      const predictedTop = [...cohort].sort((a,b) => number(a.position_rank) - number(b.position_rank)) .filter((r,i)=>Number(week)===14?number(r.position_rank)<=cutoff:i<cutoff);
      const hits = predictedTop.filter(r => actualTop.has(r.player_id)).length;
      const count = predictedTop.length;
      return {position, cutoff, hits, count, pct: count ? 100 * hits / count : null};
    });
    chart.setAttribute("aria-label", "Week " + week + " position-specific ranking overlap: " +
      results.map(r => r.position + " top-" + r.cutoff + " " + (r.pct===null ? "unavailable" : r.pct.toFixed(0)+" percent")).join(", "));
    chart.innerHTML = '<p class="tracker-chart-week">Week '+esc(week)+' · QB/TE top 24 · RB/WR top 36 · '+(state.preliminaryMatched?'preliminary matched-player audit':'completed postgame audit')+'</p>'+
      results.map(r => '<div class="tracker-chart-row"><span class="tracker-chart-label">'+r.position+' <small>Top '+r.cutoff+'</small></span>'+
        '<div class="tracker-chart-track"><div class="tracker-chart-fill" style="width:'+(r.pct??0).toFixed(1)+'%"></div></div>'+
        '<strong class="tracker-chart-value">'+(r.pct===null?'N/A':r.pct.toFixed(0)+'%')+'</strong>'+
        '<small class="tracker-chart-count">'+r.hits+'/'+r.count+'</small></div>').join("")+
      '<p class="tracker-chart-caption">Official AI ranking accuracy: top-24 QB/TE and top-36 RB/WR overlap uses the matched-player cohort only. For Week 14, published ranks and scoring-feed finish ranks are used; missing and unverified zero-point players are excluded. Higher is better.</p>';
  }
  function render() {
    const {category,position,week,reports}=state;
    root.querySelectorAll("[data-tracker-category]").forEach(b=>{
      b.disabled=b.dataset.trackerCategory===category;
      b.setAttribute("aria-pressed",String(b.disabled));
    });
    const positionSelect=root.querySelector("#trackerPosition");
    positionSelect.value=position;
    const note=root.querySelector("#trackerNote"), list=root.querySelector("#trackerCards");
    let items=[];
    if(week>=13 && (category==="sleepers" || !["rankings","misses"].includes(category))){
      const sleeper=category==="sleepers", rows=sleeper?reports.editorialSleepers:reports.editorialWaivers;
      if(rows){
        const minimum={QB:16,RB:10,WR:10,TE:8,DST:6};
        const picks=rows.filter(r=>position==="ALL"||r.position===position);
        const scored=picks.filter(r=>r.actual!==null);
        const hits=scored.filter(r=>r.actual>=minimum[r.position]&&(!sleeper||r.finish<r.espn)).sort((a,b)=>b.actual-a.actual);
        note.textContent="Week "+week+" · "+hits.length+" hits from "+scored.length+" matched recommendations. "+(sleeper?"Beat ESPN pregame rank and meet scoring minimum. ":"Meet scoring minimum. ")+"QB 16 · RB/WR 10 · TE 8 · D/ST 6. "+(picks.length-scored.length)+" unmatched or unavailable results excluded.";
        list.innerHTML=hits.map(r=>card(r.name+" · "+r.position,sleeper?"DATA DADDY #"+r.dd+" · ESPN #"+r.espn+" → actual #"+r.finish:"Overall waiver pick #"+r.rank+" · actual #"+r.finish,r.actual.toFixed(2)+" fantasy points")).join("")||"<p>No qualifying hits among available results.</p>";
        return;
      }
    }
    if (category==="rankings" || category==="misses" || category==="sleepers") {
      const all=reports.ranking || [];
      const filtered=all.filter(r=>position==="ALL"||r.position===position);
      // Rank comparisons use the same matched cohort for both predictions and outcomes.
      const enriched=filtered.map(r=>{
        const group=all.filter(x=>x.position===r.position);
        const predicted=week===14?number(r.position_rank):group.filter(x=>number(x.position_rank)<number(r.position_rank)).length+1;
        const actual=week===14?number(r.actual_position_rank):group.filter(x=>number(x.actual_ppr)>number(r.actual_ppr)).length+1;
        const projection=(reports.projections||[]).find(p=>p.player_id===r.player_id&&p.position===r.position);
        const projectedPpr=projection&&projection.projected_ppr!==""?number(projection.projected_ppr):null;
        return {...r,predicted,actual,delta:Math.abs(predicted-actual),projectedPpr,pprError:projectedPpr===null?null:number(r.actual_ppr)-projectedPpr};
      });
      if (category==="rankings") {
        items=enriched.filter(r=>r.predicted<=15&&r.actual<=15&&r.delta<=3&&number(r.actual_ppr)>=5)
          .sort((a,b)=>a.delta-b.delta||a.predicted-b.predicted).slice(0,12);
      } else if(category==="misses") {
        items=enriched.filter(r=>r.predicted<=30||r.actual<=30)
          .sort((a,b)=>b.delta-a.delta).slice(0,12);
      } else {
        // Sleeper candidates are not identifiable from the ranking-only report.
        const verified=(reports.sleepers||[]).filter(r=>Number(r.target_week)===week&&r.timing_status==="verified_pregame"&&r.result_status==="recorded_game"&&r.sleeper_hit==="True"&&(position==="ALL"||r.position===position));
        note.textContent="Week "+week+" · kickoff-verified frozen sleeper picks: actual PPR ≥ QB 16 / RB-WR 10 / TE 8, and at least 20% above frozen projected PPR. Sleeper Score is not projected PPR.";
        const allPicks=(reports.sleepers||[]).filter(r=>Number(r.target_week)===week&&r.timing_status==="verified_pregame"&&(position==="ALL"||r.position===position));
        if(week===12){note.textContent="Week 12 · No sleeper recommendations published.";list.innerHTML="<p>Not applicable.</p>";return;}
        const scored=allPicks.filter(r=>r.result_status==="recorded_game"&&r.actual_ppr!==""&&Number.isFinite(number(r.actual_ppr)));
        const pending=allPicks.length-scored.length;
        note.textContent="Sleeper picks are under-the-radar, high-risk/high-reward players with the upside to significantly swing a fantasy matchup—not simply safe projections. Week "+week+" results: "+verified.length+" verified hits from "+scored.length+" scored picks"+(pending?" · "+pending+" unmatched or unverified picks":"")+". Current retrospective hit test requires the position PPR threshold and 20% above frozen projected PPR; it does not measure under-the-radar status or breakout upside.";
        list.innerHTML=verified.sort((a,b)=>number(b.actual_ppr)-number(a.actual_ppr)).slice(0,12).map(r=>card(r.player_name+" · "+r.position,"Sleeper pick #"+r.rank+" · Sleeper Score "+r.sleeper_score,number(r.actual_ppr).toFixed(1)+" actual PPR · "+number(r.ppr_lift_pct).toFixed(1)+"% over projection"+(r.breakout_hit==="True"?" · Breakout":""))).join("")||(scored.length?'<p>No sleeper picks met both hit thresholds among the '+scored.length+' scored picks.'+(pending?' '+pending+' pick(s) remain unmatched or unverified.':'')+'</p>':'<p>No scored sleeper picks are available for this week; results remain unverified.</p>');
        return;
      }
      note.textContent="Week "+week+(state.preliminaryMatched?(week===12?" · PRELIMINARY: 288 matched; 110 unmatched; participation unverified.":(week>=13?" · PRELIMINARY: "+all.length+" matched nonzero scorers; missing and zero-point participation unverified.":" · PRELIMINARY: 249 matched; 95 unmatched.")):"")+(week===8?" · PROVISIONAL: 268 matched players; 86 unmatched pending participation/injury verification.":"")+" · matched-player cohort only. Week 14 uses published predicted ranks and scoring-feed finish ranks. This is ranking agreement, not PPR projection accuracy.";
      list.innerHTML=items.map(r=>card(r.player_name+" · "+r.position,
        "Predicted #"+r.predicted+" → actual #"+r.actual,
        number(r.actual_ppr).toFixed(1)+" actual PPR"+(r.projectedPpr===null?"": " vs "+r.projectedPpr.toFixed(1)+" projected ("+(r.pprError>=0?"+":"")+r.pprError.toFixed(1)+")")+" · "+r.delta+"-rank difference"+(category==="misses" && (reports.injuries||[]).some(i=>Number(i.week)===week && i.player_name===r.player_name && i.position===r.position && i.in_game_injury_verified==="True") ? " · Injured During Game" : ""))).join("")||"<p>No qualifying examples.</p>";
    } else {
      if(week===12){
        const picks=(reports.week12Waiver||[]).filter(r=>position==="ALL"||r.position===position);
        const matched=picks.filter(r=>r.actual_ppr!==null&&Number.isFinite(r.actual_ppr));
        const hits=matched.filter(r=>r.hit).sort((a,b)=>b.actual_ppr-a.actual_ppr);
        note.textContent=picks.length?"Week 12 · Preliminary waiver review: "+hits.length+"/"+matched.length+" matched recommendations met the PPR threshold"+(matched.length?" ("+(100*hits.length/matched.length).toFixed(1)+"%)":"")+". "+(picks.length-matched.length)+" unmatched excluded. Screenshot-recovered recommendations; kickoff timing, participation and scoring not independently verified.":"Week 12 waiver review unavailable.";
        list.innerHTML=hits.map(r=>card(r.name+" · "+r.position+" · HIT (preliminary)", "Positional waiver pick #"+r.rank, r.actual_ppr.toFixed(2)+" actual PPR · threshold "+r.threshold)).join("")||"<p>No qualifying preliminary waiver hits in this position.</p>";
        return;
      }
      const records=(reports.waiver||[]).filter(r=>Number(r.target_week)===week&&
        r.eligible_for_predictive_accuracy==="True"&&r.result_status==="recorded_game"&&
        r.actual_ppr!==""&&Number.isFinite(number(r.actual_ppr))&&
        (position==="ALL"||r.position===position));
      const minimum={QB:16,RB:10,WR:10,TE:8};
      const hits=records.filter(r=>number(r.actual_ppr)>=(minimum[r.position]??Infinity)).length;
      items=records.filter(r=>number(r.actual_ppr)>=(minimum[r.position]??Infinity)).sort((a,b)=>number(a.rank)-number(b.rank));
      note.textContent="Week "+week+" · "+hits+"/"+records.length+" verified waiver recommendations met the position PPR threshold (QB 16, RB/WR 10, TE 8). This is a threshold hit rate, not overall prediction accuracy. Unverified recommendations are excluded.";
      list.innerHTML=items.map(r=>{return card(r.name+" · "+r.position+" · HIT",
          "Waiver pick #"+r.rank+" · evidence score "+r.waiver_evidence_score,
          number(r.actual_ppr).toFixed(1)+" actual PPR · threshold "+minimum[r.position]);}).join("")||"<p>No kickoff-verified waiver outcomes published for this week.</p>";
    }
  }
  root.addEventListener("click",event=>{
    const button=event.target.closest("[data-tracker-category]");
    if(button){state.category=button.dataset.trackerCategory;render();}
  });
  root.querySelector("#trackerPosition").addEventListener("change",event=>{state.position=event.target.value;render();});
  async function initialize(){
    const status=root.querySelector("#trackerNote");
    try{
      // Latest completed model-validation report; missing future weeks are not displayed.
      let latest=null, ranking=null;
      for(let week=22;week>=1;week--){
        try { let result; try { result=await load("model-validation/2026-week"+week+"-validation.csv"); } catch(e) { result=await load("model-validation/2026-week"+week+"-provisional-validation.csv"); state.provisional=true; } if(result.length){latest=week;ranking=result;break;} }
        catch(e){if(week===11||week===12||week===13||week===14){try{const rows=await load("projection-model/validation/week"+week+"_preliminary_player_level.csv");if(rows.length){latest=week;ranking=rows;state.preliminaryMatched=true;state.provisional=false;break;}}catch(_){} }continue;}
      }
      if(state.provisional){
        state.week=latest;
        status.textContent="Week "+latest+" accuracy audit pending completion of tonight's game. Historical pregame predictions have been preserved; results will appear after the full-week review.";
        const chart=document.getElementById("trackerAccuracyChart");
        if(chart){
          chart.removeAttribute("role");
          chart.setAttribute("aria-label","Week "+latest+" accuracy pending final game results");
          chart.innerHTML='<div class="tracker-audit-pending"><strong>Week '+esc(latest)+' · Audit pending</strong><p>Ranking accuracy will be posted after the remaining games are final and the complete Week '+esc(latest)+' results are verified.</p></div>';
        }
        root.querySelector("#trackerCards").innerHTML="<p>Week "+latest+" player ranking results will be available after the final game and validation.</p>";
        root.querySelectorAll("[data-tracker-category]").forEach(b=>{b.disabled=true;b.setAttribute("aria-pressed","false");});
        root.querySelector("#trackerPosition").disabled=true;
        return;
      }
      if(state.provisional){
        status.textContent="Week "+latest+" preliminary audit suspended: prediction snapshot was not verified as frozen before kickoff.";
        const chart=document.getElementById("trackerAccuracyChart");
        if(chart)chart.textContent="Week "+latest+" accuracy withheld pending pregame snapshot verification. Postgame rankings cannot be scored as predictions.";
        root.querySelector("#trackerCards").innerHTML="<p>Week "+latest+" provisional ranking hits and misses are withheld until kickoff-safe snapshots are validated.</p>";
        return;
      }
      if(!latest) throw new Error("No completed ranking audit found.");
      state.week=latest;state.reports.ranking=ranking;
      if(latest===8){
        status.textContent="Week 8 provisional audit — 268 matched players; 86 unmatched players pending participation and injury verification.";
      }
      if(state.provisional){const label="PRELIMINARY — completed games only; Monday players excluded. ";root.querySelector("#trackerNote").setAttribute("data-audit-status",label);}
      try {state.reports.projections=state.preliminaryMatched?ranking:await load("projection-model/2026-week"+latest+"-ppr-pregame-frozen.csv");}catch(e){state.reports.projections=[];}
      try {state.reports.comparison=await load("model-validation/ai-vs-ppr-ranking-audit.csv");}catch(e){state.reports.comparison=[];}
      renderAccuracyChart(ranking, latest);

      try {state.reports.sleepers=await load("data/sleeper_validation/sleeper_prediction_audit.csv");}
      catch(e){state.reports.sleepers=[];}
      try {state.reports.waiver=await load("data/waiver_validation/waiver_prediction_audit.csv");}
      catch(e){state.reports.waiver=[];}
      if(latest===12){try{const response=await fetch("projection-model/validation/week12_waiver_screenshot_review.json?t="+Date.now(),{cache:"no-store"});if(!response.ok)throw Error("Missing waiver review");state.reports.week12Waiver=(await response.json()).rows;}catch(e){state.reports.week12Waiver=[];}}
      if(latest>=13){
        const json=async path=>{const r=await fetch(path+"?t="+Date.now(),{cache:"no-store"});if(!r.ok)throw Error(path);return r.json();};
        try{
          const actual=(await json("data/actual-ppr-2026.json")).players.filter(r=>Number(r.week)===latest);
          const norm=n=>String(n).toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g,"").replace(/[^a-z0-9]/g,"").replace(/(jr|sr|iii|ii)$/,"");
          const match=r=>{const x=actual.find(a=>norm(a.player_display_name)===norm(r.name)&&a.position===r.position);const value=x?.fantasy_points_ppr;return {...r,actual:value==null||(latest===14&&Number(value)===0)||!Number.isFinite(Number(value))?null:Number(value),finish:value==null?null:1+actual.filter(a=>a.position===r.position&&Number(a.fantasy_points_ppr)>Number(value)).length};};
          try{state.reports.editorialSleepers=(await json("data/2026-week"+latest+"-editorial-sleepers.json")).rankings.map(match);}catch(e){}
          try{const w=await json("data/waiver_snapshots/waiver_2026_week_"+String(latest).padStart(2,"0")+"_editorial_review.json");state.reports.editorialWaivers=w.players.map(r=>match({...r,rank:w.lists.overall.indexOf(r.name)+1}));}catch(e){}
        }catch(e){}
      }
      try {state.reports.injuries=await load("data/verified_in_game_injuries_2026.csv");}
      catch(e){state.reports.injuries=[];}
      render();
      if(state.provisional){const note=root.querySelector("#trackerNote");note.textContent="PRELIMINARY · Monday players excluded · "+note.textContent;}
    }catch(e){status.textContent="Weekly audit data is not available yet.";const chart=document.getElementById("trackerAccuracyChart");if(chart)chart.textContent="No completed weekly accuracy audit available yet.";root.querySelector("#trackerCards").innerHTML="";}
  }
  initialize();
})();