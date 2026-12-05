"""
Nightly scanner for @therotationvb reply generator.

Reads today's completed tournament games from bracket.json, runs the hook
engine on every player with a significant performance, and writes drafts.json
to the repo root for the review page (drafts.html).

Usage:
    python scripts/scanner.py                   # most recent tournament date
    python scripts/scanner.py --date 2026-12-03 # specific date
    python scripts/scanner.py --top 10          # more drafts (default 8)
"""
import argparse
import csv
import json
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

# Allow importing hooks/templates from the same scripts/ directory
sys.path.insert(0, str(Path(__file__).parent))

from hooks import TOURNEY_START, find_hooks
from names import name_key
from templates import draft_all, stat_line

REPO_ROOT  = Path(__file__).parent.parent
BRACKET    = REPO_ROOT / "bracket.json"
STATS_CSV  = REPO_ROOT / "data" / "player_stats.csv"
MATCHES_CSV = REPO_ROOT / "data" / "matches.csv"
MISSING    = REPO_ROOT / "data" / "missing_boxscores.json"

# A player must appear in at least this share of her team's earlier matches
# before we claim a season high, streak or season average. Fewer usually means
# her name didn't match across box scores, so her history would be incomplete.
MIN_SHARE = 0.5
DRAFTS_OUT = REPO_ROOT / "drafts.json"


# ---------- helpers ----------

def _game_id_from_url(url):
    return url.rstrip("/").split("/")[-1]


def _n(v):
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def _significant(row):
    """True if the player's stats are worth evaluating for hooks."""
    kills   = _n(row.get("kills"))
    digs    = _n(row.get("digs"))
    assists = _n(row.get("assists"))
    return kills >= 10 or digs >= 15 or assists >= 30


# ---------- data loading ----------

def load_all_stats():
    """Return (by_player, tourney_rows) from player_stats.csv."""
    if not STATS_CSV.exists():
        print(f"Warning: {STATS_CSV} not found. Run collect_ncaa_stats.py first.")
        return {}, []

    by_player   = defaultdict(list)   # (team_id, player_name) -> [rows]
    tourney_rows = []

    with STATS_CSV.open(newline="") as f:
        for row in csv.DictReader(f):
            key = (str(row.get("team_id", "")), name_key(row.get("player", "")))
            by_player[key].append(row)
            if row.get("date", "") >= TOURNEY_START:
                tourney_rows.append(row)

    return by_player, tourney_rows


def load_bracket_games():
    if not BRACKET.exists():
        return []
    return json.loads(BRACKET.read_text()).get("games", [])


# ---------- scanning ----------

def scan_date(target_date, by_player, tourney_rows, top_n):
    """
    Find the top hook-worthy performances on target_date.
    Returns list of draft dicts sorted by hook priority asc.
    """
    games = load_bracket_games()
    # Bracket dates are "MM/DD/YYYY"; target_date is "YYYY-MM-DD"
    dt = datetime.strptime(target_date, "%Y-%m-%d")
    bracket_date = dt.strftime("%m/%d/%Y")  # e.g. "12/03/2026"

    target_games = [
        g for g in games
        if g.get("state") == "final" and g.get("date") == bracket_date and g.get("url")
    ]

    if not target_games:
        print(f"No completed games found in bracket.json for {target_date}.")
        return []

    print(f"Scanning {len(target_games)} completed games on {target_date}...")

    # Build a lookup of game_id -> bracket game
    bracket_by_id = {_game_id_from_url(g["url"]): g for g in target_games}
    target_game_ids = set(bracket_by_id)

    # History checks: each team's earlier matches, and which have no box score
    team_games = defaultdict(set)      # team_id -> {(date, game_id)} with box scores
    for rows in by_player.values():
        for row in rows:
            team_games[str(row.get("team_id", ""))].add((row.get("date", ""), str(row.get("game_id", ""))))
    missing = json.loads(MISSING.read_text()) if MISSING.exists() else []
    missing_teams = defaultdict(int)   # team seo -> matches without its box score, on/before target date
    for m in missing:
        if m.get("date", "") <= target_date:
            for t in m.get("teams", []):
                missing_teams[t] += 1
    tourney_missing = [m for m in missing if TOURNEY_START <= m.get("date", "") <= target_date]
    if missing:
        print(f"Missing box scores on or before {target_date}: {sum(1 for m in missing if m.get('date','') <= target_date)}")

    # Pull all player rows for these games from the CSV
    game_rows = defaultdict(list)  # game_id -> [player rows]
    for rows in by_player.values():
        for row in rows:
            gid = str(row.get("game_id", ""))
            if gid in target_game_ids:
                game_rows[gid].append(row)

    results = []

    for game_id, players in game_rows.items():
        bg = bracket_by_id.get(game_id, {})
        teams = bg.get("teams", [{}, {}])
        team_names = {str(t.get("seo", "")): t.get("name", "") for t in teams}

        for row in players:
            if not row.get("player") or not _significant(row):
                continue

            player_name = row["player"]
            team_id     = row.get("team_id", "")
            school      = row.get("team", "")
            position    = row.get("position", "")

            # Identify opponent
            opponent = next(
                (name for seo, name in team_names.items()
                 if seo and seo != row.get("team_seo", "")),
                None,
            )

            season_log  = by_player.get((str(team_id), name_key(player_name)), [])
            match_line  = dict(row)
            match_line["game_id"] = game_id
            # Hitting % from the box score's own counts, not the feed's rounded field
            att = _n(row.get("attackAttempts"))
            if att > 0:
                match_line["hittingPercentage"] = (_n(row.get("kills")) - _n(row.get("attackErrors"))) / att

            date = row.get("date", "")
            team_before = {g for d, g in team_games[str(team_id)] if d <= date and g != game_id}
            mine_before = {str(r.get("game_id")) for r in season_log
                           if r.get("date", "") <= date and str(r.get("game_id")) != game_id}
            seo = row.get("team_seo", "")
            history_ok = (missing_teams.get(seo, 0) == 0
                          and len(mine_before) >= MIN_SHARE * len(team_before))
            if not history_ok:
                print(f"  {player_name} ({school}): history incomplete "
                      f"({len(mine_before)} of {len(team_before)} team matches"
                      f"{', missing box scores' if missing_teams.get(seo) else ''}); "
                      "season-based claims held back")

            hooks = find_hooks(match_line, season_log, tourney_rows,
                               history_ok=history_ok, tourney_ok=not tourney_missing)
            if not hooks:
                continue

            drafts = draft_all(player_name, school, match_line, hooks, opponent=opponent)

            snapshot = {
                k: _n(match_line.get(k))
                for k in ("kills", "attackErrors", "attackAttempts", "hittingPercentage",
                          "assists", "serviceAces", "serviceErrors",
                          "digs", "blockSolos", "blockAssists", "gamesPlayed")
            }

            results.append({
                "player":         player_name,
                "team_id":        str(team_id),
                "school":         school,
                "position":       position,
                "game_id":        game_id,
                "opponent":       opponent or "",
                "hook_priority":  hooks[0].priority,
                "top_hook":       hooks[0].text,
                "hooks":          [{"priority": h.priority, "stat": h.stat, "text": h.text}
                                   for h in hooks[:3]],
                "stat_line":      stat_line(match_line),
                "drafts":         drafts,
                "box_score_url":  f"https://www.ncaa.com/game/{game_id}",
                "stats_snapshot": snapshot,
                "correction":     None,  # filled in by check_corrections.py
            })

    # Sort: rarest hook first, then by kills desc as tiebreaker
    results.sort(key=lambda r: (r["hook_priority"], -_n(
        next((p.get("kills") for rows in by_player.values()
              for p in rows if name_key(p.get("player")) == name_key(r["player"])
              and str(p.get("game_id")) == r["game_id"]), None) or 0
    )))

    return results[:top_n]


# ---------- main ----------

def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--date", help="YYYY-MM-DD (default: most recent game date in bracket.json)")
    ap.add_argument("--top",  type=int, default=8, help="Max drafts to keep (default 8)")
    args = ap.parse_args()

    # Determine target date
    if args.date:
        target_date = args.date
    else:
        # Find most recent "final" date in bracket
        games = load_bracket_games()
        final_dates = []
        for g in games:
            if g.get("state") == "final" and g.get("date"):
                try:
                    final_dates.append(datetime.strptime(g["date"], "%m/%d/%Y").date())

                except ValueError:
                    pass
        if not final_dates:
            sys.exit("No completed games found in bracket.json.")
        target_date = max(final_dates).isoformat()

    print(f"Target date: {target_date}")

    by_player, tourney_rows = load_all_stats()
    if not by_player:
        sys.exit(1)

    print(f"Loaded {sum(len(v) for v in by_player.values())} player-match rows, "
          f"{len(tourney_rows)} tournament rows")

    drafts = scan_date(target_date, by_player, tourney_rows, args.top)

    out = {
        "generated": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "date":      target_date,
        "count":     len(drafts),
        "drafts":    drafts,
    }
    DRAFTS_OUT.write_text(json.dumps(out, indent=2))
    print(f"\n{len(drafts)} drafts written to {DRAFTS_OUT}")
    for d in drafts:
        print(f"  [{d['hook_priority']}] {d['player']} ({d['school']}): {d['top_hook']}")


if __name__ == "__main__":
    main()
