"""
Collect NCAA volleyball box scores for a date range and write clean CSV/JSON
files a website can read.

Usage:
    python3 collect_ncaa_stats.py --start 2026-11-20                  # one day
    python3 collect_ncaa_stats.py --start 2026-11-01 --end 2026-11-30 # a range
    python3 collect_ncaa_stats.py --start 2026-11-20 --sport volleyball-men

Output (in ./data):
    raw/                    cached API responses (re-runs skip what's already saved)
    matches.csv             one row per match
    player_stats.csv        one row per player per match
    team_sets.csv           one row per team per set (attack line)
    team_totals.csv         one row per team per match (other team-level fields)
    site_data.json          everything above in one file for the website
"""
import argparse
import csv
import json
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import requests

from names import canonical_names, name_key

BASE_URL = "https://ncaa-api.henrygd.me"
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
REQUEST_GAP = 0.4  # seconds between live requests; the public API allows ~3/sec

DATA_DIR = Path("data")
RAW_DIR = DATA_DIR / "raw"

PLAYER_FIELDS = [
    "kills", "attackErrors", "attackAttempts", "hittingPercentage",
    "assists", "setErrors", "setAttempts",
    "serviceAces", "serviceErrors", "serveAttempts",
    "digs", "receptionAttempts", "receptionErrors", "ballHandlingErrors",
    "blockSolos", "blockAssists", "blockingErrors", "totalBlocks",
    "points", "gamesPlayed",
]

_last_request = 0.0


# ---------- helpers ----------

def to_num(value):
    """'12' -> 12, '.269' -> 0.269, '' / None / '-' -> None, anything else unchanged."""
    if isinstance(value, (int, float)) or value is None:
        return value
    s = str(value).strip()
    if s in ("", "-", "--"):
        return None
    try:
        return int(s)
    except ValueError:
        try:
            return float(s)
        except ValueError:
            return value


def fetch_json(path: str, cache_file: Path, use_cache: bool = True):
    """GET from the API, caching the response on disk. Returns None on failure."""
    global _last_request
    if use_cache and cache_file.exists():
        return json.loads(cache_file.read_text())

    wait = REQUEST_GAP - (time.time() - _last_request)
    if wait > 0:
        time.sleep(wait)

    url = f"{BASE_URL}{path}"
    for attempt in range(3):
        _last_request = time.time()
        try:
            res = requests.get(url, headers=HEADERS, timeout=20)
        except requests.RequestException as e:
            print(f"    network error ({e.__class__.__name__}), retrying...")
            time.sleep(2 * (attempt + 1))
            continue
        if res.status_code == 200:
            data = res.json()
            cache_file.parent.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(json.dumps(data))
            return data
        if res.status_code == 429:  # rate limited
            time.sleep(3 * (attempt + 1))
            continue
        print(f"    HTTP {res.status_code} for {url}")
        return None
    return None


def daterange(start: date, end: date):
    d = start
    while d <= end:
        yield d
        d += timedelta(days=1)


# ---------- parsing ----------

def parse_scoreboard(sb_data, day: date):
    matches = []
    for wrapper in sb_data.get("games", []):
        g = wrapper.get("game", {})
        away, home = g.get("away", {}), g.get("home", {})
        matches.append({
            "game_id": str(g.get("gameID")),
            "date": day.isoformat(),
            "state": g.get("gameState"),
            "start_time": g.get("startTime"),
            "away_team": away.get("names", {}).get("short"),
            "away_seo": away.get("names", {}).get("seo"),
            "away_sets": to_num(away.get("score")),
            "away_winner": away.get("winner"),
            "home_team": home.get("names", {}).get("short"),
            "home_seo": home.get("names", {}).get("seo"),
            "home_sets": to_num(home.get("score")),
            "home_winner": home.get("winner"),
        })
    return matches


def parse_boxscore(box, match):
    """Return (player_rows, set_rows, total_rows) for one match."""
    teams = {str(t.get("teamId")): t for t in box.get("teams", [])}
    players, sets, totals = [], [], []

    for tb in box.get("teamBoxscore", []):
        team_id = str(tb.get("teamId"))
        t = teams.get(team_id, {})
        is_home = t.get("isHome")
        base = {
            "game_id": match["game_id"],
            "date": match["date"],
            "team_id": team_id,
            "team": t.get("nameShort"),
            "team_seo": t.get("seoname"),
            "opponent": match["away_team"] if is_home else match["home_team"],
            "home_away": "home" if is_home else "away",
        }

        for p in tb.get("playerStats", []) or []:
            if p.get("participated") is False:
                continue
            row = dict(base)
            row.update({
                "player": f"{p.get('firstName', '')} {p.get('lastName', '')}".strip(),
                "first_name": p.get("firstName"),
                "last_name": p.get("lastName"),
                "number": p.get("number"),
                "position": p.get("position"),
                "starter": p.get("starter"),
            })
            for f in PLAYER_FIELDS:
                row[f] = to_num(p.get(f))
            players.append(row)

        ts = tb.get("teamStats") or {}
        for s in ts.get("sets", []) or []:
            row = dict(base)
            row["set"] = to_num(s.get("game"))
            for k, v in s.items():
                if k not in ("__typename", "game"):
                    row[k] = to_num(v)
            sets.append(row)

        # Any other team-level fields (flattened), e.g. team totals
        total = dict(base)
        for k, v in ts.items():
            if k in ("__typename", "sets"):
                continue
            if isinstance(v, dict):
                for k2, v2 in v.items():
                    if k2 != "__typename" and not isinstance(v2, (dict, list)):
                        total[f"{k}_{k2}"] = to_num(v2)
            elif not isinstance(v, list):
                total[k] = to_num(v)
        totals.append(total)

    return players, sets, totals


# ---------- output ----------

def write_csv(path: Path, rows):
    if not rows:
        path.write_text("")
        return
    fields = []
    for r in rows:  # union of keys, in first-seen order
        for k in r:
            if k not in fields:
                fields.append(k)
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


# ---------- main ----------

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--start", required=True, help="YYYY-MM-DD")
    ap.add_argument("--end", help="YYYY-MM-DD (defaults to --start)")
    ap.add_argument("--sport", default="volleyball-women")
    ap.add_argument("--division", default="d1")
    ap.add_argument("--refresh", action="store_true",
                    help="re-download scoreboards even if cached (box scores of final matches stay cached)")
    ap.add_argument("--recheck-days", type=int, default=3,
                    help="re-download box scores from the last N days so NCAA stat corrections "
                         "are picked up (default 3; 0 = trust the cache)")
    args = ap.parse_args()

    start = datetime.strptime(args.start, "%Y-%m-%d").date()
    end = datetime.strptime(args.end, "%Y-%m-%d").date() if args.end else start
    today = date.today()

    all_matches, all_players, all_sets, all_totals = [], [], [], []
    missing = []  # final matches with no box score: their stats would be silently absent
    recheck_from = end - timedelta(days=args.recheck_days - 1) if args.recheck_days > 0 else None

    for day in daterange(start, end):
        y, m, d = f"{day.year}", f"{day.month:02d}", f"{day.day:02d}"
        sb_cache = RAW_DIR / args.sport / args.division / f"scoreboard_{day.isoformat()}.json"
        # Always refresh today's/future scoreboards; past days can come from cache
        # and re-check the last few days, so a scoreboard saved while matches were
        # still on can't hide a finished match
        use_cache = not args.refresh and day < today and not (recheck_from and day >= recheck_from)
        sb = fetch_json(f"/scoreboard/{args.sport}/{args.division}/{y}/{m}/{d}/all-conf", sb_cache, use_cache)
        if not sb:
            print(f"{day}: no scoreboard")
            continue

        matches = parse_scoreboard(sb, day)
        finals = [mt for mt in matches if mt["state"] == "final"]
        print(f"{day}: {len(matches)} matches, {len(finals)} final")
        all_matches.extend(matches)

        for i, mt in enumerate(finals, 1):
            box_cache = RAW_DIR / "boxscores" / f"{mt['game_id']}.json"
            fresh = recheck_from is not None and day >= recheck_from
            box = fetch_json(f"/game/{mt['game_id']}/boxscore", box_cache, use_cache=not fresh)
            if not box and fresh and box_cache.exists():
                print(f"    {mt['game_id']}: re-download failed; using the saved box score")
                box = json.loads(box_cache.read_text())
            p, s, t = parse_boxscore(box, mt) if box else ([], [], [])
            have = {r.get("team_seo") for r in p}
            gone = [seo for seo in (mt.get("home_seo"), mt.get("away_seo")) if seo and seo not in have]
            if gone:
                missing.append({"game_id": mt["game_id"], "date": mt["date"], "teams": gone})
                print(f"    WARNING: no player stats for {', '.join(gone)} in {mt['game_id']}")
            all_players.extend(p)
            all_sets.extend(s)
            all_totals.extend(t)
            if i % 10 == 0 or i == len(finals):
                print(f"    box scores: {i}/{len(finals)}")

    # One spelling per player for the whole season (see names.py)
    canon = canonical_names(all_players)
    renamed = 0
    for r in all_players:
        name = (r.get("player") or "").strip()
        if name:
            best = canon[(str(r["team_id"]), name_key(name))]
            if best != r["player"]:
                r["player"] = best
                renamed += 1
    print(f"Player names: {renamed} rows respelled to the season spelling")
    if missing:
        print(f"WARNING: {len(missing)} final match(es) have no box score; "
              "history-based draft claims are held back for those teams")

    DATA_DIR.mkdir(exist_ok=True)
    (DATA_DIR / "missing_boxscores.json").write_text(json.dumps(missing, indent=1))
    (DATA_DIR / "player_names.json").write_text(json.dumps(
        {f"{t}|{k}": v for (t, k), v in sorted(canon.items())}, indent=0, ensure_ascii=False))
    write_csv(DATA_DIR / "matches.csv", all_matches)
    write_csv(DATA_DIR / "player_stats.csv", all_players)
    write_csv(DATA_DIR / "team_sets.csv", all_sets)
    write_csv(DATA_DIR / "team_totals.csv", all_totals)
    (DATA_DIR / "site_data.json").write_text(json.dumps({
        "generated": datetime.now().isoformat(timespec="seconds"),
        "sport": args.sport,
        "division": args.division,
        "range": [start.isoformat(), end.isoformat()],
        "matches": all_matches,
        "player_stats": all_players,
        "team_sets": all_sets,
        "team_totals": all_totals,
    }, indent=1))

    print(f"\nDone: {len(all_matches)} matches, {len(all_players)} player rows, "
          f"{len(all_sets)} team-set rows -> {DATA_DIR.resolve()}")


if __name__ == "__main__":
    main()
