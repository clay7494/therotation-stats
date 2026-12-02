"""
Build site/rankings.json: the Rotation Rating, a computer ranking of NCAA
Division I women's volleyball teams, from data/matches.csv.

Usage:
    python3 build_rankings.py            # after collect_ncaa_stats.py

How the Rotation Rating works
-----------------------------
Every set is a contest between two teams. Each team gets a strength number,
and the model picks the numbers that best explain who won every set this
season (a Bradley-Terry model, the same idea behind chess Elo):

    chance team A wins a set vs B = 1 / (1 + e^-(A - B + home))

- Sets, not just matches: a 3-0 win says more than a 3-2 win, and a 2-3 loss
  to the No. 1 team still earns credit.
- Opponents count: beating strong teams raises a rating more than beating
  weak ones, so strength of schedule is built in.
- Home court: the model learns how much playing at home is worth and takes it
  out, so road wins count a little more.
- Recent matches weigh more (a set played HALF_LIFE days ago counts half as
  much as one played on the last day), so the rating reflects how teams are
  playing now.
- Every team starts with PRIOR_SETS "phantom" sets against an average team,
  which keeps a team with few matches from jumping to an extreme rating.

The published Rating is the chance, out of 100, that the team wins a set
against an average Division I team on a neutral court.
"""
import csv
import json
import math
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

DATA_DIR = Path("data")
SITE_DIR = Path("site")
HALF_LIFE = 60        # days
PRIOR_SETS = 4        # phantom sets vs an average team (2 won, 2 lost)
MIN_MATCHES = 10      # teams with fewer matches in the data aren't ranked
TOP = 25
MOVE_DAYS = 7         # "up/down" compares to the ranking this many days earlier


def load_matches():
    out = []
    for r in csv.DictReader(open(DATA_DIR / "matches.csv")):
        if r["state"] != "final":
            continue
        try:
            hs, as_ = int(r["home_sets"]), int(r["away_sets"])
        except ValueError:
            continue
        if max(hs, as_) != 3:   # skip incomplete or odd score lines
            continue
        out.append({"date": date.fromisoformat(r["date"]),
                    "home": r["home_team"], "away": r["away_team"],
                    "home_seo": r["home_seo"], "away_seo": r["away_seo"],
                    "hs": hs, "as": as_})
    return out


def fit(matches, through):
    """Fit team strengths using matches on or before `through`."""
    ms = [m for m in matches if m["date"] <= through]
    teams = sorted({m["home"] for m in ms} | {m["away"] for m in ms})
    idx = {t: i for i, t in enumerate(teams)}
    games = []  # (home index, away index, home sets, away sets, weight)
    for m in ms:
        w = 0.5 ** ((through - m["date"]).days / HALF_LIFE)
        games.append((idx[m["home"]], idx[m["away"]], m["hs"], m["as"], w))

    r = [0.0] * len(teams)
    home = 0.0
    for _ in range(300):
        grad = [0.0] * len(teams)
        hess = [0.0] * len(teams)
        g_home = h_home = 0.0
        for i, j, hs, as_, w in games:
            p = 1 / (1 + math.exp(-(r[i] - r[j] + home)))
            n = (hs + as_) * w
            g = hs * w - n * p          # observed minus expected home sets
            v = n * p * (1 - p)
            grad[i] += g; grad[j] -= g
            hess[i] += v; hess[j] += v
            g_home += g; h_home += v
        # prior: PRIOR_SETS sets vs an average (0) team, split evenly
        biggest = 0.0
        for k in range(len(teams)):
            p = 1 / (1 + math.exp(-r[k]))
            grad[k] += PRIOR_SETS * (0.5 - p)
            hess[k] += PRIOR_SETS * p * (1 - p)
            step = grad[k] / hess[k]
            r[k] += step
            biggest = max(biggest, abs(step))
        home += g_home / h_home
        mean = sum(r) / len(r)
        r = [x - mean for x in r]
        if biggest < 1e-7:
            break
    return dict(zip(teams, r)), home


def records(matches):
    rec = defaultdict(lambda: {"w": 0, "l": 0, "sw": 0, "sl": 0, "seo": ""})
    for m in matches:
        h, a = rec[m["home"]], rec[m["away"]]
        h["seo"], a["seo"] = m["home_seo"], m["away_seo"]
        h["sw"] += m["hs"]; h["sl"] += m["as"]
        a["sw"] += m["as"]; a["sl"] += m["hs"]
        if m["hs"] > m["as"]:
            h["w"] += 1; a["l"] += 1
        else:
            a["w"] += 1; h["l"] += 1
    return rec


def to_score(x):
    return 100 / (1 + math.exp(-x))


def rank_list(ratings, rec):
    eligible = [t for t in ratings if rec[t]["w"] + rec[t]["l"] >= MIN_MATCHES]
    return sorted(eligible, key=lambda t: -ratings[t])


def main():
    matches = load_matches()
    last = max(m["date"] for m in matches)
    ratings, home = fit(matches, last)
    prev_ratings, _ = fit(matches, last - timedelta(days=MOVE_DAYS))
    rec = records(matches)
    prev_rec = records([m for m in matches if m["date"] <= last - timedelta(days=MOVE_DAYS)])

    order = rank_list(ratings, rec)
    prev_order = {t: i + 1 for i, t in enumerate(rank_list(prev_ratings, prev_rec))}

    # strength of schedule: average opponent rating, as a set-win chance
    opp = defaultdict(list)
    for m in matches:
        opp[m["home"]].append(ratings[m["away"]])
        opp[m["away"]].append(ratings[m["home"]])
    sos_rank = {t: i + 1 for i, t in enumerate(
        sorted(order, key=lambda t: -sum(opp[t]) / len(opp[t])))}

    # best win: the highest-rated team beaten
    best = {}
    for m in matches:
        win, lose = (m["home"], m["away"]) if m["hs"] > m["as"] else (m["away"], m["home"])
        if win not in best or ratings[lose] > ratings[best[win]]:
            best[win] = lose
    rank_of = {t: i + 1 for i, t in enumerate(order)}

    teams = []
    for i, t in enumerate(order, 1):
        rc = rec[t]
        b = best.get(t)
        teams.append({
            "rank": i, "team": t, "seo": rc["seo"],
            "rating": round(to_score(ratings[t]), 1),
            "r": round(ratings[t], 4),          # raw strength, used for win chances
            "record": f'{rc["w"]}-{rc["l"]}',
            "sets": f'{rc["sw"]}-{rc["sl"]}',
            "prev": prev_order.get(t),
            "sos": sos_rank[t],
            "bestWin": b, "bestWinRank": rank_of.get(b),
        })

    SITE_DIR.mkdir(exist_ok=True)
    out = {
        "generated": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "label": "College Power Rankings: the Rotation Rating",
        "level": "NCAA Division I women's volleyball",
        "through": last.isoformat(),
        "matches": len(matches),
        "ranked": len(order),
        "homeEdge": round(to_score(home) - 50, 1),
        "home": round(home, 4),                  # raw home-court edge
        "teams": teams,
    }
    (SITE_DIR / "rankings.json").write_text(json.dumps(out, separators=(",", ":")))
    print(f"Rated {len(order)} teams from {len(matches)} matches through {last}. "
          f"Home edge: +{out['homeEdge']} pts of set-win chance.")
    for t in teams[:TOP]:
        mv = "new" if not t["prev"] else f'{t["prev"] - t["rank"]:+d}'
        print(f'{t["rank"]:>3} {t["team"]:<22} {t["rating"]:>5} {t["record"]:>6} '
              f'sets {t["sets"]:>7}  SOS #{t["sos"]:<4} best win: {t["bestWin"]} (#{t["bestWinRank"]})  {mv}')


if __name__ == "__main__":
    main()
