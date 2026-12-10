"""
Build site/pro_leaders.json (LOVB Pro stat leaders) from the rows that
collect_lovb_stats.py writes.

Usage:
    python3 scripts/build_pro_leaders.py                  # 2027 season
    python3 scripts/build_pro_leaders.py --season 2026
    python3 scripts/build_pro_leaders.py --from-scores pro_scores_2026.json \
        --out pro_leaders_2026.json             # a finished season, from its box scores

The file has the same shape as leaders.json, so the Stats page reads both the
same way. Regular-season matches only, as in LOVB's own season totals.

Blocks are LOVB's block points (VolleyStation's "blocks"); LOVB doesn't split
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

DATA_DIR = Path("data/lovb")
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


def build(season):
    folder = DATA_DIR / season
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

    dates = sorted(m["date"] for m in matches)
    return {
        "league": "LOVB Pro",
        "season": int(season),
        "generated": datetime.now().strftime("%Y-%m-%d %H:%M"),
        **rank(players, team_sets, len(matches), dates),
    }


def rank(players, team_sets, n_matches, dates):
    """The ranked boards, shared by build() and build_from_scores()."""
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

    return {
        "range": [dates[0], dates[-1]] if dates else [],
        "matches": n_matches,
        "players": len(out_players),
        "qualifyShare": QUALIFY_SHARE,
        "boards": boards,
    }


def build_from_scores(scores):
    """Leaders from a pro_scores JSON (the box scores on the Scores page).

    Used for finished seasons, whose raw files aren't kept. The result has the
    same shape as build(), regular season only, plus "withPlayoffs": the same
    counts and boards with postseason matches added. Positions are blank
    except liberos, since the box scores only mark those. Golden sets aren't in
    the box scores, the same as LOVB's season totals.
    """
    keys = {"kills": "k", "assists": "a", "digs": "d", "blocks": "b", "aces": "sa"}

    def part(matches):
        team_sets = defaultdict(float)
        players = {}
        for m in matches:
            for side in ("host", "guest"):
                t = m["teams"][side]
                # The team played as many sets as its busiest player.
                team_sets[t["name"]] += max((num(p["sets"]) for p in t["players"]), default=0)
                for r in t["players"]:
                    p = players.setdefault((" ".join(r["name"].split()), t["name"]), {
                        "name": " ".join(r["name"].split()), "position": "", "team": t["name"],
                        "matches": 0, "sets": 0.0, **{s: 0.0 for s in STATS},
                    })
                    if r.get("pos"):
                        p["position"] = r["pos"]
                    if num(r["sets"]) <= 0:
                        continue
                    p["matches"] += 1
                    p["sets"] += num(r["sets"])
                    for s, k in keys.items():
                        p[s] += num(r.get(k))
        dates = sorted(m["date"] for m in matches)
        return rank(players, team_sets, len(matches), dates)

    regular = [m for m in scores["matches"] if m["stage"] == "regular"]
    out = {"league": "LOVB Pro", "season": int(scores["season"]),
           "generated": datetime.now().strftime("%Y-%m-%d %H:%M"),
           "stage": "regular", **part(regular)}
    out["withPlayoffs"] = part(scores["matches"])
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--season", default="2027")
    ap.add_argument("--from-scores", help="build from a pro_scores JSON instead of data/lovb")
    ap.add_argument("--out", default=str(SITE_DIR / "pro_leaders.json"))
    args = ap.parse_args()
    if args.from_scores:
        data = build_from_scores(json.load(open(args.from_scores)))
        args.season = data["season"]
    else:
        data = build(args.season)
    Path(args.out).parent.mkdir(exist_ok=True)
    Path(args.out).write_text(json.dumps(data, separators=(",", ":")))
    span = f"{data['range'][0]}..{data['range'][1]}" if data["range"] else "no matches yet"
    print(f"LOVB {args.season}: {data['matches']} matches, {data['players']} players, {span} -> {args.out}")


if __name__ == "__main__":
    main()
