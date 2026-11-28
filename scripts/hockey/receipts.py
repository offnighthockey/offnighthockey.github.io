"""Off-Night Hockey Receipts (research 28): every call we make in public, graded after the games. Misses stay up.

    .venv\\Scripts\\python.exe scripts\\hockey\\receipts.py log 2026-11-30   # log the week's public calls (Sunday run; safe to rerun)
    .venv\\Scripts\\python.exe scripts\\hockey\\receipts.py grade             # grade calls whose games are over (daily run)
    .venv\\Scripts\\python.exe scripts\\hockey\\receipts.py test              # self-check of the grading rule, no network

Calls logged:
- Waiver wire: the top 5 in points leagues on waiver-wire.html, for that Monday-to-Sunday week.
- Tonight Shorts: the streamers named in each light-night Short we actually posted (products/hockey/<monday>/posted.md).
- Our picks: the weekly adds and drops (products/hockey/<monday>/picks.json), for that week.
Grading uses the site's stated default scoring (nhl_week.POINTS). The bar is the average NHL skater over the same days,
per game played: an add beats it (hit), lands within 15% under it (close) or falls short (miss); 0 games is "didn't play"
and counts as a miss. A drop is a hit when the dropped player stays under the bar.
Canonical file: products/hockey/receipts.json. Published copy: site/offnighthockey/public/data/receipts.json.
"""
import json
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from nhl_week import POINTS  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
CANON = ROOT / "products" / "hockey" / "receipts.json"
PUBLIC = ROOT / "site" / "offnighthockey" / "public" / "data" / "receipts.json"
CLOSE = 0.85
SK = {"G": "goals", "A": "assists", "PPP": "ppPoints", "SOG": "shots"}
RT = {"HIT": "hits", "BLK": "blockedShots"}


def load():
    return json.loads(CANON.read_text(encoding="utf-8")) if CANON.exists() else {"calls": []}


def save(r):
    r["calls"].sort(key=lambda c: (c["from"], c["source"], c["name"]))
    r["updated"] = str(date.today())
    r["rule"] = ", ".join(f"{k} {v:g}" for k, v in POINTS.items())
    text = json.dumps(r, indent=1, ensure_ascii=False)
    CANON.write_text(text, encoding="utf-8")
    PUBLIC.write_text(json.dumps(r, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")


def ids():
    """name + team -> NHL player id, from the site's player file (the weekly data has names only)."""
    p = json.loads((PUBLIC.parent / "players.json").read_text(encoding="utf-8"))
    return {(s["n"], s["t"]): s["id"] for s in p["skaters"]}


def call(kind, source, x, start, end, per_game, basis, ix, why=""):
    teams = [t for (n, t) in ix if n == x["name"]]
    team = x.get("team") or (teams[0] if len(teams) == 1 else "")   # picks.json names a team only when two players share the name
    return {"key": f"{start}|{source}|{x['name']}", "kind": kind, "source": source, "name": x["name"], "team": team,
            "pos": x.get("pos", ""), "id": ix.get((x["name"], team)), "from": start, "to": end,
            "said": per_game, "basis": basis, "why": why, "result": None}


def log(monday):
    folder = ROOT / "products" / "hockey" / monday
    d = json.loads((folder / "data.json").read_text(encoding="utf-8"))
    ix, sunday = ids(), str(date.fromisoformat(monday) + timedelta(days=6))
    posted = (folder / "posted.md").read_text(encoding="utf-8") if (folder / "posted.md").exists() else ""
    new = [call("add", "Waiver wire", x, monday, sunday, x["v"], f"{x['gp']} games in the last 14 days", ix) for x in d["leaders"]["waiver"]["points"][:5]]
    for night in d.get("tonight", []):
        if f"short-tonight-{night['date']}" in posted:
            new += [call("add", "Tonight Short", x, night["date"], night["date"], x["fp"], f"{x['gp']} games in the last 14 days", ix) for x in night["skaters"]]
    if (folder / "picks.json").exists():
        pk = json.loads((folder / "picks.json").read_text(encoding="utf-8"))
        for kind, xs in (("add", pk.get("adds", [])), ("drop", pk.get("drops", []))):
            start = max(monday, str(date.today()))   # picks go out Tuesday: Monday's games don't count for or against them
            new += [call(kind, "Our picks", x, start, sunday, None, "", ix, x.get("why", "")) for x in xs]
    r, today = load(), str(date.today())
    # calls whose games have started never change; this week's not-yet-started calls are replaced by the latest build
    calls = [c for c in r["calls"] if not (monday <= c["from"] <= sunday and c["from"] > today)]
    have = {c["key"] for c in calls}
    added = [n for n in new if n["key"] not in have]
    r["calls"] = calls + added
    missing = [c["name"] for c in added if not c["id"]]
    save(r)
    print(f"  logged {len(added)} calls for the week of {monday}" + (f"; no player id for {', '.join(missing)}" if missing else ""))


def fantasy(row):
    return sum(POINTS[k] * (row.get(k) or 0) for k in POINTS)


def window_stats(start, end):
    """Per player: games and the scoring categories over [start, end], plus the bar (average skater points per game)."""
    from nhl_week import stats
    cay = f'gameTypeId=2 and gameDate>="{start}" and gameDate<="{end}"'
    rt = {r["playerId"]: r for r in stats("skater", "realtime", cay, "hits")}
    out = {}
    for s in stats("skater", "summary", cay, "points"):
        r = rt.get(s["playerId"], {})
        out[s["playerId"]] = {"gp": s.get("gamesPlayed") or 0, **{k: s.get(v) or 0 for k, v in SK.items()}, **{k: r.get(v) or 0 for k, v in RT.items()}}
    gp = sum(p["gp"] for p in out.values())
    return out, (sum(fantasy(p) for p in out.values()) / gp if gp else 0)


def verdict(kind, gp, per_game, bar):
    if kind == "drop":
        return "hit" if gp == 0 or per_game < bar else "miss"
    if gp == 0:
        return "dnp"
    return "hit" if per_game >= bar else "close" if per_game >= bar * CLOSE else "miss"


def grade():
    r, today = load(), str(date.today())
    todo = [c for c in r["calls"] if c["result"] is None and c["to"] < today and c["id"]]
    cache = {}
    for c in todo:
        span = (c["from"], c["to"])
        if span not in cache:
            cache[span] = window_stats(*span)
        players, bar = cache[span]
        p = players.get(c["id"], {"gp": 0, **{k: 0 for k in POINTS}})
        fp = fantasy(p)
        pg = fp / p["gp"] if p["gp"] else 0
        c["result"] = {"gp": p["gp"], "fp": round(fp, 1), "per_game": round(pg, 2), "bar": round(bar, 2),
                       "line": {k: p[k] for k in POINTS}, "verdict": verdict(c["kind"], p["gp"], pg, bar)}
    save(r)
    open_ = sum(c["result"] is None for c in r["calls"])
    print(f"  graded {len(todo)} calls; {open_} still open")


def test():
    assert verdict("add", 3, 1.6, 1.4) == "hit"
    assert verdict("add", 3, 1.3, 1.4) == "close"          # within 15% under the bar
    assert verdict("add", 3, 1.0, 1.4) == "miss"
    assert verdict("add", 0, 0, 1.4) == "dnp"
    assert verdict("drop", 2, 0.9, 1.4) == "hit" and verdict("drop", 2, 2.0, 1.4) == "miss"
    assert abs(fantasy({"G": 1, "A": 2, "PPP": 1, "SOG": 5, "HIT": 2, "BLK": 1}) - (2 + 2 + 0.5 + 0.5 + 0.2 + 0.5)) < 1e-9
    print("  receipts self-check ok")


if __name__ == "__main__":
    {"log": lambda: (log(sys.argv[2]), grade()), "grade": grade, "test": test}[sys.argv[1]]()
