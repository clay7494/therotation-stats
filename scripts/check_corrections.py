"""
Stat correction checker for @therotationvb reply drafts.

Re-fetches the box score for every game in drafts.json (bypassing cache)
and compares each player's stats against the snapshot recorded when the
draft was generated. Flags any discrepancy and updates drafts.json in place.

Run daily, before scanner.py generates new drafts, so corrections are
visible on the review page and can trigger a Pushover alert.

Usage: python scripts/check_corrections.py
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from collect_ncaa_stats import fetch_json, parse_boxscore
from names import name_key

REPO_ROOT  = Path(__file__).parent.parent
DRAFTS     = REPO_ROOT / "drafts.json"
RAW_DIR    = REPO_ROOT / "data" / "raw"

# Stats to compare; hitting % is a float so we use a small tolerance
STATS_TO_CHECK = [
    "kills", "attackErrors", "attackAttempts",
    "assists", "serviceAces", "serviceErrors",
    "digs", "blockSolos", "blockAssists",
]
HIT_PCT_TOLERANCE = 0.0005   # rounding differences below this are ignored


def _n(v):
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def fetch_live_box(game_id):
    """Fetch the box score fresh from the API (no cache)."""
    cache = RAW_DIR / "boxscores" / f"{game_id}.json"
    # Always re-download; pass a fake minimal match dict
    box = fetch_json(f"/game/{game_id}/boxscore", cache, use_cache=False)
    if not box:
        return {}
    # Build player lookup: (team_id, full_name) -> stat dict
    players = {}
    for tb in box.get("teamBoxscore", []):
        team_id = str(tb.get("teamId", ""))
        for p in tb.get("playerStats", []) or []:
            if p.get("participated") is False:
                continue
            name = f"{p.get('firstName', '')} {p.get('lastName', '')}".strip()
            players[(team_id, name)] = p
    return players


def compare(snapshot, live, player_name, game_id):
    """
    Return a correction dict if anything changed, else None.
    """
    changes = []

    for stat in STATS_TO_CHECK:
        old = _n(snapshot.get(stat))
        new = _n(live.get(stat))
        if old != new:
            changes.append({
                "stat":    stat,
                "was":     old,
                "now":     new,
                "delta":   new - old,
            })

    # Hitting % with tolerance
    old_pct = _n(snapshot.get("hittingPercentage"))
    new_pct = _n(live.get("hittingPercentage"))
    if abs(old_pct - new_pct) > HIT_PCT_TOLERANCE:
        changes.append({
            "stat":  "hittingPercentage",
            "was":   round(old_pct, 4),
            "now":   round(new_pct, 4),
            "delta": round(new_pct - old_pct, 4),
        })

    if not changes:
        return None

    return {
        "detected":  True,
        "player":    player_name,
        "game_id":   game_id,
        "changes":   changes,
        "summary":   _summarise(changes),
    }


def _summarise(changes):
    parts = []
    for c in changes:
        stat  = c["stat"]
        delta = c["delta"]
        sign  = "+" if delta > 0 else ""
        if stat == "hittingPercentage":
            parts.append(f"hit% {sign}{delta:+.3f}")
        else:
            label = {
                "kills": "K", "attackErrors": "E", "attackAttempts": "att",
                "assists": "A", "serviceAces": "ace", "serviceErrors": "SE",
                "digs": "D", "blockSolos": "BS", "blockAssists": "BA",
            }.get(stat, stat)
            parts.append(f"{label} {sign}{int(delta)}")
    return ", ".join(parts)


def main():
    if not DRAFTS.exists():
        print("drafts.json not found — nothing to check.")
        return 0

    data     = json.loads(DRAFTS.read_text())
    drafts   = data.get("drafts", [])
    if not drafts:
        print("No drafts in drafts.json.")
        return 0

    # Group by game_id to minimise API calls
    by_game = {}
    for d in drafts:
        gid = d.get("game_id", "")
        if gid:
            by_game.setdefault(gid, []).append(d)

    corrections_found = []
    checked = 0

    for game_id, game_drafts in by_game.items():
        print(f"Checking game {game_id} ({len(game_drafts)} player(s))...")
        try:
            live_players = fetch_live_box(game_id)
        except Exception as e:
            print(f"  Could not fetch game {game_id}: {e}")
            continue

        for draft in game_drafts:
            snapshot    = draft.get("stats_snapshot")
            player_name = draft.get("player", "")

            if not snapshot:
                draft["correction"] = None
                continue

            # Find this player in the live box score. Names are compared without
            # case/hyphens because the feed changes capitals from day to day.
            team_id  = str(draft.get("team_id", ""))
            matches  = [row for (tid, name), row in live_players.items()
                        if name_key(name) == name_key(player_name) and (not team_id or tid == team_id)]
            live_row = matches[0] if len(matches) == 1 else None

            if live_row is None:
                print(f"  {player_name}: not found in live box score (may be unnamed)")
                draft["correction"] = None
                continue

            result = compare(snapshot, live_row, player_name, game_id)
            draft["correction"] = result
            checked += 1

            if result:
                corrections_found.append(result)
                print(f"  ⚠  {player_name}: {result['summary']}")
            else:
                print(f"  ✓  {player_name}: stats confirmed")

        time.sleep(0.5)   # be polite to the API

    # Write updated drafts.json
    DRAFTS.write_text(json.dumps(data, indent=2))
    print(f"\nChecked {checked} player(s). {len(corrections_found)} correction(s) found.")

    # Exit code 2 signals corrections were found (workflow uses this to decide
    # whether to send a high-priority Pushover alert)
    return 2 if corrections_found else 0


if __name__ == "__main__":
    sys.exit(main())
