"""
Hook engine for the reply generator.

A hook is a stat-based observation ranked by rarity:
  3 = season high
  4 = streak (3+ consecutive matches)
  5 = tournament leader
  6 = well above season average (1.3x)
  7 = double-double / triple-double

Career high (priority 2) is omitted — no multi-year data yet.
"""
from collections import defaultdict, namedtuple

TOURNEY_START = "2026-12-01"

Hook = namedtuple("Hook", "priority stat text")


# ---------- helpers ----------

def _n(v):
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def _fmt_pct(v):
    f = float(v or 0)
    if f < 0:
        return f"{f:.3f}"
    return f".{int(round(f * 1000)):03d}"


def _blocks(row):
    return _n(row.get("blockSolos")) + 0.5 * _n(row.get("blockAssists"))


def _ordinal(n):
    if 11 <= (n % 100) <= 13:
        return f"{n}th"
    return {1: "1st", 2: "2nd", 3: "3rd"}.get(n % 10, f"{n}th")


def _streak_len(prev, stat, min_val):
    """Consecutive prior matches (most recent first) where stat >= min_val."""
    streak = 0
    for r in sorted(prev, key=lambda r: r.get("date", ""), reverse=True):
        if _n(r.get(stat)) >= min_val:
            streak += 1
        else:
            break
    return streak


def _dd_legs(row):
    n = 0
    if _n(row.get("kills")) >= 10:   n += 1
    if _n(row.get("digs")) >= 10:    n += 1
    if _n(row.get("assists")) >= 30: n += 1
    if _blocks(row) >= 3:            n += 1
    return n


# ---------- public API ----------

def find_hooks(match_line, season_log, tourney_log=None):
    """
    Return list of Hooks sorted by priority ascending (rarest first).

    match_line   – dict with one player's stats for this match (CSV field names)
    season_log   – list of that player's match dicts this season (may include
                   current match; it is excluded automatically by game_id)
    tourney_log  – list of ALL players' tournament match dicts (for leader check);
                   pass None or [] to skip
    """
    hooks = []
    tourney_log = tourney_log or []

    kills    = _n(match_line.get("kills"))
    digs     = _n(match_line.get("digs"))
    assists  = _n(match_line.get("assists"))
    attempts = _n(match_line.get("attackAttempts"))
    hit_pct  = _n(match_line.get("hittingPercentage"))
    sets     = max(_n(match_line.get("gamesPlayed")), 1)
    blocks   = _blocks(match_line)
    game_id  = str(match_line.get("game_id", ""))

    prev = [r for r in season_log if str(r.get("game_id", "")) != game_id]

    # ── Priority 3: Season high ──────────────────────────────────────────────
    for stat, val, min_val in [
        ("kills",   kills,   10),
        ("digs",    digs,    15),
        ("assists", assists, 30),
    ]:
        if val >= min_val and prev:
            if val > max(_n(r.get(stat)) for r in prev):
                hooks.append(Hook(3, stat, f"season-high {int(val)} {stat}"))

    if blocks >= 3 and prev:
        if blocks > max(_blocks(r) for r in prev):
            label = f"{blocks:.1f}" if blocks % 1 else str(int(blocks))
            hooks.append(Hook(3, "blocks", f"season-high {label} blocks"))

    # ── Priority 4: Streak ───────────────────────────────────────────────────
    for stat, val, min_val in [
        ("kills",   kills,   20),
        ("digs",    digs,    20),
        ("assists", assists, 40),
    ]:
        streak = _streak_len(prev, stat, min_val)
        if streak >= 2:
            hooks.append(Hook(4, stat,
                f"{_ordinal(streak + 1)} straight match with {min_val}+ {stat}"))

    # ── Priority 5: Tournament kills leader ─────────────────────────────────
    if tourney_log and kills >= 10:
        my_key = (str(match_line.get("team_id", "")), match_line.get("player", ""))
        totals = defaultdict(float)
        for r in tourney_log:
            k = (str(r.get("team_id", "")), r.get("player", ""))
            totals[k] += _n(r.get("kills"))
        totals[my_key] += kills
        best_other = max((v for k, v in totals.items() if k != my_key), default=0)
        if totals[my_key] > best_other:
            hooks.append(Hook(5, "kills",
                f"tournament kills leader ({int(totals[my_key])} total)"))

    # ── Priority 6: Well above season average ───────────────────────────────
    if prev:
        if kills >= 10 and attempts >= 10:
            avg_hit = sum(_n(r.get("hittingPercentage")) for r in prev) / len(prev)
            if avg_hit > 0 and hit_pct >= avg_hit * 1.3:
                h = _fmt_pct(hit_pct)
                a = _fmt_pct(avg_hit)
                hooks.append(Hook(6, "hitting_pct",
                    f"hit {h} tonight (season avg {a})"))

        if kills >= 10:
            avg_kps = sum(
                _n(r.get("kills")) / max(_n(r.get("gamesPlayed")), 1)
                for r in prev
            ) / len(prev)
            kps = kills / sets
            if avg_kps > 0 and kps >= avg_kps * 1.3:
                hooks.append(Hook(6, "kills_per_set",
                    f"{kps:.1f} kills/set tonight (season avg {avg_kps:.1f})"))

    # ── Priority 7: Double-double / triple-double ────────────────────────────
    dd = []
    if kills >= 10:   dd.append((int(kills),        "kills"))
    if digs >= 10:    dd.append((int(digs),          "digs"))
    if assists >= 30: dd.append((int(assists),       "assists"))
    if blocks >= 3:   dd.append((round(blocks, 1),   "blocks"))

    if len(dd) >= 3:
        parts = ", ".join(f"{v} {s}" for v, s in dd[:3])
        hooks.append(Hook(7, "triple_double", f"triple-double: {parts}"))
    elif len(dd) == 2:
        dd_count = sum(1 for r in prev if _dd_legs(r) >= 2)
        parts = f"{dd[0][0]} {dd[0][1]}, {dd[1][0]} {dd[1][1]}"
        hooks.append(Hook(7, "double_double",
            f"double-double ({parts}) — {_ordinal(dd_count + 1)} of the season"))

    hooks.sort(key=lambda h: h.priority)
    return hooks
