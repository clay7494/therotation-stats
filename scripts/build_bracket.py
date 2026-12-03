"""
Build site/bracket.json: the NCAA Division I women's volleyball tournament
bracket, with Rotation Rating win chances, from the NCAA bracket feed.

Usage:
    python3 build_rankings.py      # needs site/rankings.json first
    python3 build_bracket.py [--year 2026] [--rankings site/rankings.json]

Win chances
-----------
The Rotation Rating gives each team a strength number (see build_rankings.py).
The chance team A wins a set against B is 1 / (1 + e^-(A - B + home)), where
home is the home-court edge when the feed marks one team as the host (early
rounds are played on campus) and 0 on a neutral court. A match is best of five
sets, so A wins the match if it takes three sets before B does.

Every team also gets its chance of reaching each later round. Those are worked
out round by round over every possible opponent (future matches are treated
as neutral-court), so they update on their own as results come in.
"""
import argparse
import json
import math
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

API = "https://ncaa-api.henrygd.me/brackets/volleyball-women/d1/{year}"
# The feed doesn't name the regions, so name them here by their No. 1 seed.
# Update each season; a region missing from this list is called "<No. 1 seed> region".
REGION_NAMES = {
    "nebraska": "Lincoln Regional",
    "louisville": "Louisville Regional",
    "kentucky": "Lexington Regional",
    "pittsburgh": "Pittsburgh Regional",
}
SITE_DIR = Path("site")


def fetch(year):
    req = urllib.request.Request(API.format(year=year), headers={"User-Agent": "the-rotation-stats/1.0"})
    with urllib.request.urlopen(req, timeout=30) as res:
        return json.load(res)["championships"][0]


def match_chance(a, b, edge=0.0):
    """Chance a team of strength a beats strength b in a best-of-five match."""
    p = 1 / (1 + math.exp(-(a - b + edge)))
    q = 1 - p
    return p ** 3 * (1 + 3 * q + 6 * q * q)


def state_of(g):
    s = (g.get("gameState") or "").upper()
    if s == "F":
        return "final"
    if s in ("I", "L"):
        return "live"
    return "pre"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--year", type=int, default=datetime.now().year)
    ap.add_argument("--rankings", default=str(SITE_DIR / "rankings.json"))
    ap.add_argument("--out", default=str(SITE_DIR / "bracket.json"))
    args = ap.parse_args()

    rk = json.loads(Path(args.rankings).read_text())
    strength = {t["seo"]: t["r"] for t in rk["teams"]}
    rank_of = {t["seo"]: t["rank"] for t in rk["teams"]}
    home_edge = rk.get("home", 0.0)

    champ = fetch(args.year)
    rounds = [{"n": r["roundNumber"], "title": r["title"]} for r in sorted(champ["rounds"], key=lambda r: r["roundNumber"])]
    last_round = rounds[-1]["n"]

    games = {}
    missing = set()
    for g in champ["games"]:
        pos = g["bracketPositionId"]
        teams = []
        for t in sorted(g.get("teams") or [], key=lambda t: not t.get("isTop")):
            if not t.get("seoname"):
                continue
            if t["seoname"] not in strength:
                missing.add(t["nameShort"])
            teams.append({"name": t["nameShort"], "seo": t["seoname"], "seed": t.get("seed"),
                          "score": t.get("score"), "win": bool(t.get("isWinner")),
                          "home": bool(t.get("isHome")), "top": bool(t.get("isTop")),
                          "rank": rank_of.get(t["seoname"])})
        games[pos] = {
            "id": pos, "round": pos // 100, "section": g.get("sectionId"),
            "next": g.get("victorBracketPositionId"), "slot": (g.get("victorGamePosition") or "").lower(),
            "epoch": g.get("startTimeEpoch"), "date": g.get("startDate"),
            "state": state_of(g), "url": "https://www.ncaa.com" + g["url"] if g.get("url") else None,
            "teams": teams,
        }

    # feeders: which game sends its winner into the top / bottom slot of each game
    feed = {}
    for g in games.values():
        if g["next"]:
            feed[(g["next"], g["slot"] or "top")] = g["id"]

    def r_of(seo):
        return strength.get(seo, 0.0)

    # winner distribution of every game, round by round
    win_dist = {}
    slot_dist = {}
    for pos in sorted(games):
        g = games[pos]
        slots = []
        for side in ("top", "bottom"):
            known = [t for t in g["teams"] if t["top"] == (side == "top")]
            if known:
                slots.append({known[0]["seo"]: 1.0})
            elif (pos, side) in feed and feed[(pos, side)] in win_dist:
                slots.append(win_dist[feed[(pos, side)]])
            else:
                slots.append({})
        slot_dist[pos] = slots
        winner = [t for t in g["teams"] if t["win"]]
        if g["state"] == "final" and winner:
            win_dist[pos] = {winner[0]["seo"]: 1.0}
            continue
        hosts = {t["seo"] for t in g["teams"] if t["home"]}
        dist = {}
        for a, pa in slots[0].items():
            for b, pb in slots[1].items():
                edge = home_edge if a in hosts else -home_edge if b in hosts else 0.0
                pw = match_chance(r_of(a), r_of(b), edge)
                dist[a] = dist.get(a, 0) + pa * pb * pw
                dist[b] = dist.get(b, 0) + pa * pb * (1 - pw)
        win_dist[pos] = dist

    # per-game win chances when both teams are set and the match isn't over
    for g in games.values():
        if len(g["teams"]) == 2 and g["state"] != "final":
            a, b = g["teams"]
            edge = home_edge if a["home"] else -home_edge if b["home"] else 0.0
            pa = match_chance(r_of(a["seo"]), r_of(b["seo"]), edge)
            a["pct"], b["pct"] = round(pa * 100), 100 - round(pa * 100)
        for t in g["teams"]:
            t.pop("top", None)

    # chance of reaching each round, and of winning the title
    info = {}
    for g in games.values():
        if g["round"] == 1:
            for t in g["teams"]:
                info[t["seo"]] = {"team": t["name"], "seo": t["seo"], "seed": t["seed"],
                                  "rank": t["rank"]}
    reach = {seo: {} for seo in info}
    for pos, slots in slot_dist.items():
        rnd = games[pos]["round"]
        for dist in slots:
            for seo, p in dist.items():
                if seo in reach:
                    reach[seo][rnd] = reach[seo].get(rnd, 0) + p
    final_pos = max(p for p in games if games[p]["round"] == last_round)
    odds = []
    for seo, t in info.items():
        row = dict(t)
        row["reach"] = {str(r["n"]): round(reach[seo].get(r["n"], 0) * 100, 1) for r in rounds if r["n"] > 1}
        row["title"] = round(win_dist[final_pos].get(seo, 0) * 100, 1)
        odds.append(row)
    odds.sort(key=lambda r: -r["title"])

    # Regions: the feed's sectionId follows the round, so work regions out from
    # the bracket itself. The first round lists 8 games per region in order;
    # every later game through the regional final belongs to its feeders' region.
    r1 = sorted(p for p in games if games[p]["round"] == 1)
    per = max(1, len(r1) // 4)
    for i, p in enumerate(r1):
        games[p]["region"] = i // per + 1
    for p in sorted(games):
        g = games[p]
        nxt = games.get(g["next"])
        if nxt and nxt["round"] <= 4 and g.get("region"):
            nxt["region"] = g["region"]
    for g in games.values():
        g.pop("section", None)
        g.setdefault("region", None)    # Final Four and final: no region
    for t in info.values():
        t.pop("section", None)
    for p in r1:
        for t in games[p]["teams"]:
            info[t["seo"]]["region"] = games[p]["region"]
    for row in odds:
        row["region"] = info[row["seo"]]["region"]
    regions = []
    for reg in sorted({g["region"] for g in games.values() if g["region"]}):
        ones = [t for g in games.values() if g["region"] == reg and g["round"] == 1
                for t in g["teams"] if t["seed"] == 1]
        if ones:
            name = REGION_NAMES.get(ones[0]["seo"], f'{ones[0]["name"]} region')
        else:
            name = f"Region {reg}"
        regions.append({"id": reg, "name": name})

    out = {
        "generated": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "generatedUtc": datetime.now(timezone.utc).isoformat(timespec="minutes"),
        "title": champ["title"],
        "ratingThrough": rk["through"],
        "rounds": rounds,
        "regions": regions,
        "games": [games[p] for p in sorted(games)],
        "odds": odds,
    }
    # Only rewrite the file when something besides the timestamps changed, so the
    # 30-minute update doesn't commit a new copy when nothing happened.
    dest = Path(args.out)
    stamp = ("generated", "generatedUtc")
    try:
        old = json.loads(dest.read_text())
        same = {k: v for k, v in old.items() if k not in stamp} == \
               json.loads(json.dumps({k: v for k, v in out.items() if k not in stamp}))
    except (OSError, ValueError):
        same = False
    if same:
        print("No change in the bracket.")
    else:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(json.dumps(out, separators=(",", ":")))
    done = sum(g["state"] == "final" for g in games.values())
    print(f"{champ['title']}: {len(games)} games, {done} final. Regions: {', '.join(r['name'] for r in regions)}")
    if missing:
        print("Not rated (treated as average):", ", ".join(sorted(missing)))
    for r in odds[:10]:
        print(f'  {r["team"]:<16} seed {r["seed"] or "-":<3} Final Four {r["reach"].get("5", 0):5.1f}%  title {r["title"]:5.1f}%')


if __name__ == "__main__":
    main()
