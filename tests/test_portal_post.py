"""Tests for the transfer portal post generator (scripts/portal_post.py).

Run: python tests/test_portal_post.py   (pytest works too)
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

import portal_post as pp  # noqa: E402


def player(name="Test Player", team="Test U", pos="OH", m=30, sets=110, team_sets=110,
           kills=0, ae=0, ta=0, assists=0, digs=0, blocks=0, aces=0, q=True):
    return {"name": name, "team": team, "team_id": "1", "seo": "test-u", "num": "1",
            "pos": pos, "m": m, "sets": sets, "teamSets": team_sets, "q": q,
            "kills": kills, "ae": ae, "ta": ta, "assists": assists, "digs": digs,
            "blocks": blocks, "aces": aces}


def field(n=60):
    """A national field of ordinary outside hitters: 2.0-3.18 kills per set."""
    return [player(name=f"Other {i}", team=f"School {i}", kills=220 + 2 * i, ta=900, ae=150)
            for i in range(n)]


def test_hitting_percentage_uses_kills_minus_errors():
    p = player(kills=504, ae=176, ta=1258)
    assert pp.fmt_hit(pp.hit_pct(p)) == ".261"
    assert pp.fmt_hit(-0.05) == "-.050"


def test_rank_counts_only_players_ahead_per_set():
    star = player(name="Star", kills=550, ta=1200, ae=150)  # 5.0 per set
    others = field()
    assert pp.national_rank(others + [star], star, "kills") == 1
    low = others[0]
    assert pp.national_rank(others + [star], low, "kills") == 61


def test_no_rank_for_part_time_or_short_season_players():
    big = player(name="Part Time", kills=300, sets=40, q=False)  # 7.5/set in a few sets
    assert pp.national_rank(field() + [big], big, "kills") is None
    few = player(name="Few Matches", kills=100, sets=20, m=5)
    assert pp.national_rank(field() + [few], few, "kills") is None


def test_setter_leads_with_assists_and_skips_minor_kills():
    s = player(name="Set Her", pos="S", assists=1100, digs=250, kills=20, ta=60, ae=10)
    bits, _ = pp.stat_bits(s, field())
    assert bits[0].startswith("1100 assists (10.00 per set)"), bits
    assert not any("kill" in b for b in bits), bits


def test_hitting_percentage_needs_volume():
    p = player(pos="MB", blocks=120, kills=40, ta=90, ae=5)
    bits, _ = pp.stat_bits(p, field())
    assert not any("hitting" in b for b in bits), bits


def test_posts_fit_limits_and_credit_source():
    p = player(name="Kennedy Example-Longname", team="Very Long State University",
               kills=550, ta=1200, ae=150, digs=300, aces=40)
    for committed in (None, "Another Very Long Name University"):
        posts = pp.draft(p, field() + [p], committed=committed, source="@On3",
                         cls="redshirt sophomore", tag="@kennedyexamplelongname")
        for k, text in posts.items():
            assert len(text) <= pp.LIMITS[k], (k, len(text))
            assert "(via @On3)" in text
    assert "No. 1 in Division I in kills per set" in pp.draft(p, field() + [p])["instagram"]


def test_post_says_nothing_it_was_not_told():
    p = player(kills=400, ta=1000, ae=150)
    text = " ".join(pp.draft(p, field() + [p]).values())
    for word in ("senior", "junior", "sophomore", "freshman", "All-American", "via"):
        assert word not in text, word


def test_find_player_any_capitals_partial_and_suggestions():
    ps = [player(name="Emilee Hill", team="Eastern Ky."), player(name="Ava Hill", team="Iowa"),
          player(name="Mia Mcdonald", team="Iowa")]
    assert [p["team"] for p in pp.find_player(ps, "emilee hill")[0]] == ["Eastern Ky."]
    assert len(pp.find_player(ps, "Hill")[0]) == 2
    assert [p["name"] for p in pp.find_player(ps, "Hill", school="eastern")[0]] == ["Emilee Hill"]
    found, close = pp.find_player(ps, "Emilee Hil")
    assert not found and close == ["Emilee Hill"]


if __name__ == "__main__":
    tests = [(k, v) for k, v in globals().items() if k.startswith("test_")]
    failed = 0
    for name, t in tests:
        try:
            t()
            print(f"  PASS  {name}")
        except Exception as e:  # noqa: BLE001
            failed += 1
            print(f"  FAIL  {name}: {e!r}")
    print(f"\n{len(tests) - failed} passed, {failed} failed")
    sys.exit(1 if failed else 0)
