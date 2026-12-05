"""
Template engine for the reply generator.

Produces platform-sized draft replies from a match line and ranked hooks.
All functions are pure (no I/O) so they're easy to test.
"""
import hashlib

# Platform character limits
LIMITS = {"x": 280, "threads": 300, "instagram": 500, "tiktok": 150}

_QUESTIONS = [
    "Who's stopping her next round?",
    "Who stops her from here?",
    "Can anyone slow her down?",
    "Who has an answer for her?",
]


# ---------- helpers ----------

def _n(v):
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def _pct(v):
    """Format hitting percentage: .370, -.080 (no leading + for positive)."""
    f = float(v or 0)
    if f >= 1:
        return f"{f:.3f}"                        # 1.000
    if f < 0:
        return f"-.{int(round(-f * 1000)):03d}"  # -.080
    return f".{int(round(f * 1000)):03d}"


def _pick(options, seed):
    """Deterministic pseudo-random pick from a list, based on a seed string."""
    idx = int(hashlib.md5(seed.encode()).hexdigest(), 16) % len(options)
    return options[idx]


def _cap(s):
    return s[0].upper() + s[1:] if s else s


# ---------- stat line ----------

def stat_line(ml):
    """
    Build a compact stat line from a match line dict.
    Examples:
      "22 kills (+.309, 55 att), 2 aces, 15 digs"
      "44 assists, 2 aces, 10 digs"
      "3 blocks, 8 kills, 12 digs"
    """
    kills    = int(_n(ml.get("kills")))
    errors   = int(_n(ml.get("attackErrors")))
    attempts = int(_n(ml.get("attackAttempts")))
    hit_pct  = (kills - errors) / attempts if attempts else _n(ml.get("hittingPercentage"))
    assists  = int(_n(ml.get("assists")))
    aces     = int(_n(ml.get("serviceAces")))
    digs     = int(_n(ml.get("digs")))
    bs       = _n(ml.get("blockSolos"))
    ba       = _n(ml.get("blockAssists"))
    blocks   = bs + 0.5 * ba

    def n_of(v, word):  # "1 kill", "2 kills", "1.5 blocks"
        return f"{v} {word}" + ("" if v == 1 else "s")

    parts = []
    if attempts >= 10:
        parts.append(f"{n_of(kills, 'kill')} ({_pct(hit_pct)}, {attempts} att)")
    elif kills > 0:
        parts.append(n_of(kills, "kill"))
    if assists >= 10:
        parts.append(f"{assists} assists")
    if aces > 0:
        parts.append(f"{aces} ace{'s' if aces != 1 else ''}")
    if digs > 0:
        parts.append(n_of(digs, "dig"))
    if blocks > 0:
        label = f"{blocks:.1f}" if blocks % 1 else str(int(blocks))
        parts.append(f"{label} block" + ("" if blocks == 1 else "s"))
    return ", ".join(parts)


# ---------- per-hook sentence builders ----------

def _build_sentence(name, ml, hook):
    """
    Return a 1-2 sentence string keyed to the hook stat.
    Follows the template patterns from the handoff doc.
    """
    kills    = int(_n(ml.get("kills")))
    digs     = int(_n(ml.get("digs")))
    assists  = int(_n(ml.get("assists")))
    attempts = int(_n(ml.get("attackAttempts")))
    hit_pct  = _n(ml.get("hittingPercentage"))
    aces     = int(_n(ml.get("serviceAces")))
    bs       = _n(ml.get("blockSolos"))
    ba       = _n(ml.get("blockAssists"))
    blocks   = bs + 0.5 * ba

    stat = hook.stat

    if stat in ("kills", "kills_per_set"):
        pct = f"{_pct(hit_pct)}" if attempts >= 10 else ""
        base = f"{name}: {kills} kills"
        if pct:
            base += f" ({pct})"
        if digs >= 10:
            base += f", {digs} digs"
        elif aces > 0:
            base += f", {aces} ace{'s' if aces != 1 else ''}"
        return f"{base}\n\n{_cap(hook.text)}."

    if stat == "hitting_pct":
        avg = hook.text.split("season avg ")[-1].rstrip(")")
        pct_str = f"{_pct(hit_pct)}"
        base = f"{name} hit {pct_str} tonight. Season average: {avg}."
        if kills >= 10:
            base = f"{name}: {kills} kills on {pct_str}. Season average: {avg}."
        return base

    if stat == "digs":
        base = f"{name}: {digs} digs"
        if kills >= 10:
            base += f", {kills} kills"
        elif assists >= 10:
            base += f", {assists} assists"
        return f"{base}\n\n{_cap(hook.text)}."

    if stat == "assists":
        base = f"{name}: {assists} assists"
        if digs >= 10:
            base += f", {digs} digs"
        elif aces > 0:
            base += f", {aces} ace{'s' if aces != 1 else ''}"
        return f"{base}\n\n{_cap(hook.text)}."

    if stat == "blocks":
        label = f"{blocks:.1f}" if blocks % 1 else str(int(blocks))
        base = f"{name}: {label} blocks"
        if kills >= 10:
            base += f", {kills} kills"
        return f"{base}\n\n{_cap(hook.text)}."

    if stat == "double_double":
        return f"{hook.text.split('(')[0].strip()} for {name}. {_cap('(' + hook.text.split('(')[1])}."

    if stat == "triple_double":
        return f"{_cap(hook.text)} for {name}."

    # fallback
    return f"{name}: {stat_line(ml)}\n\n{_cap(hook.text)}."


# ---------- public API ----------

def draft_all(player_name, school, ml, hooks, opponent=None, seed=None):
    """
    Return dict with keys: x, threads, instagram, tiktok.

    player_name  – full name as it appears on the official roster
    school       – short school name (e.g. "North Carolina")
    ml           – match line dict (CSV field names)
    hooks        – list of Hook namedtuples from hooks.find_hooks(), sorted by priority
    opponent     – opponent team name (optional, used for context)
    seed         – string for deterministic template rotation (defaults to player_name)
    """
    seed = seed or player_name

    if not hooks:
        line = f"{player_name} ({school}): {stat_line(ml)}"
        return {p: line[:LIMITS[p]] for p in LIMITS}

    top = hooks[0]
    second = hooks[1] if len(hooks) > 1 else None

    sentence = _build_sentence(player_name, ml, top)
    opp_note = f" vs. {opponent}" if opponent else ""

    # ── X ──────────────────────────────────────────────────────────────────
    # Insert school + opponent on the first line, before the double-newline break
    if "\n\n" in sentence:
        first, rest = sentence.split("\n\n", 1)
        x_body = f"{first} ({school}{opp_note})\n\n{rest}"
    else:
        x_body = f"{sentence} ({school}{opp_note})"

    q = _pick(_QUESTIONS, seed + "q")
    if len(x_body) + 1 + len(q) <= LIMITS["x"]:
        x_body += " " + q

    x_draft = x_body[:LIMITS["x"]]

    # ── Threads (~300 chars) ───────────────────────────────────────────────
    t_body = x_body
    if second:
        extra = f" Also: {second.text}."
        if len(t_body) + len(extra) <= LIMITS["threads"]:
            t_body += extra
    threads_draft = t_body[:LIMITS["threads"]]

    # ── Instagram (1-2 short lines, no school context needed) ─────────────
    ig_draft = sentence[:LIMITS["instagram"]]

    # ── TikTok (1 line fun-fact) ───────────────────────────────────────────
    tiktok_draft = f"Fun fact: {_cap(top.text)}."[:LIMITS["tiktok"]]

    return {
        "x": x_draft,
        "threads": threads_draft,
        "instagram": ig_draft,
        "tiktok": tiktok_draft,
    }
