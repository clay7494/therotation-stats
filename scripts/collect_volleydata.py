"""
Collect LOVB Pro player box scores from the volleydata project, the data
behind the pyvolleydata package (https://pypi.org/project/pyvolleydata/).

volleydata (github.com/awosoga/volleydata) publishes LOVB schedules and
box scores as CSV files. Reading them means this script never touches
lovb.com itself, whose terms of use forbid automated collection without
LOVB's permission. (scripts/collect_lovb_stats.py reads lovb.com directly;
it stays switched off until LOVB says yes.)

Usage:
    python3 scripts/collect_volleydata.py                  # 2027 season so far
    python3 scripts/collect_volleydata.py --season 2026    # a past season

Output (in ./data/lovb/<season>, the same files collect_lovb_stats.py writes,
so scripts/build_pro_leaders.py reads either):
    player_stats.csv   one row per player per match
    matches.csv        one row per match
    set_scores.csv     one row per set: the points each team scored (from
                       volleydata's events log; skipped if the season's log
                       isn't published yet)

How volleydata differs from LOVB's own box scores (checked on the 2026 season):
- Its player rows are per set; this script adds them up per match.
- Its totals run slightly high: about 1 kill or 1 dig per team in roughly half
  the matches, so a few players are off by 1 or 2 over a season. Assists and
  aces matched LOVB's official team totals exactly.
- Names are as volleydata has them, which sometimes differ from what LOVB
  shows (married names, no accents).
- A player's sets count every set she appeared in, which can be more than
  LOVB's own count for substitutes.
- Golden sets aren't in its files, the same as LOVB's season totals.
"""
import argparse
import csv
import io
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

from collect_lovb_stats import FIELDS, MATCH_COLUMNS, PLAYER_COLUMNS, write_csv

BASE_URL = "https://github.com/awosoga/volleydata/releases/download"
FILES = {
    "schedule": "lovb-schedule/lovb_schedule.csv",
    "players": "lovb-player-boxscore/lovb_player_boxscore.csv",
}
# One events log per season, e.g. lovb_events_log_2026.csv
EVENTS_FILE = "lovb-events-log/lovb_events_log_{season}.csv"
SET_COLUMNS = ["match", "set", "host_points", "guest_points"]
HEADERS = {"User-Agent": "the-rotation-stats"}
DATA_DIR = Path("data/lovb")
EASTERN = ZoneInfo("America/New_York")

# Each season runs from August to July and is named for the year it ends,
# as lovb.com names it (the 2027 season opens Dec. 16, 2026).
# REGULAR_SEASON_END: the last day of the regular season, Eastern time; later
# matches are postseason. volleydata labels matches only by week, so this
# comes from LOVB's published schedule. Update it if LOVB changes the schedule.
REGULAR_SEASON_END = {
    "2026": "2026-04-05",
    "2027": "2027-04-11",
}

# volleydata column -> our column (see FIELDS in collect_lovb_stats.py)
COLUMNS = {
    "kills": "attack_kills",
    "attackErrors": "attack_errors",
    "attackBlocked": None,  # not in volleydata
    "attackAttempts": "attack_attempts",
    "assists": "assists",
    "serviceAces": "serve_aces",
    "serviceErrors": "serve_errors",
    "serveAttempts": "serves",
    "digs": "successful_digs",
    "blocks": "block_points",
    "receptionAttempts": "receptions",
    "receptionErrors": "reception_errors",
    "points": "earned_points",
}
assert set(COLUMNS) == set(FIELDS)


def download(path):
    r = requests.get(f"{BASE_URL}/{path}", headers=HEADERS, timeout=60)
    r.raise_for_status()
    return list(csv.DictReader(io.StringIO(r.text)))


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def team_name(name):
    """'LOVB Atlanta' -> 'Atlanta', the short name the site uses."""
    name = " ".join(name.split())
    return name[5:] if name.startswith("LOVB ") else name


def eastern_date(iso):
    t = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    return t.astimezone(EASTERN).strftime("%Y-%m-%d")


def season_of(date):
    """'2026-12-16' -> '2027': seasons run August to July."""
    y, m = int(date[:4]), int(date[5:7])
    return str(y + 1 if m >= 8 else y)


def convert(schedule, players, season):
    """volleydata rows -> (matches, player rows) in our CSV format, for one season."""
    end = REGULAR_SEASON_END.get(season)
    if end is None:
        raise SystemExit(f"Add the {season} regular-season end date to REGULAR_SEASON_END.")

    by_match = defaultdict(list)
    for r in players:
        by_match[r["match_id"]].append(r)

    matches, out = [], []
    for s in schedule:
        rows = by_match.get(s["match_id"])
        if not rows:
            continue  # not played yet, or no box score yet
        date = eastern_date(rows[0]["match_datetime"])
        if season_of(date) != season:
            continue
        stage = "regular" if date <= end else "postseason"
        slug = f"vd-{s['match_id']}"
        host, guest = team_name(s["home_team"]), team_name(s["away_team"])
        sets = {r["set_number"] for r in rows}
        matches.append({
            "date": date, "match": slug, "stage": stage, "tag": s.get("phase", ""),
            "host": host, "guest": guest,
            "host_sets": int(num(s["home_team_set_wins"])), "guest_sets": int(num(s["away_team_set_wins"])),
            "sets_played": len(sets), "golden_set": False,
        })

        # One row per player per set -> one row per player per match
        per_player = {}
        for r in rows:
            team = team_name(r["team_name"])
            name = " ".join(r["player_name"].split())
            p = per_player.setdefault((team, name), {
                "date": date, "match": slug, "stage": stage, "team": team, "team_slug": "",
                "opponent": guest if team == host else host,
                "athlete_id": f"{team}|{name.lower()}", "player": name,
                "position": "L" if r.get("is_libero") == "True" else "",
                "sets": 0, **{col: 0 for col in FIELDS},
            })
            p["sets"] += 1
            for col, src in COLUMNS.items():
                if src:
                    p[col] += int(num(r.get(src)))
        out.extend(per_player.values())

    return matches, out


def set_scores(events, match_ids):
    """Events-log rows -> one row per set with each team's final points.

    Every event row repeats its set's final score, so one row per set is kept.
    Only matches in match_ids (the season's played matches) are included.
    """
    out = {}
    for e in events:
        mid = e.get("match_id")
        if mid not in match_ids:
            continue
        try:
            set_no = int(num(e["set"]))
            host, guest = int(num(e["set_final_home_score"])), int(num(e["set_final_away_score"]))
        except (KeyError, ValueError):
            continue
        if set_no < 1 or host + guest == 0:
            continue
        out[(mid, set_no)] = {"match": f"vd-{mid}", "set": set_no,
                              "host_points": host, "guest_points": guest}
    return [out[k] for k in sorted(out, key=lambda k: (k[0], k[1]))]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--season", default="2027")
    args = ap.parse_args()

    schedule = download(FILES["schedule"])
    players = download(FILES["players"])
    matches, rows = convert(schedule, players, args.season)

    out_dir = DATA_DIR / args.season
    out_dir.mkdir(parents=True, exist_ok=True)
    write_csv(out_dir / "matches.csv", MATCH_COLUMNS, matches)
    write_csv(out_dir / "player_stats.csv", PLAYER_COLUMNS, rows)

    # Set scores for the scores page. The events log is big and published per
    # season, so a missing or failed download only skips the set scores.
    played = {m["match"][3:] for m in matches}
    try:
        sets = set_scores(download(EVENTS_FILE.format(season=args.season)), played) if played else []
    except requests.RequestException as e:
        print(f"No set scores for LOVB {args.season} ({e}); the scores page shows sets won only.")
        sets = []
    write_csv(out_dir / "set_scores.csv", SET_COLUMNS, sets)
    last = max((m["date"] for m in matches), default="none yet")
    print(f"volleydata, LOVB {args.season}: {len(matches)} matches (latest {last}), "
          f"{len(rows)} player rows, {len(sets)} set scores -> {out_dir}")


if __name__ == "__main__":
    main()
