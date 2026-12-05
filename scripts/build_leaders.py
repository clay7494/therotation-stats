"""
Build site/leaders.json (stat leaders) from data/player_stats.csv.

Usage:
    python3 build_leaders.py            # after collect_ncaa_stats.py

Blocks follow the NCAA definition: solo blocks + 0.5 x block assists.

Players are grouped by team + name. A few box scores list players without a
name; those are grouped by team + jersey number and shown as "#12".

Per-set rankings only include players who played at least QUALIFY_SHARE of
their team's sets in the date range, so a player with one big match can't top
the list.
"""
import csv
import json
from collections import defaultdict
from datetime import datetime
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).parent))
from names import name_key  # one player even when the feed changes her capitals

DATA_DIR = Path("data")
SITE_DIR = Path("site")
# board key -> how to read it from a player_stats.csv row
STATS = {
    "kills": lambda r: num(r["kills"]),
    "assists": lambda r: num(r["assists"]),
    "digs": lambda r: num(r["digs"]),
    "blocks": lambda r: num(r["blockSolos"]) + 0.5 * num(r["blockAssists"]),
    "aces": lambda r: num(r["serviceAces"]),
}
QUALIFY_SHARE = 0.75
KEEP = 100  # rows per list


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def main():
    rows = list(csv.DictReader(open(DATA_DIR / "player_stats.csv", newline="")))
    teams = list(csv.DictReader(open(DATA_DIR / "team_totals.csv", newline="")))

    team_sets = defaultdict(float)
    team_matches = defaultdict(int)
    for t in teams:
        team_sets[t["team_id"]] += num(t["gamesPlayed"])
        team_matches[t["team_id"]] += 1

    players = {}
    for r in rows:
        name = r["player"].strip()
        key = (r["team_id"], name_key(name) if name else "#" + r["number"])
        p = players.setdefault(key, {
            "name": name or f"#{r['number']}",
            "named": bool(name),
            "number": r["number"],
            "position": r["position"],
            "team": r["team"],
            "team_id": r["team_id"],
            "matches": 0, "sets": 0.0, **{s: 0.0 for s in STATS},
        })
        p["matches"] += 1
        p["sets"] += num(r["gamesPlayed"])
        for s, read in STATS.items():
            p[s] += read(r)
        if r["position"]:
            p["position"] = r["position"]

    out_players = []
    for p in players.values():
        if p["sets"] <= 0:
            continue
        p["team_sets"] = team_sets[p["team_id"]]
        p["qualified"] = p["sets"] >= QUALIFY_SHARE * p["team_sets"]
        out_players.append(p)

    boards = {}
    for s in STATS:
        total = sorted(out_players, key=lambda p: (-p[s], p["sets"]))[:KEEP]
        per = sorted((p for p in out_players if p["qualified"]),
                     key=lambda p: (-p[s] / p["sets"], -p[s]))[:KEEP]
        pick = lambda p: {
            "name": p["name"], "named": p["named"], "num": p["number"],
            "pos": p["position"], "team": p["team"], "m": p["matches"],
            "sets": int(p["sets"]), "v": p[s] if p[s] % 1 else int(p[s]),
        }
        boards[s] = {"total": [pick(p) for p in total], "perSet": [pick(p) for p in per]}

    dates = sorted({r["date"] for r in rows})
    SITE_DIR.mkdir(exist_ok=True)
    (SITE_DIR / "leaders.json").write_text(json.dumps({
        "generated": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "range": [dates[0], dates[-1]],
        "matches": len({r["game_id"] for r in rows}),
        "players": len(out_players),
        "qualifyShare": QUALIFY_SHARE,
        "boards": boards,
    }, separators=(",", ":")))
    print(f"{len(out_players)} players, {dates[0]}..{dates[-1]} -> site/leaders.json")


if __name__ == "__main__":
    main()
