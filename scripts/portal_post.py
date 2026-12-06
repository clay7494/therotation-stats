#!/usr/bin/env python3
"""
Transfer portal post generator for @therotationvb.

Looks up a player's season in players.json (written each morning by
build_leaders.py) and drafts posts for X, Threads and Instagram about her
entering the transfer portal or committing to a new school.

Usage:
    python3 scripts/portal_post.py "Emilee Hill" --source @On3
    python3 scripts/portal_post.py "Emilee Hill" --school "Eastern Ky." --class junior
    python3 scripts/portal_post.py "Emilee Hill" --committed Purdue --source "her Instagram"
    python3 scripts/portal_post.py "Hill" --school eastern       # partial names work

Options:
    --school    narrow the search when two players share a name (partial is fine)
    --committed SCHOOL   draft a commitment post instead of an "entered" post
    --source    who reported it, e.g. @On3 or "her Instagram" (strongly recommended)
    --class     her class or eligibility, e.g. "junior" or "two years left"
    --tag       her social handle, e.g. @emileehill (added to the posts)
    --data      players.json to read (default: ./players.json, else the published copy)

Only the stats come from data. Never add a claim the script didn't print
(class year, awards, reasons for leaving) unless you've confirmed it.
"""
import argparse
import difflib
import json
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from names import name_key  # noqa: E402

REPO_ROOT = Path(__file__).parent.parent
PUBLISHED = "https://raw.githubusercontent.com/clay7494/therotation-stats/main/players.json"
LIMITS = {"x": 280, "threads": 500, "instagram": 2200}
HASHTAGS = "#NCAAVolleyball #NCAAWVB #CollegeVolleyball #TransferPortal #TheRotationVB"

# Rankings only count players who played most of their team's sets and enough
# matches to rule out non-Division I opponents who show up in a box score or two.
RANK_MIN_MATCHES = 15
RANK_SHOW = 50  # mention a national rank only when it's this good or better

POSITION_WORDS = {
    "OH": "outside hitter", "OPP": "opposite", "O": "opposite", "RS": "right side",
    "MB": "middle blocker", "MH": "middle blocker", "S": "setter",
    "L": "libero", "DS": "defensive specialist", "L/DS": "libero/DS",
}
# Which numbers lead the post, by position: (stat, label singular, label plural)
LEAD_STATS = {
    "attacker": ["kills", "hit", "digs", "aces"],
    "middle": ["blocks", "kills", "hit"],
    "setter": ["assists", "digs", "kills", "aces"],
    "defender": ["digs", "aces", "assists"],
}
GROUP = {"OH": "attacker", "OPP": "attacker", "O": "attacker", "RS": "attacker",
         "MB": "middle", "MH": "middle", "S": "setter",
         "L": "defender", "DS": "defender", "L/DS": "defender"}
WORDS = {"kills": ("kill", "kills"), "assists": ("assist", "assists"),
         "digs": ("dig", "digs"), "blocks": ("block", "blocks"), "aces": ("ace", "aces")}


# ---------- data ----------

def load_players(path=None):
    """players.json from --data, the repo root, or the published copy."""
    for p in [Path(path)] if path else [REPO_ROOT / "players.json", REPO_ROOT / "site" / "players.json"]:
        if p.exists():
            return json.loads(p.read_text())
    if path:
        sys.exit(f"Can't find {path}")
    with urllib.request.urlopen(PUBLISHED, timeout=30) as r:
        return json.loads(r.read())


def find_player(players, name, school=None):
    """Return (matches, suggestions). Exact name (any capitals) first, then
    last-name-only, then close spellings."""
    pool = players
    if school:
        s = name_key(school)
        pool = [p for p in players if s in name_key(p["team"]) or s in p.get("seo", "").replace("-", " ")]
    key = name_key(name)
    exact = [p for p in pool if name_key(p["name"]) == key]
    if exact:
        return exact, []
    part = [p for p in pool if key in name_key(p["name"]).split(" ") or name_key(p["name"]).endswith(" " + key)]
    if part:
        return part, []
    names = {name_key(p["name"]): p["name"] for p in pool}
    close = difflib.get_close_matches(key, list(names), n=5, cutoff=0.75)
    return [], [names[c] for c in close]


# ---------- numbers ----------

def hit_pct(p):
    if not p.get("ta"):
        return None
    return (p["kills"] - p["ae"]) / p["ta"]


def fmt_hit(v):
    s = f"{abs(v):.3f}".lstrip("0")
    return ("-" if v < 0 else "") + s


def fmt_num(v):
    return f"{v:g}" if isinstance(v, float) else str(v)


def national_rank(players, p, stat):
    """Rank in `stat` per set among qualified players, or None if she doesn't qualify."""
    ok = lambda x: x.get("q") and x["m"] >= RANK_MIN_MATCHES and x["sets"]
    if not ok(p):
        return None
    mine = p[stat] / p["sets"]
    return 1 + sum(1 for x in players if ok(x) and x[stat] / x["sets"] > mine)


def ordinal_word(stat):
    return {"kills": "kills", "assists": "assists", "digs": "digs",
            "blocks": "blocks", "aces": "aces"}[stat]


def stat_bits(p, players):
    """Short stat phrases for her position, strongest first, plus a rank line."""
    group = GROUP.get(p.get("pos", ""), "attacker")
    bits, rank_line = [], None
    for stat in LEAD_STATS[group]:
        if stat == "hit":
            h = hit_pct(p)
            # a hitting % only means something with real volume
            if h is not None and p["ta"] >= 150:
                bits.append(f"{fmt_hit(h)} hitting")
            continue
        v = p.get(stat, 0)
        if not v:
            continue
        # skip minor numbers (a setter's 12 kills) so the line stays about her role
        per = v / p["sets"] if p["sets"] else 0
        if bits and per < {"kills": 1.0, "assists": 2.0, "digs": 1.5, "blocks": 0.5, "aces": 0.25}[stat]:
            continue
        one, many = WORDS[stat]
        word = one if v == 1 else many
        if not bits:
            bits.append(f"{fmt_num(v)} {word} ({per:.2f} per set)")
            r = national_rank(players, p, stat)
            if r and r <= RANK_SHOW:
                rank_line = f"No. {r} in Division I in {ordinal_word(stat)} per set"
        else:
            bits.append(f"{fmt_num(v)} {word}")
    return bits[:3], rank_line


# ---------- drafts ----------

def describe(p, cls=None):
    pos = POSITION_WORDS.get(p.get("pos", ""), "")
    who = " ".join(x for x in [p["team"], cls, pos] if x)
    return who


def draft(p, players, committed=None, source=None, cls=None, tag=None):
    bits, rank_line = stat_bits(p, players)
    name = p["name"] + (f" ({tag})" if tag else "")
    via = f" (via {source})" if source else ""
    season = "This season: " + ", ".join(bits) if bits else ""
    if committed:
        head = "COMMITTED ✍️"
        lead = f"Former {describe(p, cls)} {name} is headed to {committed}{via}."
        ask = f"How does {p['name']} fit at {committed}? 👇"
    else:
        head = "PORTAL 🚨"
        lead = f"{describe(p, cls)} {name} has entered the transfer portal{via}."
        ask = f"Where should {p['name']} land next? 👇"
    stats = "\n".join(x for x in [season, rank_line] if x)

    x = f"{head} {lead}\n\n{stats}".strip()
    if len(x) > LIMITS["x"] and rank_line:
        x = f"{head} {lead}\n\n{season}".strip()
    threads = f"{head} {lead}\n\n{stats}\n\n{ask}".strip()
    insta = "\n\n".join(s for s in [
        f"{head}\n\n{lead}",
        stats,
        ask,
        "Follow @therotationvb for every portal move this offseason.",
        "@ncaavolleyball",
        HASHTAGS,
    ] if s)
    return {"x": x, "threads": threads, "instagram": insta}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("name")
    ap.add_argument("--school")
    ap.add_argument("--committed", metavar="SCHOOL")
    ap.add_argument("--source")
    ap.add_argument("--class", dest="cls")
    ap.add_argument("--tag")
    ap.add_argument("--data")
    a = ap.parse_args()

    data = load_players(a.data)
    players = data["players"]
    found, close = find_player(players, a.name, a.school)
    if not found:
        msg = f'No player named "{a.name}"' + (f' at a school matching "{a.school}"' if a.school else "")
        if close:
            msg += ". Did you mean: " + ", ".join(close) + "?"
        sys.exit(msg)
    if len(found) > 1:
        print(f'{len(found)} players match "{a.name}". Add --school to pick one:')
        for p in found[:15]:
            print(f'  {p["name"]} ({p["team"]}, {POSITION_WORDS.get(p["pos"], p["pos"] or "?")}, #{p["num"]})')
        if len(found) > 15:
            print(f"  ...and {len(found) - 15} more")
        sys.exit(1)

    p = found[0]
    posts = draft(p, players, a.committed, a.source, a.cls, a.tag)
    print(f'{p["name"]}, {p["team"]} #{p["num"]} ({POSITION_WORDS.get(p["pos"], p["pos"] or "position unknown")})')
    print(f'Stats: {p["m"]} matches, {fmt_num(p["sets"])} sets, through {data["range"][1]}\n')
    for k, text in posts.items():
        print(f"=== {k.upper()} ({len(text)}/{LIMITS[k]}) ===")
        print(text + "\n")
    print("Before you post:")
    if not a.source:
        print("  - No --source given. Confirm she (or her school, or a trusted outlet) announced it, and credit them.")
    print(f'  - Stats cover matches through {data["range"][1]}; her team may have played since.')
    print("  - Don't add a class year, awards or reasons for leaving unless you've confirmed them.")


if __name__ == "__main__":
    main()
