"""
Collect Major League Volleyball (MLV) player box scores from mlvb.com.

MLV's stats are recorded by VolleyStation and served by mlvb.com's own site
(built by WMT Digital) as JSON: the same data its Statistics page shows. This
script reads these lists:

    /api/schedules                         season year -> MLV's season id
    /api/schedule-events                   every match in the season
    /api/volley-station/match-stats-sheet  one row per player per match
    /api/volley-station/player-stats       (for each player's position)

and writes one row per player per match, in the same layout as
collect_lovb_stats.py so build_pro_leaders.py reads both.

Usage:
    python3 scripts/collect_mlv_stats.py                 # 2027 season so far
    python3 scripts/collect_mlv_stats.py --season 2026   # a past season

Output (in ./data/mlv):
    <season>/raw/<match id>.json  the box score of each finished match (cached;
                                  finished matches are never downloaded again)
    <season>/player_stats.csv     one row per player per match
    <season>/matches.csv          one row per finished match

Each row is marked regular, postseason or exhibition. MLV's schedule doesn't
tag them, so they're found by title: the semifinals are listed as
"No. 1 Indy Ignite vs. No. 4 Omaha Supernovas", the final as
"2026 MLV Championship" and the All-Star Match as
"2026 AdventHealth MLV All-Star Match". MLV's own season totals count the
regular season only.
"""
import argparse
import csv
import json
import re
import time
from datetime import datetime
from pathlib import Path

import requests

BASE_URL = "https://mlvb.com"
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
           "Accept": "application/json"}
REQUEST_GAP = 1.0  # seconds between requests; be gentle with mlvb.com
PAGE_SIZE = 200

DATA_DIR = Path("data/mlv")

# CSV column -> field in VolleyStation's match stats row
FIELDS = {
    "kills": "spike_win",
    "attackErrors": "attack_errors",
    "attackAttempts": "attack_attempts",
    "assists": "assists",
    "serviceAces": "serve_win",
    "serviceErrors": "service_errors",
    "digs": "digs",
    "blocks": "blocks",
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


# ---------- reading mlvb.com ----------

def fetch(path, params):
    """One page of an mlvb.com API list, as parsed JSON."""
    global _last_request
    wait = REQUEST_GAP - (time.time() - _last_request)
    if wait > 0:
        time.sleep(wait)
    for attempt in range(4):
        try:
            r = requests.get(BASE_URL + path, params=params, headers=HEADERS, timeout=30)
            _last_request = time.time()
            r.raise_for_status()
            return r.json()
        except (requests.RequestException, ValueError):
            if attempt == 3:
                raise
            time.sleep(2 ** attempt * 2)


def fetch_all(path, params):
    """Every item of an mlvb.com API list, following its pages."""
    items, page = [], 1
    while True:
        d = fetch(path, {**params, "per_page": PAGE_SIZE, "page": page})
        items.extend(d.get("data") or [])
        meta = d.get("meta") or {}
        if page >= (meta.get("last_page") or 1):
            return items
        page += 1


def season_id(season):
    """MLV's id for a season year ("2027" -> 102)."""
    for s in fetch_all("/api/schedules/", {"include[0]": "season"}):
        if str(s.get("title")) == str(season):
            return s["season_id"]
    raise SystemExit(f"No {season} season on mlvb.com.")


def schedule(sid):
    """Every match in the season, sorted by start time."""
    events = fetch_all("/api/schedule-events", {
        "filter[season_id]": sid, "include[0]": "firstTeam", "include[1]": "secondTeam"})
    return sorted(events, key=lambda e: e["start_datetime"])


def positions(sid):
    """player id -> position abbreviation, from the season's player stats list."""
    out = {}
    for r in fetch_all("/api/volley-station/player-stats", {
            "filter[season_id]": sid, "include[0]": "playerRoster.positions"}):
        pr = r.get("player_roster") or {}
        pos = [p.get("name") for p in pr.get("player_positions") or [] if p.get("name")]
        if pr.get("player_id") and pos:
            out[pr["player_id"]] = POSITIONS.get(pos[0], pos[0])
    return out


def box_score(event_id):
    """The match stats sheet rows of one match (one per player on either roster)."""
    return fetch_all("/api/volley-station/match-stats-sheet", {
        "filter[schedule_event_id]": event_id, "include[0]": "player"})


# ---------- turning it into rows ----------

def finished(event):
    return event.get("status") == "completed"


def parse_match(event, rows, positions_by_player):
    """The match and player rows of a finished match, or None if it has no box score yet."""
    first, second = event.get("first_team") or {}, event.get("second_team") or {}
    teams = {event["first_team_id"]: first, event["second_team_id"]: second}
    host_sets, guest_sets = num(event.get("first_team_score")), num(event.get("second_team_score"))
    match = {
        "date": local_date(event["start_datetime"]), "match": str(event["id"]),
        "stage": stage(event), "tag": event.get("title") or "",
        "host": first.get("name") or event.get("first_team_name") or "",
        "guest": second.get("name") or event.get("second_team_name") or "",
        "host_sets": host_sets, "guest_sets": guest_sets, "sets_played": host_sets + guest_sets,
        "golden_set": False,  # MLV doesn't play golden sets
    }

    players = []
    for row in rows:
        if not num(row.get("played_sets")):
            continue  # on the roster but didn't play
        team, opponent = teams.get(row["team_id"]), teams.get(row["opponent_team_id"])
        if team is None or opponent is None:
            continue
        who = row.get("player") or {}
        name = who.get("full_name") or f"{who.get('first_name', '')} {who.get('last_name', '')}"
        players.append({
            "date": match["date"], "match": match["match"], "stage": match["stage"],
            "team": team.get("name", ""), "team_slug": team.get("slug", ""),
            "opponent": opponent.get("name", ""),
            "athlete_id": row["player_id"],
            "player": " ".join(name.split()),
            "position": positions_by_player.get(row["player_id"], ""),
            "sets": num(row["played_sets"]),
            **{col: num(row.get(field)) for col, field in FIELDS.items()},
        })
    if not players:
        return None
    return {"match": match, "players": players}


POSTSEASON = re.compile(r"championship|playoff|semifinal|quarterfinal|\bfinals?\b|^no\. \d", re.I)


EXHIBITION = re.compile(r"all[- ]star|exhibition|preseason|scrimmage", re.I)


def stage(event):
    """'postseason' for playoff matches, 'exhibition' for the All-Star Match
    and the like, else 'regular'.

    MLV's schedule has no tag for these; the semifinals are titled by seed
    ("No. 1 Indy Ignite vs. No. 4 Omaha Supernovas"), the final
    "2026 MLV Championship" and the All-Star Match
    "2026 AdventHealth MLV All-Star Match". Regular-season titles read
    "Team at Team"."""
    title = (event.get("title") or "").strip()
    if EXHIBITION.search(title):
        return "exhibition"
    return "postseason" if POSTSEASON.search(title) else "regular"


def num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else 0


def local_date(iso):
    """Match date in Eastern time (MLV lists start times in UTC)."""
    from zoneinfo import ZoneInfo
    t = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    return t.astimezone(ZoneInfo("America/New_York")).strftime("%Y-%m-%d")


# ---------- main ----------

def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--season", default="2027", help="season year as mlvb.com writes it (default 2027)")
    args = ap.parse_args()

    out_dir = DATA_DIR / args.season
    raw_dir = out_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)

    sid = season_id(args.season)
    events = schedule(sid)
    done = [e for e in events if finished(e)]
    print(f"{len(events)} matches on the {args.season} schedule (season id {sid}), {len(done)} finished")

    pos = None
    matches, players, waiting = [], [], []
    for e in done:
        cached = raw_dir / f"{e['id']}.json"
        if cached.exists():
            result = json.loads(cached.read_text())
            # Re-mark the stage from the title, so a change to stage() reaches cached matches too.
            result["match"]["stage"] = stage(e)
            for p in result["players"]:
                p["stage"] = result["match"]["stage"]
        else:
            if pos is None:
                pos = positions(sid)
            result = parse_match(e, box_score(e["id"]), pos)
            if result is None:
                waiting.append(e.get("title") or str(e["id"]))
                continue
            cached.write_text(json.dumps(result))
            print(f"  {e['id']} {e.get('title')}: {len(result['players'])} players")
        matches.append(result["match"])
        players.extend(result["players"])

    if waiting:
        print(f"No box score yet for {len(waiting)}: {', '.join(waiting)}")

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
