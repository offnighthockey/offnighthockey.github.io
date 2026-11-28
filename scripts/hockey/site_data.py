"""Data files for the Off-Night Hockey website (research 25), from the NHL's public feeds.

    .venv\\Scripts\\python.exe scripts\\hockey\\site_data.py 2026-11-30      # the Monday of the current fantasy week
Writes site/offnighthockey/public/data/: players.json (season and last-14-day counting stats per skater and goalie,
team games left), week.json (this week's grid and leaders, from products/hockey/<monday>/data.json), standings.json.
The browser does all scoring, so any league's custom weights work. Facts only; never MoneyPuck (non-commercial).
"""
import json
import re
import sys
import time
import unicodedata
import urllib.request
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from nhl_week import RECENT_DAYS, SEASON, UA, get, stats  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "site" / "offnighthockey" / "public" / "data"
SK = {"G": "goals", "A": "assists", "PPP": "ppPoints", "SHP": "shPoints", "SOG": "shots", "PM": "plusMinus", "PIM": "penaltyMinutes"}
RT = {"HIT": "hits", "BLK": "blockedShots"}
GO = {"W": "wins", "L": "losses", "OTL": "otLosses", "GA": "goalsAgainst", "SV": "saves", "SA": "shotsAgainst", "SO": "shutouts"}


def merge(rows, keys, extra=()):
    """Season rows come once per team for traded players: sum counting stats, keep the last team and GP total."""
    out = {}
    for r in rows:
        p = out.setdefault(r["playerId"], {"gp": 0, "gs": 0, "toi": 0, **{k: 0 for k in keys}})
        for k, f in keys.items():
            p[k] += r.get(f) or 0
        p["gp"] += r.get("gamesPlayed") or 0
        p["gs"] += r.get("gamesStarted") or 0
        p["toi"] += (r.get("timeOnIcePerGame") or 0) * (r.get("gamesPlayed") or 0)
        p["name"] = r.get("skaterFullName") or r.get("goalieFullName")
        p["pos"] = r.get("positionCode", "G")
        p["team"] = (r.get("teamAbbrevs") or "").split(",")[-1] or p.get("team", "")
        for e in extra:
            p[e] = r.get(e)
    return out


INJ_URL = "https://site.api.espn.com/apis/site/v2/sports/hockey/nhl/injuries"
ESPN_ABBR = {"LA": "LAK", "NJ": "NJD", "SJ": "SJS", "TB": "TBL"}
norm = lambda s: "".join(c for c in unicodedata.normalize("NFKD", s.lower()) if c.isalnum())


def injuries():
    """The league injury list, checked once a day (ESPN's public NHL feed; the NHL publishes none).
    Facts only: status, body part, expected return. None of ESPN's written notes are kept."""
    out = {}
    for t in get(INJ_URL)["injuries"]:
        for e in t["injuries"]:
            a, d = e["athlete"], e.get("details") or {}
            team = (a.get("team") or {}).get("abbreviation", "")
            out[(norm(a["displayName"]), ESPN_ABBR.get(team, team))] = {"s": e.get("status", ""), "type": d.get("type", ""), "ret": (d.get("returnDate") or "")[:10]}
    return out


def team_rosters(teams):
    """Each club's NHL roster and its system (prospects: signed or drafted, not on the NHL roster: AHL, junior, college,
    Europe; the feed doesn't say which league). Lines come from df_lines; without them the site builds depth from ice time."""
    name = lambda p: f"{p['firstName']['default']} {p['lastName']['default']}"
    out = {}
    for t in sorted(teams):
        r, pr = get(f"https://api-web.nhle.com/v1/roster/{t}/current"), get(f"https://api-web.nhle.com/v1/prospects/{t}")
        grp = ("forwards", "defensemen", "goalies")
        out[t] = {"roster": [[p["id"], name(p), p["positionCode"], p.get("sweaterNumber")] for g in grp for p in r.get(g, [])],
                  "system": [[p["id"], name(p), p["positionCode"], int(p["birthDate"][:4]) if p.get("birthDate") else None] for g in grp for p in pr.get(g, [])]}
    return out


DF = "https://www.dailyfaceoff.com/teams/{}/line-combinations"
DF_ABBR = {"LA": "LAK", "MON": "MTL", "NAS": "NSH", "NJ": "NJD", "SJ": "SJS", "TB": "TBL", "VEG": "VGK", "WAS": "WSH"}
DF_SLOT = {"lw": "L", "c": "C", "rw": "R", "ld": "D", "rd": "D"}


def df_page(slug):
    req = urllib.request.Request(DF.format(slug), headers={"User-Agent": "line-combinations-reader/1.0"})   # honest client name, not a browser's; if they refuse it, the ice-time fallback stands
    with urllib.request.urlopen(req, timeout=20) as r:
        html = r.read().decode("utf-8")
    m = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', html, re.S)
    return json.loads(m.group(1))["props"]["pageProps"]


def df_lines(rosters, people):
    """Projected lines from Daily Faceoff's team pages (2026-11-25: they update daily and beat our ice-time guess).
    Who plays where only: no headshots, logos, contracts or news. One pass a day, a second apart; their robots.txt allows
    these pages (it blocks /api/ and /cms/). The site credits and links them. A team that fails keeps the ice-time fallback."""
    names = [norm(p["n"]) for p in people]
    league = {norm(p["n"]): p["id"] for p in people if names.count(norm(p["n"])) == 1}
    first = df_page("new-york-rangers")
    slugs = {DF_ABBR.get(t["shortName"], t["shortName"]): t["slug"] for t in first["sortedTeams"]}
    got = 0
    for t, slug in sorted(slugs.items()):
        if t not in rosters:
            continue
        try:
            if slug != "new-york-rangers":
                time.sleep(1)
            c = (first if slug == "new-york-rangers" else df_page(slug))["combinations"]
        except Exception as err:
            print(f"  warning: no Daily Faceoff lines for {t} ({err})")
            continue
        club = rosters[t]["roster"] + rosters[t]["system"]
        ids = {norm(p[1]): p[0] for p in club}

        def pid(name, num):   # full name; else last name on this club ("Gabriel" vs "Gabe"), the sweater number breaking ties; else a unique league-wide name (traded)
            if norm(name) in ids:
                return ids[norm(name)]
            same = [p for p in club if norm(p[1].split()[-1]) == norm(name.split()[-1])]
            same = same if len(same) == 1 else [p for p in same if p in rosters[t]["roster"] and p[3] == num]   # system rows hold birth years, not numbers
            return same[0][0] if len(same) == 1 else league.get(norm(name))
        grp = {}
        for p in c["players"]:
            grp.setdefault(p["groupIdentifier"], []).append([pid(p["name"], p.get("jerseyNumber")), p["name"], DF_SLOT.get(p["positionIdentifier"], ""), p.get("jerseyNumber")])
        fwd = [sorted(grp.get(f"f{i}", []), key=lambda x: "LCR".find(x[2])) for i in (1, 2, 3, 4)]
        if sum(len(x) for x in fwd) < 9:   # an open slot or two is real (a game-time call); fewer means the page changed
            print(f"  warning: Daily Faceoff lines for {t} are incomplete, keeping the ice-time lines")
            continue
        rosters[t]["lines"] = {"at": (c.get("updatedAt") or "")[:10], "url": DF.format(slug), "f": fwd,
                               "d": [grp.get(f"d{i}", []) for i in (1, 2, 3)], "g": grp.get("g", []), "pp1": grp.get("pp1", []), "pp2": grp.get("pp2", [])}
        got += 1
    print(f"  Daily Faceoff lines: {got} of {len(rosters)} teams")


def add_lines(rosters, people, fetch=True):
    """Today's lines where we can read them. A team without them keeps its last ones for a week, which beats guessing from ice time.
    Daily Faceoff refuses GitHub's servers (403, 2026-11-28), so the scheduled run passes --no-lines and daily.py adds them from home."""
    old = json.loads((OUT / "teams.json").read_text(encoding="utf-8"))["teams"] if (OUT / "teams.json").exists() else {}
    if fetch:
        try:
            df_lines(rosters, people)
        except Exception as err:   # their site being down must never stop the daily refresh
            print(f"  warning: Daily Faceoff lines unavailable ({err})")
    for t, v in rosters.items():
        last = (old.get(t) or {}).get("lines")
        if "lines" not in v and last and last["at"] >= str(date.today() - timedelta(days=7)):
            v["lines"] = last


def team_games(teams, today):
    """Games left and played per team, plus the whole regular season as [date, away, home] (one row per game), from each club's schedule."""
    out, season = {}, {}
    for t in sorted(teams):
        games = [g for g in get(f"https://api-web.nhle.com/v1/club-schedule-season/{t}/{SEASON}")["games"] if g["gameType"] == 2]
        out[t] = {"left": sum(g["gameDate"] >= str(today) for g in games), "played": sum(g["gameDate"] < str(today) for g in games), "total": len(games)}
        season.update({g["id"]: [g["gameDate"], g["awayTeam"]["abbrev"], g["homeTeam"]["abbrev"]] for g in games})
    return out, sorted(season.values())


G5 = ("goals", "assists", "ppPoints", "shPoints", "shots", "hits", "blockedShots", "plusMinus")   # app.js G5_KEYS: G A PPP SHP SOG HIT BLK PM


def game_logs(start, end):
    """Each skater's last 5 games, newest first, so the site can show game-to-game spread, not just an average."""
    cay = f'gameTypeId=2 and gameDate>="{start}" and gameDate<="{end}"'
    real = {(r["playerId"], r["gameId"]): r for r in stats("skater", "realtime", cay, "hits", per_game=True)}
    logs = {}
    for r in stats("skater", "summary", cay, "points", per_game=True):
        rr = {**r, **real.get((r["playerId"], r["gameId"]), {})}
        logs.setdefault(r["playerId"], []).append((r["gameDate"], [rr.get(k) or 0 for k in G5]))
    return {pid: [g for _, g in sorted(v, reverse=True)[:5]] for pid, v in logs.items()}


def build(monday):
    today = date.today()
    end = today - timedelta(days=1)
    start = end - timedelta(days=RECENT_DAYS - 1)
    season = f"seasonId={SEASON} and gameTypeId=2"
    recent = f'gameTypeId=2 and gameDate>="{start}" and gameDate<="{end}"'
    start7 = end - timedelta(days=6)   # "out lately": his team played in the last 7 days and he didn't (injury, suspension or scratch)
    l7 = merge(stats("skater", "summary", f'gameTypeId=2 and gameDate>="{start7}" and gameDate<="{end}"', "points"), {})
    g5 = game_logs(end - timedelta(days=12), end)
    last = f"seasonId={int(SEASON[:4]) - 1}{SEASON[:4]} and gameTypeId=2"   # last season: each player's own baseline
    ls_sk = merge(stats("skater", "summary", last, "points", season=True), SK)
    ls_rt = merge(stats("skater", "realtime", last, "hits", season=True), RT)
    ls_go = merge(stats("goalie", "summary", last, "gamesStarted", season=True), GO)
    s_sk = merge(stats("skater", "summary", season, "points", season=True), SK)
    s_rt = merge(stats("skater", "realtime", season, "hits", season=True), RT)
    s_pp = {r["playerId"]: r.get("ppTimeOnIcePerGame") or 0 for r in stats("skater", "powerplay", season, "ppTimeOnIce", season=True)}
    r_sk = merge(stats("skater", "summary", recent, "points"), SK)
    r_rt = merge(stats("skater", "realtime", recent, "hits"), RT)
    s_go = merge(stats("goalie", "summary", season, "gamesStarted", season=True), GO)
    r_go = merge(stats("goalie", "summary", recent, "wins"), GO)
    teams, games = team_games({p["team"] for p in s_sk.values() if p["team"]}, today)
    for t, g in teams.items():
        g["g7"] = sum(str(start7) <= d <= str(end) and t in (a, h) for d, a, h in games)
    skaters = []
    for pid, p in s_sk.items():
        if p["gp"] < 1 or p["team"] not in teams:
            continue
        rt, r, rr = s_rt.get(pid, {}), r_sk.get(pid), r_rt.get(pid, {})
        skaters.append({"id": pid, "n": p["name"], "t": p["team"], "p": p["pos"], "gp": p["gp"],
                        "toi": round(p["toi"] / p["gp"]), "pp": round(s_pp.get(pid, 0)), "rt": round(r["toi"] / r["gp"]) if r and r["gp"] else 0,
                        "s": {**{k: p[k] for k in SK}, **{k: rt.get(k, 0) for k in RT}},
                        "rgp": r["gp"] if r else 0, "l7": l7[pid]["gp"] if pid in l7 else 0, "g5": g5.get(pid, []),
                        "ls": [ls_sk[pid]["gp"]] + [ls_sk[pid][k] for k in SK] + [ls_rt.get(pid, {}).get(k, 0) for k in RT] if pid in ls_sk else None,
                        "r": {**{k: r[k] for k in SK}, **{k: rr.get(k, 0) for k in RT}} if r else None})
    goalies = []
    for pid, g in s_go.items():
        if g["gp"] < 1 or g["team"] not in teams:
            continue
        r = r_go.get(pid)
        goalies.append({"id": pid, "n": g["name"], "t": g["team"], "p": "G", "gp": g["gp"], "gs": g["gs"],
                        "s": {k: g[k] for k in GO}, "rgs": r["gs"] if r else 0, "r": {k: r[k] for k in GO} if r else None,
                        "ls": [ls_go[pid]["gs"]] + [ls_go[pid][k] for k in GO] if pid in ls_go else None})
    try:
        inj = injuries()
    except Exception as err:   # the feed being down must never stop the daily refresh; the missing-games check still runs
        print(f"  warning: injury list unavailable ({err})")
        inj = {}
    hit = 0
    for p in skaters + goalies:
        i = inj.get((norm(p["n"]), p["t"]))
        if i:
            p["inj"] = i
            hit += 1
    print(f"  injury list: {len(inj)} players, {hit} matched to this season's players")
    return {"updated": str(today), "season": SEASON, "window": [str(start), str(end)], "teams": teams, "games": games,
            "skaters": sorted(skaters, key=lambda x: -x["gp"]), "goalies": sorted(goalies, key=lambda x: -x["gs"])}


def today_games():
    """Tonight's slate for the site's Tonight panel (refreshed by the daily run)."""
    day = date.today()
    week = get(f"https://api-web.nhle.com/v1/schedule/{day}")["gameWeek"]
    games = next((d["games"] for d in week if d["date"] == str(day)), [])
    teams = sorted({g[s]["abbrev"] for g in games for s in ("awayTeam", "homeTeam")})
    return {"date": str(day), "games": len(games), "teams": teams}


def standings():
    rows = get("https://api-web.nhle.com/v1/standings/now")["standings"]
    keep = ("teamAbbrev", "teamName", "placeName", "gamesPlayed", "wins", "losses", "otLosses", "points", "goalDifferential",
            "divisionName", "conferenceName", "streakCode", "streakCount")
    clean = lambda v: v.get("default") if isinstance(v, dict) else v
    return {"updated": str(date.today()), "rows": [{k: clean(r.get(k)) for k in keep} for r in rows]}


if __name__ == "__main__":
    monday = sys.argv[1]
    OUT.mkdir(parents=True, exist_ok=True)
    data = build(monday)
    assert len(data["teams"]) == 32 and all(t["total"] == 84 for t in data["teams"].values()), "expected 32 teams x 84 games"
    games = data.pop("games")
    assert len(games) == 32 * 84 // 2, f"{len(games)} games in the season schedule"
    (OUT / "schedule.json").write_text(json.dumps({"updated": data["updated"], "season": SEASON, "games": games}, separators=(",", ":")), encoding="utf-8")
    (OUT / "players.json").write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    rosters = team_rosters(data["teams"])
    assert len(rosters) == 32 and all(len(v["roster"]) >= 18 for v in rosters.values()), "every club should list a full roster"
    add_lines(rosters, data["skaters"] + data["goalies"], fetch="--no-lines" not in sys.argv)
    (OUT / "teams.json").write_text(json.dumps({"updated": data["updated"], "teams": rosters}, separators=(",", ":")), encoding="utf-8")
    week_file = ROOT / "products" / "hockey" / monday / "data.json"
    if week_file.exists():                            # the daily run keeps whatever week file Sunday's build wrote
        (OUT / "week.json").write_text(json.dumps(json.loads(week_file.read_text(encoding="utf-8")), separators=(",", ":")), encoding="utf-8")
    (OUT / "standings.json").write_text(json.dumps(standings(), separators=(",", ":")), encoding="utf-8")
    t = today_games()
    assert len(t["teams"]) == 2 * t["games"], "each game should list two teams"
    (OUT / "today.json").write_text(json.dumps(t, separators=(",", ":")), encoding="utf-8")
    print(f"wrote {OUT}: {len(data['skaters'])} skaters, {len(data['goalies'])} goalies, "
          f"{(OUT / 'players.json').stat().st_size / 1e3:.0f} KB")
