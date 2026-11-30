"""Weekly fantasy hockey data sheet from the NHL's public feeds (research 24).

    .venv\\Scripts\\python.exe scripts\\hockey\\nhl_week.py 2026-11-30      # the Monday the fantasy week starts

Writes products/hockey/<monday>/data.md (the one-page sheet for the Monday picks) and data.json (for the video).
Sources: api-web.nhle.com (schedule) and api.nhle.com/stats (player stats). Facts only; never MoneyPuck (non-commercial).
"Likely on waivers" = outside the top 150 skaters and top 45 defensemen in points, this season and the two before (likely_rostered); rostered % isn't public, so the picks get checked against a real league.
"""
import json
import sys
import urllib.parse
import urllib.request
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SEASON = "20262027"
LIGHT = 7          # a night with 7 or fewer games is a light night: fewer teams play, so bench spots open up
RECENT_DAYS = 14
CATS = ["G", "A", "PPP", "SOG", "HIT", "BLK"]
POINTS = {"G": 2, "A": 1, "PPP": 0.5, "SOG": 0.1, "HIT": 0.1, "BLK": 0.5}   # our stated default scoring
UA = {"User-Agent": "Mozilla/5.0"}
SITE_PLAYERS = ROOT / "site" / "offnighthockey" / "public" / "data" / "players.json"


def site_model(f=POINTS):
    """{player id: (per-game value, out)} from the site's daily data, so the weekly sheets and Tonight Shorts never name a player
    who is out and rank streamers the way the site does. A Python copy of app.js perGamePoints and isOut: keep the two in step.
    Season rate steadied by his last season (like 20 games) or a typical regular at his position (like 10), recent form adds
    up to 30% with 6+ games, and one recent night counts at most 2.5x his usual."""
    if not SITE_PLAYERS.exists():
        print("  warning: no site players.json, weekly lists skip the injury check")
        return {}
    d = json.loads(SITE_PLAYERS.read_text(encoding="utf-8"))
    if (date.today() - date.fromisoformat(d["updated"][:10])).days > 2:
        print(f"  warning: site players.json is from {d['updated']}; injuries may be stale")
    ls_keys, g5_keys = ["G", "A", "PPP", "SHP", "SOG", "PM", "PIM", "HIT", "BLK"], ["G", "A", "PPP", "SHP", "SOG", "HIT", "BLK", "PM"]
    grp = lambda p: "D" if p["p"] == "D" else "F"
    base = {}
    for g in ("F", "D"):
        pool = [p for p in d["skaters"] if grp(p) == g and p["gp"] >= 10]
        base[g] = {k: (sorted((p["s"].get(k) or 0) / p["gp"] for p in pool) or [0])[len(pool) // 2] for k in ls_keys}

    def steady(p, k):
        own = p.get("ls") and p["ls"][0] >= 20
        rate, K = ((p["ls"][1 + ls_keys.index(k)] or 0) / p["ls"][0], 20) if own else (base[grp(p)][k], 10)
        return ((p["s"].get(k) or 0) + K * rate) / (p["gp"] + K)

    def value(p):
        rd = p.get("rgp") or 0
        w = 0.3 * min(rd, 6) / 6
        blend = lambda k: (1 - w) * steady(p, k) + w * (p["r"].get(k) or 0) / rd if p.get("r") and rd else steady(p, k)
        cap = max(2.5 * sum(v * steady(p, k) for k, v in f.items()), 3)
        excess = sum(x - cap for x in (sum(f.get(k, 0) * g[i] for i, k in enumerate(g5_keys)) for g in p.get("g5") or []) if x > cap) if rd else 0
        return sum(v * blend(k) for k, v in f.items()) - w * excess / max(rd, 1)

    out_list = {"Out", "Injured Reserve", "Suspension"}
    is_out = lambda p: (p.get("inj") or {}).get("s") in out_list or (
        p["p"] != "G" and p["gp"] >= 3 and d["teams"].get(p["t"], {}).get("g7", 0) >= 2 and not p.get("l7"))
    model = {p["id"]: (value(p), is_out(p)) for p in d["skaters"] if p["gp"]}
    model.update({g["id"]: (None, is_out(g)) for g in d["goalies"]})
    return model


def get(url, **params):
    if params:
        url += "?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=20) as r:
        return json.load(r)


def stats(kind, report, cayenne, sort, season=False, per_game=False):
    """All rows, paged 100 at a time (the feed's page cap). Date-range queries aggregate games per player;
    season queries come per player per team, which keeps teamAbbrevs; per_game gives one row per player per game."""
    rows, total = [], 1
    order = [{"property": sort, "direction": "DESC"}, {"property": "playerId", "direction": "ASC"}] + ([{"property": "gameId", "direction": "ASC"}] if per_game else [])
    while len(rows) < total:
        d = get(f"https://api.nhle.com/stats/rest/en/{kind}/{report}", isAggregate=str(not (season or per_game)).lower(),
                isGame=str(per_game or not season).lower(), start=len(rows), limit=100, sort=json.dumps(order), cayenneExp=cayenne)
        rows, total = rows + d["data"], d["total"]
        if not d["data"]:
            break
    assert len(rows) == total, f"{report}: got {len(rows)} of {total} rows"
    return rows


def by_player(rows):
    """Season rows come one per team for traded players: sum points, keep the last team listed (shortcut: may not be the current team)."""
    out = {}
    for p in rows:
        o = out.setdefault(p["playerId"], dict(p, points=0, gamesStarted=0))
        o.update({k: v for k, v in p.items() if k not in ("points", "gamesStarted")})
        o["points"] += p.get("points") or 0
        o["gamesStarted"] += p.get("gamesStarted") or 0
    return out


def likely_rostered(season):
    """Player ids never called waiver adds: the top 150 skaters and top 45 defensemen in points, this season or the two before
    (a star back from a lost year, or a defenseman with fewer points, is still on somebody's team)."""
    y, ids = int(SEASON[:4]), set()
    past = [by_player(stats("skater", "summary", f"seasonId={y - k}{y - k + 1} and gameTypeId=2", "points", season=True)) for k in (1, 2)]
    for rows in (season, *past):
        ranked = sorted(rows, key=lambda pid: -rows[pid]["points"])
        ids.update(ranked[:150] + [pid for pid in ranked if rows[pid]["positionCode"] == "D"][:45])
    return ids


def schedule(monday):
    days = get(f"https://api-web.nhle.com/v1/schedule/{monday}")["gameWeek"]
    games, light, names, per_day = {}, {}, {}, []
    for day in days:
        n = len(day["games"])
        per_day.append((day["date"], n))
        for g in day["games"]:
            for side in ("awayTeam", "homeTeam"):
                t = g[side]["abbrev"]
                names[t] = g[side].get("placeName", {}).get("default", t)
                games.setdefault(t, []).append(day["date"])
                light[t] = light.get(t, 0) + (n <= LIGHT)
    assert sum(len(v) for v in games.values()) == 2 * sum(n for _, n in per_day)    # every game has two teams
    return games, light, names, per_day


def mmss(sec):
    return f"{int(sec // 60)}:{int(sec % 60):02d}"


def build(monday):
    end = date.today() - timedelta(days=1)
    start = end - timedelta(days=RECENT_DAYS - 1)
    recent = f'gameTypeId=2 and gameDate>="{start}" and gameDate<="{end}"'
    season = f"seasonId={SEASON} and gameTypeId=2"
    games, light, names, per_day = schedule(monday)

    s_sum = by_player(stats("skater", "summary", season, "points", season=True))
    s_pp = {p["playerId"]: p for p in stats("skater", "powerplay", season, "ppTimeOnIce", season=True)}
    r_sum = {p["playerId"]: p for p in stats("skater", "summary", recent, "points")}
    r_pp = {p["playerId"]: p for p in stats("skater", "powerplay", recent, "ppTimeOnIce")}
    r_rt = {p["playerId"]: p for p in stats("skater", "realtime", recent, "hits")}
    goalies = by_player(stats("goalie", "summary", season, "gamesStarted", season=True)).values()
    by_team_goalie = {g["playerId"]: (g.get("teamAbbrevs") or "").split(",")[-1] for g in goalies}

    top = likely_rostered(s_sum)
    model = site_model()
    out = {pid for pid, (_, o) in model.items() if o}
    print(f"  site model: {len(model)} players, {len(out)} out (left off every list)")
    everyone = []
    for pid, r in r_sum.items():
        if pid not in s_sum or r["gamesPlayed"] < 4 or pid in out:
            continue
        team = (s_sum[pid].get("teamAbbrevs") or "").split(",")[-1]
        gp = r["gamesPlayed"]
        pp_now = r_pp.get(pid, {}).get("ppTimeOnIcePerGame") or 0
        pp_season = s_pp.get(pid, {}).get("ppTimeOnIcePerGame") or 0
        rt = r_rt.get(pid, {})
        cats = dict(G=r["goals"], A=r["assists"], PPP=r["ppPoints"], SOG=r["shots"], HIT=rt.get("hits") or 0,
                    BLK=rt.get("blockedShots") or 0, PIM=r["penaltyMinutes"] or 0)
        everyone.append(dict(val=(model.get(pid) or (None,))[0], name=r["skaterFullName"], team=team, pos=r["positionCode"], gp=gp, pts=r["points"], waiver=pid not in top,
                             ppg=r["points"] / gp, sog=r["shots"] / gp, pp_now=pp_now, pp_up=pp_now - pp_season,
                             bang=(cats["HIT"] + cats["BLK"]) / gp, cats=cats,
                             fp=sum(POINTS[k] * cats[k] for k in POINTS) / gp,
                             games=len(games.get(team, [])), light=light.get(team, 0)))
    rows = [p for p in everyone if p["waiver"]]

    def top_by(key, n=8):
        return sorted(rows, key=lambda x: -x[key])[:n]

    starters = []
    for g in goalies:
        team = (g.get("teamAbbrevs") or "").split(",")[-1]
        if g["gamesStarted"] >= 5 and len(games.get(team, [])) >= 4 and g["playerId"] not in out:
            starters.append(dict(name=g["goalieFullName"], team=team, gs=g["gamesStarted"], sv=g["savePct"] or 0,
                                 games=len(games[team]), light=light.get(team, 0)))
    data = dict(
        week=[per_day[0][0], per_day[-1][0]], window=[str(start), str(end)], per_day=per_day, names=names,
        plays=sorted([t, x] for t, ds in games.items() for x in ds),
        four=sorted(t for t, d in games.items() if len(d) >= 4), two=sorted(t for t, d in games.items() if len(d) <= 2),
        light_leaders=sorted(((t, n) for t, n in light.items() if n >= 2), key=lambda x: (-x[1], x[0])),
        pp_risers=top_by("pp_up"), hot=top_by("ppg"), shots=top_by("sog"), bangers=top_by("bang"),
        goalies=sorted(starters, key=lambda x: (-x["games"], -x["sv"]))[:8])
    r_g = [g for g in stats("goalie", "summary", recent, "wins") if (g.get("gamesStarted") or 0) >= 3 and g["playerId"] not in out]
    for g in r_g:
        g["team"] = (by_team_goalie.get(g["playerId"]) or "")
    data["leaders"] = {pool: dict(
        cats={k: [dict(name=p["name"], team=p["team"], v=p["cats"][k], gp=p["gp"], games=p["games"])
                  for p in sorted(ps, key=lambda p: (-p["cats"][k], p["gp"]))[:5]] for k in CATS},
        points=[dict(name=p["name"], team=p["team"], pos=p["pos"], v=round(p["fp"], 2), gp=p["gp"], games=p["games"])
                for p in sorted(ps, key=lambda p: -p["fp"])[:10]],
        bangers=[dict(name=p["name"], team=p["team"], pos=p["pos"], v=round(p["bang"], 1), gp=p["gp"], games=p["games"])
                 for p in sorted(ps, key=lambda p: -p["bang"])[:10]])
        for pool, ps in (("waiver", rows), ("all", everyone))}
    data["goalie_leaders"] = [dict(name=g["goalieFullName"], team=g["team"], sv=g["savePct"] or 0, gaa=g["goalsAgainstAverage"] or 0,
                                   w=g["wins"], gs=g["gamesStarted"], games=len(games.get(g["team"], [])))
                              for g in sorted(r_g, key=lambda g: -(g["savePct"] or 0))[:8]]
    data["points_rule"] = ", ".join(f"{k} {v:g}" for k, v in POINTS.items())
    # the two lightest nights get their own "Tonight" Short: who's playing, the best likely-available skaters and goalies on those teams
    data["tonight"] = []
    last_g = by_player(stats("goalie", "summary", f"seasonId={int(SEASON[:4]) - 1}{SEASON[:4]} and gameTypeId=2", "wins", season=True)).values()
    starred = {g["playerId"] for pool in (goalies, last_g) for g in sorted(pool, key=lambda g: -g["wins"])[:24]}   # on somebody's team, so not a streamer
    for day, n in sorted((x for x in per_day if x[1] <= LIGHT), key=lambda x: (x[1], x[0]))[:2]:
        teams = sorted(t for t, ds in games.items() if day in ds)
        est = lambda p: p["fp"] if p["val"] is None else p["val"]   # the site's per-game value, so the Short and the site agree
        sk = sorted((p for p in rows if p["team"] in teams), key=lambda p: -est(p))[:4]
        gl = sorted((g for g in goalies if (g.get("teamAbbrevs") or "").split(",")[-1] in teams and g["gamesStarted"] >= 10
                     and (g["savePct"] or 0) >= .9 and g["playerId"] not in out | starred), key=lambda g: -(g["savePct"] or 0))[:2]
        data["tonight"].append(dict(
            date=day, games=n, teams=teams,
            skaters=[dict(name=p["name"], team=p["team"], pos=p["pos"], fp=round(est(p), 2), pts=p["pts"], gp=p["gp"]) for p in sk],
            goalies=[dict(name=g["goalieFullName"], team=(g.get("teamAbbrevs") or "").split(",")[-1], sv=g["savePct"] or 0, gs=g["gamesStarted"]) for g in gl]))
    return data


def sheet(d):
    flag = lambda p: f" **{p['games']}G**" if p["games"] >= 4 else (" (2G)" if p["games"] <= 2 else "")
    days = ", ".join(f"{date.fromisoformat(x).strftime('%a')} {n}" for x, n in d["per_day"])
    out = [f"# Fantasy hockey data sheet: {d['week'][0]} to {d['week'][1]}", "",
           f"Recent form = last {RECENT_DAYS} days ({d['window'][0]} to {d['window'][1]}). Players listed are outside the top 150 (and top 45 defensemen) "
           "in points this season and the two before, so they're likely on waivers; check your league. **4G** = team plays 4 games this week.", "",
           "## Schedule", f"- Games per night: {days} (7 or fewer = light night)",
           f"- **4-game teams:** {', '.join(d['four'])}", f"- **2-game teams:** {', '.join(d['two']) or 'none'}",
           f"- **Most light-night games:** {', '.join(f'{t} {n}' for t, n in d['light_leaders'][:8])}", ""]
    sections = [("Power-play time rising (PP time per game, last 14 days, and the jump vs season)", "pp_risers",
                 lambda p: f"PP {mmss(p['pp_now'])}/gm (+{mmss(max(p['pp_up'], 0))}), {p['pts']} pts in {p['gp']} GP"),
                ("Hot hands (points per game, last 14 days)", "hot", lambda p: f"{p['pts']} pts in {p['gp']} GP, {p['sog']:.1f} SOG/gm"),
                ("Shot volume (shots per game, last 14 days)", "shots", lambda p: f"{p['sog']:.1f} SOG/gm, {p['pts']} pts"),
                ("Bangers (hits plus blocks per game, last 14 days)", "bangers", lambda p: f"{p['bang']:.1f} hits+blocks/gm, {p['pts']} pts")]
    for title, key, fmt in sections:
        out += [f"## {title}"] + [f"- {p['name']} ({p['team']} {p['pos']}){flag(p)}: {fmt(p)}" for p in d[key]] + [""]
    out += ["## Goalies on 4-game teams (5+ starts, by save %)"]
    out += [f"- {g['name']} ({g['team']}): {g['gs']} starts, {g['sv']:.3f} SV%, {g['light']} light-night games" for g in d["goalies"]]
    out += ["", "## Your picks (reply in chat or the Inbox)", "- 5 adds, one line each on why:", "- 2 drops:", "- 1 hot take:"]
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    monday = sys.argv[1]
    folder = ROOT / "products" / "hockey" / monday
    folder.mkdir(parents=True, exist_ok=True)
    d = build(monday)
    (folder / "data.json").write_text(json.dumps(d, indent=1), encoding="utf-8")
    (folder / "data.md").write_text(sheet(d), encoding="utf-8")
    print(f"wrote {folder / 'data.md'}; next: graphics.py {monday}, shorts.py {monday}")
