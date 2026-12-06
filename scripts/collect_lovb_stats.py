"""
Collect LOVB Pro player box scores from lovb.com.

LOVB's stats are recorded by VolleyStation and built into lovb.com's own pages:
the season schedule page lists every match, and each finished match's page
carries a player-by-player box score. This script reads those pages and writes
one row per player per match.

Usage:
    python3 scripts/collect_lovb_stats.py                 # 2027 season so far
    python3 scripts/collect_lovb_stats.py --season 2026   # a past season

Output (in ./data/lovb):
    <season>/raw/<match>.json  the parsed box score of each finished match (cached;
                               finished matches are never downloaded again)
    <season>/player_stats.csv  one row per player per match
    <season>/matches.csv       one row per finished match

Only the main match counts. LOVB decides some matches with a golden set (a
single set to 15 played after the match is tied); its stats are listed
separately on lovb.com and are left out here, the way LOVB's own season
totals leave them out. Each row is marked regular or postseason.
"""
import argparse
import csv
import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

BASE_URL = "https://www.lovb.com"
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
REQUEST_GAP = 1.0  # seconds between page downloads; be gentle with lovb.com

DATA_DIR = Path("data/lovb")

# CSV column -> field in LOVB's box score row
FIELDS = {
    "kills": "attack_kills",
    "attackErrors": "attack_e",
    "attackBlocked": "attack_b",
    "attackAttempts": "attack_att",
    "assists": "setting_assist",
    "serviceAces": "serving_ace",
    "serviceErrors": "serving_e",
    "serveAttempts": "serving_att",
    "digs": "defense_digs",
    "blocks": "block_blks",
    "receptionAttempts": "reception_att",
    "receptionErrors": "reception_error",
    "points": "points",
}
PLAYER_COLUMNS = ["date", "match", "stage", "team", "team_slug", "opponent", "athlete_id", "player",
                  "position", "sets", *FIELDS]
MATCH_COLUMNS = ["date", "match", "stage", "tag", "host", "guest", "host_sets", "guest_sets", "sets_played",
                 "golden_set"]

POSITIONS = {
    "Outside Hitter": "OH", "Opposite Hitter": "OPP", "Opposite": "OPP",
    "Middle Blocker": "MB", "Setter": "S", "Libero": "L", "Defensive Specialist": "DS",
}

_last_request = 0.0


# ---------- reading lovb.com pages ----------

def fetch(path):
    """Download a lovb.com page. Returns its HTML, or None if the page doesn't exist."""
    global _last_request
    wait = REQUEST_GAP - (time.time() - _last_request)
    if wait > 0:
        time.sleep(wait)
    for attempt in range(4):
        try:
            r = requests.get(BASE_URL + path, headers=HEADERS, timeout=30)
            _last_request = time.time()
            if r.status_code == 404:
                return None
            r.raise_for_status()
            return r.text
        except requests.RequestException:
            if attempt == 3:
                raise
            time.sleep(2 ** attempt * 2)


def page_data(html):
    """The page's data stream (Next.js) as one string, with JSON escapes undone."""
    chunks = re.findall(r'self\.__next_f\.push\(\[1,"((?:[^"\\]|\\.)*)"\]\)', html)
    return "".join(json.loads('"' + c + '"') for c in chunks)


_decoder = json.JSONDecoder()


def value_after(data, key, start=0):
    """Decode the JSON value that follows the first "key": at or after start."""
    i = data.find('"' + key + '":', start)
    if i < 0:
        return None
    j = i + len(key) + 3
    while data[j].isspace():
        j += 1
    return _decoder.raw_decode(data, j)[0]


def schedule(season):
    """Every match on the season's schedule page, sorted by start time."""
    html = fetch(f"/{season}/schedule")
    if html is None:
        raise SystemExit(f"No schedule page for the {season} season on lovb.com.")
    data = page_data(html)
    games = {}
    for m in re.finditer(r'\{"id":"[^"]+","gameSlug"', data):
        g = _decoder.raw_decode(data, m.start())[0]
        games[g["gameSlug"]] = g  # the same match can appear in more than one list
    return sorted(games.values(), key=lambda g: g["startDate"])


def resolve(value, box):
    """Follow a "$..:boxScore:mainMatch:1:athlete:pro_team" reference inside the box score.

    The page sends an object once and points back to it the next time it appears."""
    if not (isinstance(value, str) and value.startswith("$") and ":boxScore:" in value):
        return value
    node = box
    for part in value.split(":boxScore:", 1)[1].split(":"):
        node = node[int(part)] if isinstance(node, list) else node[part]
    return node


def parse_match(html, slug, game):
    """The box score of a finished match, or None if it hasn't finished."""
    data = page_data(html)
    if value_after(data, "hasEnded") is not True:
        return None
    box = value_after(data, "boxScore")
    people = value_after(data, "boxScoreAthleteDisplayByAthleteId") or {}
    raw_stats = value_after(data, "gameStats") or {}
    stats = {k: v if isinstance(v, (int, float)) else 0 for k, v in raw_stats.items()}
    if not box or not box.get("mainMatch"):
        return None

    host, guest = game["host"], game["guest"]
    teams = {host["slug"]: host["name"], guest["slug"]: guest["name"]}
    played = [n for n in range(1, 6)
              if (stats.get(f"set{n}_host") or 0) + (stats.get(f"set{n}_guest") or 0) > 0]
    match = {
        "date": local_date(game["startDate"]), "match": slug,
        "stage": stage(game), "tag": game.get("tag") or "",
        "host": host["name"], "guest": guest["name"],
        "host_sets": sum((stats.get(f"set{n}_host") or 0) > (stats.get(f"set{n}_guest") or 0) for n in played),
        "guest_sets": sum((stats.get(f"set{n}_guest") or 0) > (stats.get(f"set{n}_host") or 0) for n in played),
        "sets_played": len(played),
        "golden_set": bool((stats.get("golden_set_host") or 0) + (stats.get("golden_set_guest") or 0)),
    }

    players = []
    for row in box["mainMatch"]:
        athlete = resolve(row["athlete"], box)
        opponent = resolve(row["opponent"], box)
        opp_slug = opponent["slug"] if isinstance(opponent, dict) else None
        # The player's team is whichever of the two teams she isn't facing.
        team_slug = next((s for s in teams if s != opp_slug), None)
        if team_slug is None or not num(row.get("sets_played")):
            continue  # on the roster but didn't play
        who = people.get(str(athlete["id"]), {})
        players.append({
            "date": match["date"], "match": slug, "stage": match["stage"],
            "team": teams[team_slug], "team_slug": team_slug, "opponent": teams.get(opp_slug, ""),
            "athlete_id": athlete["id"],
            "player": " ".join((who.get("fullName") or athlete["slug"].replace("-", " ").title()).split()),
            "position": POSITIONS.get(who.get("position", ""), who.get("position", "")),
            "sets": num(row["sets_played"]),
            **{col: num(row.get(field)) for col, field in FIELDS.items()},
        })
    return {"match": match, "players": players}


def stage(game):
    """'postseason' for playoff and championship matches, else 'regular'.

    LOVB's schedule tags them "LOVB Playoffs" and "LOVB Championship"; its season
    totals count the regular season only (the LOVB Classic counts as regular)."""
    tag = (game.get("tag") or "").lower()
    return "postseason" if "playoff" in tag or "championship" in tag else "regular"


def num(v):
    """A stat value; the page writes "$undefined" for a stat it doesn't have."""
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else 0


def local_date(iso):
    """Match date in Eastern time (LOVB lists start times in UTC)."""
    from zoneinfo import ZoneInfo
    t = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    return t.astimezone(ZoneInfo("America/New_York")).strftime("%Y-%m-%d")


# ---------- main ----------

def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--season", default="2027", help="season year as lovb.com writes it (default 2027)")
    args = ap.parse_args()

    out_dir = DATA_DIR / args.season
    raw_dir = out_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)

    games = schedule(args.season)
    started = [g for g in games if datetime.fromisoformat(g["startDate"].replace("Z", "+00:00")) < now]
    print(f"{len(games)} matches on the {args.season} schedule, {len(started)} started so far")

    matches, players, waiting = [], [], []
    for g in started:
        slug = g["gameSlug"]
        cached = raw_dir / f"{slug}.json"
        if cached.exists():
            result = json.loads(cached.read_text())
        else:
            # The page is usually at gamePageSlug, but some listed slugs don't load
            # (a stray "-2"), so fall back to gameSlug.
            html = None
            for page in dict.fromkeys(filter(None, [g.get("gamePageSlug"), g["gameSlug"]])):
                html = fetch(f"/{args.season}/schedule/{page}")
                if html:
                    break
            result = parse_match(html, slug, g) if html else None
            if result is None:
                waiting.append(slug)
                continue
            cached.write_text(json.dumps(result))
            print(f"  {slug}: {len(result['players'])} players")
        matches.append(result["match"])
        players.extend(result["players"])

    if waiting:
        print(f"No final box score yet for {len(waiting)}: {', '.join(waiting)}")

    write_csv(out_dir / "matches.csv", MATCH_COLUMNS, matches)
    write_csv(out_dir / "player_stats.csv", PLAYER_COLUMNS, players)
    print(f"{len(matches)} finished matches, {len(players)} player rows -> {out_dir}")


def write_csv(path, columns, rows):
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=columns)
        w.writeheader()
        w.writerows(rows)


if __name__ == "__main__":
    main()
