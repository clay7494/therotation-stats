"""
Build pro stat leaders from the rows the collectors write:
site/pro_leaders.json for LOVB Pro (collect_lovb_stats.py) and
site/mlv_leaders.json for Major League Volleyball (collect_mlv_stats.py).

Usage:
    python3 scripts/build_pro_leaders.py                       # LOVB, 2027 season
    python3 scripts/build_pro_leaders.py --season 2026
    python3 scripts/build_pro_leaders.py --league mlv          # MLV, 2027 season

The file has the same shape as leaders.json, so the Stats page reads both the
same way. Regular-season matches only, as in both leagues' own season totals
(playoffs and MLV's All-Star Match are left out).

Blocks are block points (VolleyStation's "blocks"); neither league splits
solo and assisted blocks the way the NCAA does.

Per-set rankings only include players who played at least QUALIFY_SHARE of
their team's sets, so a player with one big match can't top the list.
"""
import argparse
import csv
import json
from collections import defaultdict
from datetime import datetime
from pathlib import Path

LEAGUES = {
    "lovb": {"name": "LOVB Pro", "data": Path("data/lovb"), "out": "pro_leaders.json"},
    "mlv": {"name": "Major League Volleyball", "data": Path("data/mlv"), "out": "mlv_leaders.json"},
}
SITE_DIR = Path("site")
STATS = {
    "kills": "kills",
    "assists": "assists",
    "digs": "digs",
    "blocks": "blocks",
    "aces": "serviceAces",
}
QUALIFY_SHARE = 0.75
KEEP = 100  # rows per list


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def build(season, league="lovb"):
    folder = LEAGUES[league]["data"] / season
    rows = [r for r in csv.DictReader(open(folder / "player_stats.csv", newline=""))
            if r["stage"] == "regular"]
    matches = [m for m in csv.DictReader(open(folder / "matches.csv", newline=""))
               if m["stage"] == "regular"]

    team_sets = defaultdict(float)
    for m in matches:
        team_sets[m["host"]] += num(m["sets_played"])
        team_sets[m["guest"]] += num(m["sets_played"])

    players = {}
    for r in rows:
        # A player traded mid-season is listed once per team.
        p = players.setdefault((r["athlete_id"], r["team"]), {
            "name": " ".join(r["player"].split()), "position": r["position"], "team": r["team"],
            "matches": 0, "sets": 0.0, **{s: 0.0 for s in STATS},
        })
        p["matches"] += 1
        p["sets"] += num(r["sets"])
        for s, col in STATS.items():
            p[s] += num(r[col])

    out_players = []
    for p in players.values():
        if p["sets"] <= 0:
            continue
        p["qualified"] = p["sets"] >= QUALIFY_SHARE * team_sets[p["team"]]
        out_players.append(p)

    boards = {}
    for s in STATS:
        total = sorted(out_players, key=lambda p: (-p[s], p["sets"]))[:KEEP]
        per = sorted((p for p in out_players if p["qualified"]),
                     key=lambda p: (-p[s] / p["sets"], -p[s]))[:KEEP]
        pick = lambda p: {
            "name": p["name"], "named": True, "num": "", "pos": p["position"],
            "team": p["team"], "m": p["matches"], "sets": int(p["sets"]),
            "v": p[s] if p[s] % 1 else int(p[s]),
        }
        boards[s] = {"total": [pick(p) for p in total if p[s] > 0],
                     "perSet": [pick(p) for p in per if p[s] > 0]}

    dates = sorted(m["date"] for m in matches)
    return {
        "league": LEAGUES[league]["name"],
        "season": int(season),
        "generated": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "range": [dates[0], dates[-1]] if dates else [],
        "matches": len(matches),
        "players": len(out_players),
        "qualifyShare": QUALIFY_SHARE,
        "boards": boards,
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--league", default="lovb", choices=sorted(LEAGUES))
    ap.add_argument("--season", default="2027")
    ap.add_argument("--out", help="default site/pro_leaders.json (LOVB) or site/mlv_leaders.json (MLV)")
    args = ap.parse_args()
    out = Path(args.out or SITE_DIR / LEAGUES[args.league]["out"])
    data = build(args.season, args.league)
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(data, separators=(",", ":")))
    span = f"{data['range'][0]}..{data['range'][1]}" if data["range"] else "no matches yet"
    print(f"{data['league']} {args.season}: {data['matches']} matches, {data['players']} players, {span} -> {out}")


if __name__ == "__main__":
    main()
