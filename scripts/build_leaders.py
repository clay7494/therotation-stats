"""
Build site/leaders.json (stat leaders) and site/players.json (every player's
season line, used by the portal post generator) from data/player_stats.csv.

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
from collections import Counter
from names import canonical_names, display_name, name_key  # one player even when the feed changes her capitals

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
            "attackErrors": 0.0, "attackAttempts": 0.0, "positions": Counter(),
            "team_seo": r.get("team_seo", ""),
        })
        p["matches"] += 1
        p["sets"] += num(r["gamesPlayed"])
        for s, read in STATS.items():
            p[s] += read(r)
        p["attackErrors"] += num(r["attackErrors"])
        p["attackAttempts"] += num(r["attackAttempts"])
        if r["position"]:
            p["position"] = r["position"]
            p["positions"][r["position"]] += 1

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

    # Every named player's season line, for the portal post generator.
    canon = canonical_names(rows)
    num_out = lambda v: v if v % 1 else int(v)
    season = []
    for p in out_players:
        if not p["named"]:
            continue
        season.append({
            "name": canon.get((p["team_id"], name_key(p["name"]))) or display_name(p["team_id"], p["name"]),
            "team": p["team"], "team_id": p["team_id"], "seo": p["team_seo"],
            "num": p["number"],
            "pos": p["positions"].most_common(1)[0][0] if p["positions"] else "",
            "m": p["matches"], "sets": num_out(p["sets"]), "teamSets": num_out(p["team_sets"]),
            "q": p["qualified"],
            **{s: num_out(p[s]) for s in STATS},
            "ae": num_out(p["attackErrors"]), "ta": num_out(p["attackAttempts"]),
        })
    season.sort(key=lambda x: (x["team"], x["name"]))
    (SITE_DIR / "players.json").write_text(json.dumps({
        "generated": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "range": [dates[0], dates[-1]],
        "players": season,
    }, separators=(",", ":"), ensure_ascii=False))
    print(f"{len(season)} season lines -> site/players.json")


if __name__ == "__main__":
    main()
