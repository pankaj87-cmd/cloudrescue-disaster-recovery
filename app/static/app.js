"use strict";
const $ = id => document.getElementById(id);
const esc = value => String(value ?? "—").replace(/[&<>"']/g, ch => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[ch]));
const title = value => value ? value[0].toUpperCase() + value.slice(1) : "—";
const fmt = value => value ? new Date(value).toLocaleString([], {month:"short",day:"numeric",hour:"2-digit",minute:"2-digit",second:"2-digit"}) : "—";
const seconds = value => value == null ? "—" : (value < 1 ? Math.round(value*1000)+" ms" : Math.round(value*10)/10+" s");
let current = null, busy = false, toastTimer;

async function api(path, body) {
  const response = await fetch("/api/" + path, body === undefined ? {} : {
    method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body)
  });
  if (!response.ok) {
    let result;
    try { result = await response.json(); } catch (_) {}
    throw new Error(typeof result?.detail === "string" ? result.detail : "Request failed (" + response.status + ").");
  }
  return response.json();
}
function toast(message, error=false) {
  $("toast").textContent=message; $("toast").className="toast"+(error?" error":""); $("toast").hidden=false;
  clearTimeout(toastTimer); toastTimer=setTimeout(()=>$("toast").hidden=true,4500);
}
function controls() {
  if (!current) return;
  const primary = current.regions.find(r=>r.id==="primary");
  const secondary = current.regions.find(r=>r.id==="secondary");
  $("fail-primary").disabled=busy||!primary.healthy;
  $("fail-secondary").disabled=busy||!secondary.healthy;
  $("restore-secondary").disabled=busy||secondary.healthy;
  $("emergency").hidden=current.regions.some(r=>r.healthy)||!current.backups.length;
  $("emergency-restore").disabled=busy;
  $("restore-primary").disabled=busy||primary.healthy;
  $("failback").disabled=busy||!primary.healthy||current.active==="primary"||!current.available;
  $("replicate").disabled=busy||!current.regions.every(r=>r.healthy);
  $("create-backup").disabled=busy||!current.available;
  $("record-form").querySelector("button").disabled=busy||!current.available;
  document.querySelectorAll("[data-restore]").forEach(b=>b.disabled=busy);
}
function render(state) {
  current=state;
  const allHealthy=state.regions.every(r=>r.healthy);
  $("service-status").className="status-pill"+(!state.available?" danger":!allHealthy?" warning":"");
  $("service-status").innerHTML="<i></i>"+(!state.available?"Service unavailable":allHealthy?"All regions operational":"Recovery mode");
  $("active-region").textContent=state.available?title(state.active):"Unavailable";
  $("active-sub").textContent=state.available?"Serving application traffic":"No healthy active region";
  $("active-sub").className="metric-detail "+(allHealthy?"good":"");
  const last=state.incidents[0];
  $("rto-value").textContent=seconds(last?.recovery_time_seconds);
  $("rto-sub").textContent=last ? (last.recovery_time_seconds<=state.rto_target_seconds?"Within":"Exceeded")+" "+state.rto_target_seconds+" s RTO target":"Target RTO: "+state.rto_target_seconds+" s";
  $("rto-sub").className="metric-detail "+(last?(last.recovery_time_seconds<=state.rto_target_seconds?"good":"bad"):"");
  $("rpo-value").textContent=seconds(state.replication_age_seconds);
  $("rpo-sub").textContent="Target RPO: "+state.rpo_target_seconds+" s (proxy)";
  $("rpo-sub").className="metric-detail "+(state.replication_age_seconds<=state.rpo_target_seconds?"good":"bad");
  $("backup-count").textContent=state.backup_count;
  $("last-backup").textContent="Last: "+fmt(state.last_backup);
  $("route-label").textContent=state.available?"Routing to "+title(state.active):"No available destination";
  $("connector").className="connection "+(state.available?state.active:"");
  for (const region of state.regions) {
    const el=$("region-"+region.id);
    el.className="region"+(!region.healthy?" offline":region.active?" active":"");
    el.querySelector(".tag").textContent=!region.healthy?"OFFLINE":region.active?"ACTIVE":"STANDBY";
    el.querySelector(".region-records").textContent=(region.records??"—")+" records";
    el.querySelector(".region-health").textContent=region.healthy?"● Healthy":"● Unavailable";
  }
  $("backups-body").innerHTML=state.backups.slice(0,10).map(b=>`<tr><td><strong>${esc(b.id.slice(0,9))}</strong><small>${esc(fmt(b.created_at))} · ${esc(title(b.region))}</small></td><td>${esc(b.records)}</td><td><div class="action-inline"><button class="btn btn-outline btn-mini" data-restore="${esc(b.id)}">Test restore</button><a class="btn btn-outline btn-mini" href="/api/backups/${encodeURIComponent(b.id)}/download" aria-label="Download snapshot ${esc(b.id)}">↓</a></div></td></tr>`).join("")||'<tr><td colspan="3">No snapshots.</td></tr>';
  const drill=state.last_drill;
  $("drill-summary").innerHTML=drill?`<strong>✓ Restore validated</strong><span>${esc(drill.records)} records restored in ${esc(seconds(drill.duration_seconds))}. SHA-256 verified; active data untouched.</span>`:'<strong>Restore validation</strong><span>No restore drill yet. Choose a snapshot to test recovery in an isolated database.</span>';
  $("events-list").innerHTML=state.events.slice(0,14).map(e=>`<div class="event"><div class="event-icon ${esc(e.level)}">${e.level==="success"?"✓":e.level==="danger"?"!":e.level==="warning"?"!":"·"}</div><div><strong>${esc(e.message)}</strong><small>${esc(fmt(e.time))} · ${esc(e.kind)}</small></div></div>`).join("")||"<p>No events yet.</p>";
  const incidentRows=state.incidents.map(i=>`<tr><td>${esc(fmt(i.started_at))}</td><td>${esc(title(i.source))} → ${esc(title(i.destination))}</td><td>${esc(seconds(i.recovery_time_seconds))}</td><td>${esc(seconds(i.replication_age_seconds))}</td><td>${i.recovery_time_seconds<=state.rto_target_seconds?"✓ Met":"Exceeded"}</td></tr>`);
  if(state.incident)incidentRows.unshift(`<tr><td>${esc(fmt(state.incident.started_at))}</td><td>${esc(title(state.incident.source))} → pending</td><td>Open</td><td>${esc(seconds(state.incident.replication_age_seconds))}</td><td>Pending</td></tr>`);
  $("incident-body").innerHTML=incidentRows.join("")||'<tr><td colspan="5">No incidents recorded.</td></tr>';
  controls();
}
async function refresh() {
  try {
    const state=await api("status");
    render(state);
    if (!state.available) {
      $("records-body").innerHTML='<tr><td colspan="3">Service offline. Recover a region to read records.</td></tr>';return;
    }
    const records=await api("records");
    if(current.active!==state.active)return;
    $("records-body").innerHTML=records.map(r=>`<tr><td>${esc(r.title)}</td><td>${esc(fmt(r.created_at))}</td><td>${esc(title(state.active))}</td></tr>`).join("")||'<tr><td colspan="3">No records.</td></tr>';
  } catch (error) { $("service-status").className="status-pill danger";$("service-status").textContent="Connection unavailable";console.error(error); }
}
async function action(path, body, message) {
  if(busy)return false;
  busy=true;controls();
  try { await api(path,body); await refresh(); toast(message); return true; }
  catch(error){toast(error.message,true); return false;}
  finally {busy=false;controls();}
}
$("create-backup").addEventListener("click",()=>action("backups",{},"Database snapshot saved and verified."));
$("replicate").addEventListener("click",()=>action("replicate",{},"Standby replica synchronized."));
$("fail-primary").addEventListener("click",()=>action("regions/primary/health",{healthy:false},"Primary failure simulated. Check the active region."));
$("fail-secondary").addEventListener("click",()=>action("regions/secondary/health",{healthy:false},"Recovery region failure simulated."));
$("restore-secondary").addEventListener("click",()=>action("regions/secondary/health",{healthy:true},"Recovery region brought online."));
$("emergency-restore").addEventListener("click",()=>{
  if(!current?.backups.length)return;
  if(window.confirm("Restore the latest snapshot into the offline primary database? Unbacked-up data in that database will be replaced.")){
    action("backups/"+encodeURIComponent(current.backups[0].id)+"/recover",{region:"primary"},"Emergency recovery complete.");
  }
});
$("restore-primary").addEventListener("click",()=>action("regions/primary/health",{healthy:true},"Primary region recovered and refreshed."));
$("failback").addEventListener("click",()=>action("failback",{},"Traffic safely switched to the primary region."));
$("backups-body").addEventListener("click",event=>{const target=event.target.closest("[data-restore]");if(target)action("backups/"+encodeURIComponent(target.dataset.restore)+"/restore",{},"Isolated restore completed and integrity verified.");});
$("record-form").addEventListener("submit",async event=>{event.preventDefault();const input=$("record-title");if(await action("records",{title:input.value},"Record saved to the active region."))input.value="";});
document.querySelectorAll(".nav-link").forEach(a=>a.addEventListener("click",()=>{document.querySelectorAll(".nav-link").forEach(link=>link.classList.remove("selected"));a.classList.add("selected");}));
refresh();setInterval(()=>{if(!busy)refresh();},3000);
