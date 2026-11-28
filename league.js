/* League Room: one public ESPN league, read straight from ESPN in the visitor's browser. Nothing is stored on our side.
   Team names only; ESPN's member list (people's names) is never requested. The math below is plain functions so node can test it. */
"use strict";

const LR_SIMS = 5000;
function lrRng(seed) {   // mulberry32: the same league on the same day gives the same odds on every reload
  let a = seed >>> 0;
  return () => { a = (a + 0x6D2B79F5) | 0; let t = Math.imul(a ^ (a >>> 15), 1 | a); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
}
const lrNormal = rng => Math.sqrt(-2 * Math.log(1 - rng())) * Math.cos(2 * Math.PI * rng());
function lrPhi(z) {   // normal CDF (Abramowitz-Stegun 26.2.17)
  const t = 1 / (1 + 0.2316419 * Math.abs(z)), d = 0.3989422804 * Math.exp(-z * z / 2);
  const p = d * t * (0.31938153 + t * (-0.356563782 + t * (1.781477937 + t * (-1.821255978 + t * 1.330274429))));
  return z > 0 ? 1 - p : p;
}
const lrMean = a => a.reduce((x, y) => x + y, 0) / a.length;

function lrRead(j) {   // ESPN's answer to the few numbers the page needs
  const sch = j.settings.scheduleSettings, last = sch.matchupPeriodCount, cur = j.status.currentMatchupPeriod;
  const games = j.schedule.filter(m => m.matchupPeriodId <= last && m.home && m.away && (m.playoffTierType || "NONE") === "NONE")
    .map(m => ({ wk: m.matchupPeriodId, h: m.home.teamId, a: m.away.teamId, hp: m.home.totalPointsLive ?? m.home.totalPoints ?? 0, ap: m.away.totalPointsLive ?? m.away.totalPoints ?? 0,
      done: ["HOME", "AWAY", "TIE"].includes(m.winner), days: Object.keys(m.home.pointsByScoringPeriod || {}).map(Number) }));
  const now = games.filter(g => g.wk === cur && !g.done), first = Math.min(...now.flatMap(g => g.days));
  // shortcut: a fantasy week is 7 days; the opening week and a double week at the All-Star break are off by their extra days
  const left = now.length && Number.isFinite(first) ? Math.max(0, Math.min(7, first + 7 - j.scoringPeriodId)) / 7 : 1;
  return { name: j.settings.name, type: j.settings.scoringSettings.scoringType, spots: sch.playoffTeamCount, divisions: (sch.divisions || []).length, cur, last, left, games,
    teams: j.teams.map(t => ({ id: t.id, name: (t.name || [t.location, t.nickname].filter(Boolean).join(" ") || t.abbrev || "Team " + t.id).trim(), adds: (t.transactionCounter || {}).acquisitions ?? null })) };
}

function lrCompute(L, sims = LR_SIMS) {
  const T = new Map(L.teams.map(t => [t.id, { ...t, wk: {}, w: 0, l: 0, t: 0, pf: 0, share: {}, ap: [0, 0, 0] }]));
  const played = L.games.filter(g => g.done), weeks = [...new Set(played.map(g => g.wk))].sort((a, b) => a - b);
  played.forEach(g => { const h = T.get(g.h), a = T.get(g.a); h.wk[g.wk] = g.hp; a.wk[g.wk] = g.ap; h.pf += g.hp; a.pf += g.ap;
    if (g.hp > g.ap) { h.w++; a.l++; } else if (g.hp < g.ap) { a.w++; h.l++; } else { h.t++; a.t++; } });
  // all-play: your score that week against every other team, not just the one you drew
  weeks.forEach(w => { const s = [...T.values()].filter(t => t.wk[w] != null);
    s.forEach(t => { const win = s.filter(o => o !== t && o.wk[w] < t.wk[w]).length, tie = s.filter(o => o !== t && o.wk[w] === t.wk[w]).length;
      t.ap[0] += win; t.ap[2] += tie; t.ap[1] += s.length - 1 - win - tie; t.share[w] = (win + tie / 2) / (s.length - 1); }); });
  const all = [...T.values()], n = weeks.length;
  all.forEach(t => { t.scores = weeks.map(w => t.wk[w]).filter(x => x != null); t.avg = t.scores.length ? lrMean(t.scores) : 0; t.exp = Object.values(t.share).reduce((a, b) => a + b, 0); t.luck = t.w + t.t / 2 - t.exp; });
  // steady small samples: how far a team's average is pulled to the league's depends on how much scores swing week to week
  const lg = n ? lrMean(all.map(t => t.avg)) : 0;
  const within = n > 1 ? lrMean(all.map(t => t.scores.reduce((s, x) => s + (x - t.avg) ** 2, 0) / Math.max(1, t.scores.length - 1))) : 0;
  const between = n > 1 ? Math.max(0, all.reduce((s, t) => s + (t.avg - lg) ** 2, 0) / Math.max(1, all.length - 1) - within / n) : 0;
  const K = between > 0 ? Math.min(12, Math.max(1, within / between)) : 12, sd = Math.sqrt(within) || 1;
  all.forEach(t => { t.rate = (t.avg * t.scores.length + lg * K) / (t.scores.length + K); });
  // this week, live: points so far plus the days left at each team's rate
  const live = L.games.filter(g => g.wk === L.cur && !g.done).map(g => { const h = T.get(g.h), a = T.get(g.a), gap = g.hp - g.ap + (h.rate - a.rate) * L.left;
    const p = L.left > 0 ? lrPhi(gap / (sd * Math.sqrt(2 * L.left))) : gap > 0 ? 1 : gap < 0 ? 0 : 0.5; return { ...g, p: n > 1 ? p : null }; });
  // rest of the season, played out thousands of times
  const todo = L.games.filter(g => !g.done), idx = new Map(all.map((t, i) => [t.id, i])), made = all.map(() => 0), top = all.map(() => 0), wins = all.map(() => 0);
  if (n > 1) {
    const rng = lrRng(all.reduce((s, t) => (s * 31 + t.id + Math.round(t.pf * 10)) | 0, L.cur * 7919));
    for (let k = 0; k < sims; k++) {
      const W = all.map(t => t.w + t.t / 2), P = all.map(t => t.pf);
      todo.forEach(g => { const i = idx.get(g.h), m = idx.get(g.a), f = g.wk === L.cur ? L.left : 1, s = sd * Math.sqrt(f), start = g.wk === L.cur;
        const x = (start ? g.hp : 0) + all[i].rate * f + s * lrNormal(rng), y = (start ? g.ap : 0) + all[m].rate * f + s * lrNormal(rng);
        P[i] += x; P[m] += y; if (x > y) W[i]++; else if (y > x) W[m]++; else { W[i] += 0.5; W[m] += 0.5; } });
      const order = all.map((_, i) => i).sort((a, b) => W[b] - W[a] || P[b] - P[a]);
      order.slice(0, L.spots).forEach(i => made[i]++); top[order[0]]++; W.forEach((w, i) => { wins[i] += w; });
    }
    all.forEach((t, i) => { t.odds = made[i] / sims; t.first = top[i] / sims; t.finish = wins[i] / sims; });
  }
  all.sort((a, b) => b.rate - a.rate || b.pf - a.pf);
  // last finished week's awards
  const lw = weeks[n - 1], G = played.filter(g => g.wk === lw).map(g => { const hi = g.hp >= g.ap; return { win: hi ? g.h : g.a, lose: hi ? g.a : g.h, wp: Math.max(g.hp, g.ap), lp: Math.min(g.hp, g.ap) }; });
  const by = (xs, f) => xs.slice().sort((a, b) => f(b) - f(a))[0], nm = id => T.get(id).name;
  const awards = [];
  if (G.length) {
    const best = by(G, g => g.wp), rob = by(G, g => g.lp), lucky = by(G, g => -g.wp), close = by(G, g => g.lp - g.wp), blow = by(G, g => g.wp - g.lp);
    const beaten = p => all.filter(t => t.wk[lw] != null && t.wk[lw] < p).length;
    awards.push(["Best week", nm(best.win), `${best.wp.toFixed(1)} points`], ["Robbed", nm(rob.lose), `${rob.lp.toFixed(1)} points and a loss. It beat ${beaten(rob.lp)} of the other ${all.length - 1} teams`],
      ["Got away with it", nm(lucky.win), `won with ${lucky.wp.toFixed(1)}, a score that beats ${beaten(lucky.wp)} of ${all.length - 1}`],
      ["Closest call", nm(close.win), `beat ${nm(close.lose)} by ${(close.wp - close.lp).toFixed(1)}`], ["Biggest beating", nm(blow.win), `beat ${nm(blow.lose)} by ${(blow.wp - blow.lp).toFixed(1)}`]);
  }
  return { teams: all, weeks, n, lg, sd, K, live, awards, lastWeek: lw };
}
if (typeof module !== "undefined") module.exports = { lrRead, lrCompute, lrPhi };

/* ---------- the page ---------- */
const lrURL = (lid, season) => `https://lm-api-reads.fantasy.espn.com/apis/v3/games/fhl/seasons/${season}/segments/0/leagues/${lid}?view=mMatchupScore&view=mTeam&view=mSettings&view=mStatus`;
const lrPct = p => p >= 0.995 ? "99%+" : p < 0.005 ? "under 1%" : Math.round(p * 100) + "%";
const lrSigned = x => (x > 0 ? "+" : x < 0 ? "-" : "") + Math.abs(x).toFixed(1);

async function leagueRoom() {
  const q = new URLSearchParams(location.search), saved = store.get("espn", null), form = $("#lr-form");
  form.addEventListener("submit", e => { e.preventDefault(); const L = parseLeagueLink($("#lr-url").value) || (/^\d{3,12}$/.test($("#lr-url").value.trim()) ? { lid: $("#lr-url").value.trim(), season: SEASON_ESPN } : null);
    if (!L) { lrSay("That link has no leagueId in it. Open your league on ESPN and copy the address."); return; } lrOpen(L.lid, L.season, true); });
  const lid = q.get("l"), season = q.get("s") || SEASON_ESPN;
  if (/^\d{3,12}$/.test(lid || "")) return lrOpen(lid, /^\d{4}$/.test(season) ? season : SEASON_ESPN, false);
  if (saved && !saved.private) return lrOpen(saved.lid, saved.season, true);
  if (saved && saved.private) lrSay("Your synced league is private, so this page can't read the other teams yet. If your commissioner turns on League Settings, Basic Settings, Make League Viewable to Public, paste the link here.");
}
function lrSay(msg) { $("#lr-msg").innerHTML = msg ? `<p class="alert">${esc(msg)}</p>` : ""; }
async function lrOpen(lid, season, push) {
  lrSay(""); $("#lr").innerHTML = `<p class="note">Reading the league from ESPN...</p>`;
  let j;
  try {
    const r = await fetch(lrURL(lid, season));
    if (r.status === 401 || r.status === 403) throw new Error("This league is private. The commissioner can open it to viewers in League Settings, Basic Settings, Make League Viewable to Public.");
    if (r.status === 404) throw new Error("ESPN has no hockey league with that number this season. Check the link.");
    if (!r.ok) throw new Error("ESPN didn't answer just now. Try again in a minute.");
    j = await r.json();
  } catch (err) { $("#lr").innerHTML = ""; lrSay(err instanceof TypeError ? "Couldn't reach ESPN. Check your connection and try again." : err.message); return; }
  if (!/H2H_POINTS/.test(j.settings.scoringSettings.scoringType)) { $("#lr").innerHTML = ""; lrSay("League Room reads head-to-head points leagues for now. Categories and roto come next."); return; }
  if (push) history.replaceState(null, "", `?l=${lid}${season === SEASON_ESPN ? "" : "&s=" + season}`);
  lrDraw(lrRead(j));
}
function lrDraw(L) {
  const R = lrCompute(L), N = id => esc(R.teams.find(t => t.id === id).name), me = store.get("espn", null), mine = me && String(me.lid) === new URLSearchParams(location.search).get("l") ? me.tid : null;
  document.title = `${L.name}: power rankings and playoff odds | Off-Night Hockey`;
  $("#lr-h1").textContent = L.name; $("#lr-lede").textContent = R.n ? `After ${R.n} finished week${R.n === 1 ? "" : "s"}. Week ${L.cur} of ${L.last} is on now.` : "No finished weeks yet. Come back Monday.";
  const lo = Math.min(...R.teams.flatMap(t => t.scores)), hi = Math.max(...R.teams.flatMap(t => t.scores));
  const maxLuck = Math.max(1, ...R.teams.map(t => Math.abs(t.luck)));
  const row = (t, i) => `<li class="lr-row${t.id === mine ? " mine" : ""}">
    <span class="lr-n led">${i + 1}</span>
    <span class="lr-name"><b>${esc(t.name)}</b><span class="meta">${t.w}-${t.l}${t.t ? "-" + t.t : ""}${t.adds != null ? `, ${t.adds} adds` : ""}</span></span>
    <span class="lr-spark"><span class="spark" role="img" aria-label="Weekly scores: ${t.scores.map(x => x.toFixed(0)).join(", ")}">${R.weeks.map(w => t.wk[w] == null ? "<i></i>" : `<i${t.share[w] === 1 ? ' class="hi"' : ""} style="height:${Math.round(4 + 22 * (t.wk[w] - lo) / Math.max(1, hi - lo))}px"></i>`).join("")}</span></span>
    <span class="lr-c"><em>Points a week</em><b>${t.rate.toFixed(1)}</b><span class="meta">${t.avg.toFixed(1)} so far, ${Math.min(...t.scores).toFixed(0)} to ${Math.max(...t.scores).toFixed(0)}</span></span>
    <span class="lr-c"><em>All-play</em><b>${t.ap[0]}-${t.ap[1]}${t.ap[2] ? "-" + t.ap[2] : ""}</b><span class="meta">worth ${t.exp.toFixed(1)} wins</span></span>
    <span class="lr-c"><em>Luck</em><b class="${t.luck < -0.5 ? "lr-bad" : ""}">${lrSigned(t.luck)}</b><span class="lr-luck" aria-hidden="true"><i class="${t.luck < 0 ? "neg" : ""}" style="width:${(50 * Math.abs(t.luck) / maxLuck).toFixed(0)}%"></i></span></span>
    <span class="lr-c"><em>Playoffs</em><b class="led">${t.odds == null ? "-" : lrPct(t.odds)}</b><span class="lr-bar" aria-hidden="true"><i style="width:${Math.round(100 * (t.odds || 0))}%"></i></span></span></li>`;
  const live = R.live.map(g => { const p = g.p; return `<div class="lr-game"><p><span>${N(g.h)}</span><b class="led">${g.hp.toFixed(1)}</b></p><p><span>${N(g.a)}</span><b class="led">${g.ap.toFixed(1)}</b></p>${p == null ? "" : `<span class="lr-bar" aria-hidden="true"><i style="width:${Math.round(100 * p)}%"></i></span><span class="meta">${N(p >= 0.5 ? g.h : g.a)} ${lrPct(Math.max(p, 1 - p))} to win</span>`}</div>`; }).join("");
  $("#lr").innerHTML = `${R.n < 2 ? "" : `
    <section class="panel"><div class="panel-head"><h2>Week ${R.lastWeek} awards</h2></div><div class="lr-awards">${R.awards.map(([k, who, why]) => `<div><em>${k}</em><b>${esc(who)}</b><span>${esc(why)}</span></div>`).join("")}</div></section>`}
    ${live ? `<section class="panel"><div class="panel-head"><h2>Week ${L.cur}, live</h2><span class="note">Straight from ESPN. Reload for the latest.</span></div><div class="lr-games">${live}</div></section>` : ""}
    ${R.n < 2 ? `<section class="panel"><p class="note">Rankings start after two finished weeks.</p></section>` : `
    <section class="panel"><div class="panel-head"><h2>Power rankings</h2><span class="lr-share"><button class="btn primary" type="button" id="lr-copy">Copy league link</button><button class="btn" type="button" id="lr-card">Save as image</button></span></div>
      <p class="note" id="lr-said" role="status"></p><ol class="lr-list">${R.teams.map(row).join("")}</ol></section>
    <details class="panel fold"><summary>How these numbers work</summary>
      <p><strong>Points a week</strong> is each team's average over ${R.n} finished weeks, pulled toward the league average of ${R.lg.toFixed(1)} as if every team had played ${R.K.toFixed(1)} more average weeks. Scores in this league swing about ${R.sd.toFixed(0)} points a week, so ${R.n} weeks is still a small sample. The bars show every week; a gold bar led the league that week.</p>
      <p><strong>All-play</strong> replays each week against all ${R.teams.length - 1} other teams, so a bad schedule can't hide a good team. <strong>Luck</strong> is real wins minus the wins that record is worth.</p>
      <p><strong>Playoffs</strong> plays out the rest of the regular season ${LR_SIMS.toLocaleString("en-US")} times from those weekly numbers and counts how often a team finishes in the top ${L.spots}, by wins and then points for. It doesn't know about injuries, trades or your lineup moves.${L.divisions > 1 ? " It also ignores division winners, so check your league's seeding rules." : ""}</p>
      <p>We read team names, scores and the schedule from ESPN in your browser. We don't save your league, and we never ask ESPN for anyone's name.</p></details>`}`;
  if (R.n < 2) return;
  const say = m => { $("#lr-said").textContent = m; };
  $("#lr-copy").onclick = async () => { try { await navigator.clipboard.writeText(location.href); say("Link copied. Paste it in the group chat; nobody needs an account."); } catch { say(location.href); } };
  $("#lr-card").onclick = () => lrCard(L, R).then(() => say("Image saved.")).catch(() => say("Your browser blocked the image."));
}
async function lrCard(L, R) {   // 1080x1350, the same arena black as the site
  await Promise.all(["900 64px", "800 34px", "700 26px"].map(f => document.fonts.load(`${f} "Big Shoulders Display"`)));
  const c = document.createElement("canvas"), x = c.getContext("2d"), H = '"Big Shoulders Display", sans-serif'; c.width = 1080; c.height = 1350;
  x.fillStyle = "#050608"; x.fillRect(0, 0, 1080, 1350);
  [210, 540, 870].forEach(cx => { const g = x.createRadialGradient(cx, -40, 10, cx, -40, 520); g.addColorStop(0, "rgba(220,235,255,.22)"); g.addColorStop(1, "rgba(220,235,255,0)"); x.fillStyle = g; x.fillRect(0, 0, 1080, 600); });
  const fit = (s, w) => { let t = s; while (t.length > 2 && x.measureText(t).width > w) t = t.slice(0, -1); return t === s ? s : t.trimEnd() + "..."; };
  x.fillStyle = "#f4f7fb"; const title = L.name.toUpperCase(); let px = 72; do { x.font = `900 ${px}px ${H}`; } while (x.measureText(title).width > 960 && (px -= 4) >= 40); x.fillText(fit(title, 960), 60, 130);
  x.fillStyle = "#8e98a8"; x.font = `700 30px ${H}`; x.fillText(`Power rankings after week ${R.lastWeek}`, 60, 180);
  x.textAlign = "right"; x.font = `700 24px ${H}`; x.fillText("ALL-PLAY", 720, 250); x.fillText("LUCK", 850, 250); x.fillText("PLAYOFFS", 1020, 250);
  const rows = R.teams.slice(0, 14), h = Math.min(96, 980 / rows.length);
  rows.forEach((t, i) => { const y = 250 + h * (i + 0.72);
    x.strokeStyle = "#1f242c"; x.beginPath(); x.moveTo(60, 250 + h * i + 16); x.lineTo(1020, 250 + h * i + 16); x.stroke();
    x.textAlign = "left"; x.fillStyle = "#ffb400"; x.font = `900 44px ${H}`; x.fillText(String(i + 1), 60, y);
    x.fillStyle = "#f4f7fb"; x.font = `800 38px ${H}`; x.fillText(fit(t.name, 440), 124, y);
    x.textAlign = "right"; x.fillStyle = "#c9d2de"; x.font = `700 34px ${H}`; x.fillText(`${t.ap[0]}-${t.ap[1]}`, 720, y);
    x.fillStyle = t.luck < -0.5 ? "#ff3b3b" : "#c9d2de"; x.fillText(lrSigned(t.luck), 850, y);
    x.fillStyle = "#ffb400"; x.font = `900 40px ${H}`; x.fillText(lrPct(t.odds), 1020, y); });
  x.textAlign = "left"; x.fillStyle = "#bfe3ff"; x.font = `800 30px ${H}`; x.fillText("offnighthockey.github.io/league.html", 60, 1300);
  x.textAlign = "right"; x.fillStyle = "#8e98a8"; x.font = `700 24px ${H}`; x.fillText("Free. No account.", 1020, 1300);
  const a = document.createElement("a"); a.href = c.toDataURL("image/png"); a.download = "league-room.png"; a.click();
}
if (typeof document !== "undefined") document.addEventListener("DOMContentLoaded", () => leagueRoom().catch(err => lrSay("Something broke on our side (" + err.message + "). Try reloading.")));
