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
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).parent))
from names import display_name

# Season spellings of player names, written by the daily stats run. The live feed
# sometimes drops capitals ("Little chambers"); this puts them back.
NAMES_FILE = Path(__file__).parent.parent / "player_names.json"
CANON = json.loads(NAMES_FILE.read_text()) if NAMES_FILE.exists() else {}

API = "https://ncaa-api.henrygd.me/brackets/volleyball-women/d1/{year}"
GAME_API = "https://ncaa-api.henrygd.me/game/{id}"
# The feed doesn't name the regions, so name them here by their No. 1 seed.
# Update each season; a region missing from this list is called "<No. 1 seed> region".
REGION_NAMES = {
    "nebraska": "Lincoln Regional",
    "louisville": "Louisville Regional",
    "kentucky": "Lexington Regional",
    "pittsburgh": "Pittsburgh Regional",
}
SITE_DIR = Path("site")


def get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "the-rotation-stats/1.0"})
    with urllib.request.urlopen(req, timeout=30) as res:
        return json.load(res)


def fetch(year):
    return get_json(API.format(year=year))["championships"][0]


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def sets_done(sets):
    """True when the set scores show a finished match (someone has won three sets)."""
    wins = [0, 0]
    for i, x in enumerate(sets or []):
        if len(x) != 2:
            continue
        need = 15 if i == 4 else 25
        if max(x) >= need and abs(x[0] - x[1]) >= 2:
            wins[0 if x[0] > x[1] else 1] += 1
    return max(wins) >= 3


def host_teams(g, seos):
    """Teams in `seos` playing at home. Early rounds are on campus, so the feed's
    home flag counts. Regionals (rounds 3-4) are at the regional host's arena,
    so only that school is at home; the Final Four is neutral. (The feed still
    marks a 'home' team in later rounds, but that's only the scorebook side.)"""
    if g["round"] <= 2:
        return {t["seo"] for t in g["teams"] if t["home"]}
    if g["round"] <= 4:
        return {s for s in seos if s in REGION_NAMES}
    return set()


def game_detail(cid, seos):
    """Set-by-set scores, the current set, and box-score stats for one match.
    Everything is ordered like `seos` (the bracket's top team, then bottom)."""
    c = get_json(GAME_API.format(id=cid))["contests"][0]
    home_seo = next((t["seoname"] for t in c["teams"] if t.get("isHome")), None)
    team_of = {str(t["teamId"]): t["seoname"] for t in c["teams"]}
    sets = []
    for ls in c.get("linescores") or []:
        by = {home_seo: ls.get("home")}
        other = next((s for s in team_of.values() if s != home_seo), None)
        by[other] = ls.get("visit")
        sets.append([int(num(by.get(s))) for s in seos])
    per = c.get("currentPeriod") or ""
    n = "".join(ch for ch in per if ch.isdigit())
    out = {"sets": sets, "period": f"Set {n}" if n else per.title()}
    if not c.get("hasBoxscore"):
        return out
    time.sleep(0.25)    # the feed asks for no more than a few requests a second
    bx = get_json(GAME_API.format(id=cid) + "/boxscore")
    box = {}
    for tb in bx.get("teamBoxscore") or []:
        tid = str(tb.get("teamId"))
        seo = team_of.get(tid)
        ts = tb.get("teamStats") or {}
        players = tb.get("playerStats") or []

        def lead(key, label):
            best = max(players, key=lambda p: num(p.get(key)), default=None)
            if not best or num(best.get(key)) <= 0:
                return None
            v = num(best.get(key))
            raw = f'{best.get("firstName", "")} {best.get("lastName", "")}'.strip()
            return {"stat": label, "name": display_name(tid, raw, CANON), "tid": tid,
                    "value": int(v) if v.is_integer() else v}

        box[seo] = {
            "kills": int(num(ts.get("kills"))), "hit": round(num(ts.get("hittingPercentage")), 3),
            "aces": int(num(ts.get("serviceAces"))), "blocks": num(ts.get("totalBlocks")),
            "digs": int(num(ts.get("digs"))), "assists": int(num(ts.get("assists"))),
            "errors": int(num(ts.get("attackErrors")) + num(ts.get("serviceErrors"))
                          + num(ts.get("receptionErrors")) + num(ts.get("blockingErrors"))
                          + num(ts.get("ballHandlingErrors"))),
            "leaders": [l for l in (lead("kills", "kills"), lead("digs", "digs"),
                                    lead("assists", "assists"), lead("totalBlocks", "blocks")) if l],
        }
    if all(s in box for s in seos):
        out["box"] = [box[s] for s in seos]
    return out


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
    ap.add_argument("--refresh-finals", action="store_true",
                    help="re-download finished matches too, to pick up NCAA stat corrections "
                         "(the daily stats run does this; live updates reuse them)")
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

    # NCAA's feed sometimes leaves a finished match marked live (or without a
    # winner) for a long time. Call it final when a team has won three sets, or
    # when one of its teams already shows up in the next round's slot.
    settled = set()
    for g in games.values():
        if g["state"] == "final" or len(g["teams"]) != 2:
            continue
        won = [t for t in g["teams"] if (num(t["score"]) or 0) >= 3]
        nxt = games.get(g["next"]) if g["next"] else None
        moved = [t for t in g["teams"]
                 if nxt and any(u["seo"] == t["seo"] for u in nxt["teams"])]
        winner = won[0] if len(won) == 1 else moved[0] if len(moved) == 1 else None
        if winner:
            g["state"] = "final"
            for t in g["teams"]:
                t["win"] = t is winner
            settled.add(g["id"])
    if settled:
        print("Marked final (feed still showed them unfinished):", sorted(settled))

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
        hosts = host_teams(g, set(slots[0]) | set(slots[1]))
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
            hosts = host_teams(g, {a["seo"], b["seo"]})
            edge = home_edge if a["seo"] in hosts else -home_edge if b["seo"] in hosts else 0.0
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

    # Set scores and box-score stats for matches that have started. A finished
    # match's stats don't change, so they're reused from the last run.
    dest = Path(args.out)
    try:
        old = json.loads(dest.read_text())
    except (OSError, ValueError):
        old = {}
    old_games = {g["id"]: g for g in old.get("games", [])}
    fetched = 0
    for g in games.values():
        if g["state"] == "pre" or len(g["teams"]) < 2 or not g["url"]:
            continue
        prev = old_games.get(g["id"], {})
        leaders = [l for b in prev.get("box") or [] for l in b.get("leaders", [])]
        # (a match we called final ahead of the feed keeps being refetched until
        # its set scores are complete)
        if (g["state"] == "final" and prev.get("state") == "final" and prev.get("box")
                and g["id"] not in settled and sets_done(prev.get("sets"))
                and not args.refresh_finals and all("tid" in l for l in leaders)):
            for k in ("sets", "period", "box"):
                if k in prev:
                    g[k] = prev[k]
            for l in leaders:   # names may have a better spelling since
                l["name"] = display_name(l["tid"], l["name"], CANON)
            continue
        try:
            g.update(game_detail(g["url"].rsplit("/", 1)[-1], [t["seo"] for t in g["teams"]]))
            fetched += 1
        except Exception as e:   # keep the last good copy if the feed hiccups
            print(f"Couldn't get details for game {g['id']}: {e}")
            for k in ("sets", "period", "box"):
                if k in prev:
                    g[k] = prev[k]
        time.sleep(0.25)
    for gid in settled:
        games[gid]["period"] = "Final"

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
    stamp = ("generated", "generatedUtc")
    same = bool(old) and {k: v for k, v in old.items() if k not in stamp} == \
        json.loads(json.dumps({k: v for k, v in out.items() if k not in stamp}))
    if same:
        print("No change in the bracket.")
    else:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(json.dumps(out, separators=(",", ":")))
    done = sum(g["state"] == "final" for g in games.values())
    live = sum(g["state"] == "live" for g in games.values())
    print(f"Match details fetched for {fetched} games; {live} live.")
    print(f"{champ['title']}: {len(games)} games, {done} final. Regions: {', '.join(r['name'] for r in regions)}")
    if missing:
        print("Not rated (treated as average):", ", ".join(sorted(missing)))
    for r in odds[:10]:
        print(f'  {r["team"]:<16} seed {r["seed"] or "-":<3} Final Four {r["reach"].get("5", 0):5.1f}%  title {r["title"]:5.1f}%')


if __name__ == "__main__":
    main()
