"""
Player-name matching and display.

NCAA's feed spells the same player differently from game to game: on some
days it lowercases everything after the first letter of each name part
("McDonald" -> "Mcdonald", "Shadd-Ceres" -> "Shadd-ceres", "Little Chambers"
-> "Little chambers"). Matching on the exact string splits one player's season
into two, which made false "season-high" claims and short leader totals.

  name_key(name)         the matching key: case, spaces and hyphens ignored
  canonical_names(rows)  (team_id, key) -> the best spelling seen all season
  display_name(...)      the name to show for a feed name
"""
import re
from collections import Counter, defaultdict

# Name parts that are lowercase on purpose (van der Goot, de la Cruz, ...)
PARTICLES = {"de", "da", "das", "del", "della", "der", "di", "do", "dos", "du",
             "la", "le", "van", "von", "y", "e"}


def fix_encoding(name):
    """Undo the feed's double-encoded accents: "Kriä\x8dkoviä\x87" -> "Kričković".
    Names that aren't double-encoded come back unchanged."""
    name = name or ""
    if not any("\x80" <= c <= "\xff" for c in name):
        return name
    # The feed's capitals bug can also lowercase the first garbled character
    # ("Ä\x8d" -> "ä\x8d"), so try the original and with those put back.
    lead_fixed = re.sub(r"[\xe0-\xfe](?=[\x80-\xbf])", lambda m: m.group().upper(), name)
    for attempt in (name, lead_fixed):
        try:
            return attempt.encode("latin-1").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
    return name


def name_key(name):
    return re.sub(r"[\s\-]+", " ", fix_encoding(name)).strip().casefold()


def _caps(s):
    return sum(c.isupper() for c in s)


def canonical_names(rows):
    """Map (team_id, name_key) -> spelling to use, from player rows.

    The feed's mistake only ever removes capitals, so the spelling with the
    most capitals wins; among equals, the one seen most often."""
    seen = defaultdict(Counter)
    for r in rows:
        name = fix_encoding((r.get("player") or "").strip())
        if name:
            seen[(str(r.get("team_id", "")), name_key(name))][name] += 1
    return {k: max(c.items(), key=lambda kv: (_caps(kv[0]), kv[1]))[0]
            for k, c in seen.items()}


def fix_caps(name):
    """Best-effort repair of a lowercased feed name with no season spelling to
    go by: capitalizes later name parts ("Shadd-ceres" -> "Shadd-Ceres",
    "St. john" -> "St. John") but leaves particles such as "van der" alone.
    It can't restore inner capitals (Mcdonald stays Mcdonald)."""
    words = fix_encoding(name).split()
    out = []
    for i, w in enumerate(words):
        parts = w.split("-")
        fixed = []
        for j, p in enumerate(parts):
            if p and p[0].islower() and not (j == 0 and i > 0 and p.casefold() in PARTICLES and i < len(words) - 1):
                p = p[0].upper() + p[1:]
            fixed.append(p)
        out.append("-".join(fixed))
    return " ".join(out)


def display_name(team_id, name, canon=None):
    """Season spelling when known, otherwise the repaired feed spelling."""
    if canon:
        hit = canon.get(f"{team_id}|{name_key(name)}")
        if hit:
            return hit
    return fix_caps(name)
