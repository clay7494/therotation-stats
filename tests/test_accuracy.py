"""Accuracy tests for the stat pages.

Each test pins down a rule that keeps a wrong name or number off the site.
The daily stats run runs these before it publishes anything; if one fails, nothing is published.

Run: python tests/test_accuracy.py   (pytest works too)
"""
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

from names import canonical_names, display_name, fix_caps, name_key  # noqa: E402


def row(player="Test Player", team_id="1", team_seo="test", game_id="g", date="2026-10-01",
        kills=0, errors=0, attempts=0, hit=0.0, digs=0, assists=0, aces=0,
        bs=0, ba=0, sets=4):
    return {"player": player, "team_id": team_id, "team": "Test", "team_seo": team_seo,
            "game_id": game_id, "date": date, "position": "OH",
            "kills": kills, "attackErrors": errors, "attackAttempts": attempts,
            "hittingPercentage": hit, "digs": digs, "assists": assists,
            "serviceAces": aces, "blockSolos": bs, "blockAssists": ba, "gamesPlayed": sets}


# ── Names ─────────────────────────────────────────────────────────────────────

def test_name_key_ignores_feed_capitals_and_hyphens():
    assert name_key("Claire Little chambers") == name_key("Claire Little Chambers")
    assert name_key("Trinity Shadd-ceres") == name_key("Trinity Shadd-Ceres")
    assert name_key("Leah Mcdonald") == name_key("Leah McDonald")
    assert name_key("Ava Smith") != name_key("Ava Smyth")


def test_garbled_accents_are_repaired():
    garbled = "Teodora Kri\u00e4\x8dkovi\u00e4\x87"
    assert name_key(garbled) == name_key("Teodora Kričković")
    assert fix_caps(garbled) == "Teodora Kričković"
    assert canonical_names([row(player=garbled)])[("1", name_key(garbled))] == "Teodora Kričković"
    assert name_key("José Núñez") == "josé núñez"  # real accents untouched


def test_canonical_spelling_prefers_capitals_then_frequency():
    rows = ([row(player="Leah McDonald")] * 5 + [row(player="Leah Mcdonald")] * 9
            + [row(player="Albertine van der Goot")] * 30 + [row(player="Albertine Van der goot")])
    canon = canonical_names(rows)
    assert canon[("1", name_key("leah mcdonald"))] == "Leah McDonald"
    assert canon[("1", name_key("albertine van der goot"))] == "Albertine van der Goot"


def test_fix_caps_for_names_never_seen_before():
    assert fix_caps("Trinity Shadd-ceres") == "Trinity Shadd-Ceres"
    assert fix_caps("Katherine St. john") == "Katherine St. John"
    assert fix_caps("Kelli jo Burgess") == "Kelli Jo Burgess"
    assert fix_caps("Albertine van der Goot") == "Albertine van der Goot"
    assert display_name("7", "Claire Little chambers",
                        {"7|claire little chambers": "Claire Little Chambers"}) == "Claire Little Chambers"


# ── LOVB Pro ──────────────────────────────────────────────────────────────────

import collect_lovb_stats as lovb  # noqa: E402
import build_pro_leaders  # noqa: E402

LOVB_GAME = {"gameSlug": "270101-atl-mad", "startDate": "2027-01-02T01:00:00.000Z",
             "tag": "Head-to-head",
             "host": {"name": "Madison", "slug": "lovb-madison-volleyball"},
             "guest": {"name": "Atlanta", "slug": "lovb-atlanta-volleyball"}}


def _lovb_row(rid, aid, slug, opp_slug, sets, kills, team_ref=None, opp_ref=None):
    team = team_ref or {"id": "1", "slug": "x", "name": "x"}
    opp = opp_ref or {"id": "2", "slug": opp_slug, "name": "x"}
    return {"id": rid, "athlete": {"id": aid, "slug": slug, "pro_team": team}, "opponent": opp,
            "sets_played": sets, "attack_kills": kills, "attack_e": 1, "attack_att": 10,
            "setting_assist": "$undefined", "serving_ace": 1, "defense_digs": 2, "block_blks": 1}


def _lovb_page(rows, ended=True, golden=0):
    """A minimal lovb.com match page: the data travels in self.__next_f.push chunks."""
    snap = {"hasEnded": ended,
            "gameStats": {"set1_host": 25, "set1_guest": 20, "set2_host": 25, "set2_guest": 23,
                          "set3_host": 20, "set3_guest": 25, "set4_host": 25, "set4_guest": 22,
                          "set5_host": "$undefined", "set5_guest": "$undefined",
                          "golden_set_host": golden, "golden_set_guest": 0},
            "boxScore": {"mainMatch": rows, "goldenSet": [_lovb_row("9", "7", "golden-only",
                                                                    "lovb-atlanta-volleyball", 1, 99)]},
            "boxScoreAthleteDisplayByAthleteId": {
                "7": {"fullName": "Kaisa  Alanko", "position": "Setter"},
                "8": {"fullName": "Ana Ruiz", "position": "Outside Hitter"}}}
    text = json.dumps(snap)
    half = len(text) // 2  # split mid-object, as the real pages do
    return "".join(f'<script>self.__next_f.push([1,{json.dumps(part)}])</script>'
                   for part in (text[:half], text[half:]))


def test_lovb_box_score_main_match_only_and_teams_from_opponent():
    rows = [_lovb_row("1", "7", "kaisa-alanko", "lovb-atlanta-volleyball", 4, 3),
            _lovb_row("2", "8", "ana-ruiz", "lovb-madison-volleyball", 4, 20),
            _lovb_row("3", "8", "bench", "lovb-madison-volleyball", 0, 0)]
    out = lovb.parse_match(_lovb_page(rows, golden=15), "270101-atl-mad", LOVB_GAME)
    players = {p["player"]: p for p in out["players"]}
    assert set(players) == {"Kaisa Alanko", "Ana Ruiz"}  # bench player and golden set left out
    assert players["Kaisa Alanko"]["team"] == "Madison" and players["Kaisa Alanko"]["position"] == "S"
    assert players["Ana Ruiz"]["team"] == "Atlanta" and players["Ana Ruiz"]["kills"] == 20
    assert players["Ana Ruiz"]["assists"] == 0  # "$undefined" reads as 0
    m = out["match"]
    assert (m["host_sets"], m["guest_sets"], m["sets_played"], m["golden_set"]) == (3, 1, 4, True)
    assert m["date"] == "2027-01-01" and m["stage"] == "regular"  # 8 PM Eastern, Jan. 1


def test_lovb_unfinished_match_is_skipped():
    rows = [_lovb_row("1", "7", "kaisa-alanko", "lovb-atlanta-volleyball", 2, 3)]
    assert lovb.parse_match(_lovb_page(rows, ended=False), "s", LOVB_GAME) is None


def test_lovb_repeated_objects_are_followed():
    ref = "$19:props:children:2:props:initialSnapshot:boxScore:mainMatch:0:opponent"
    rows = [_lovb_row("1", "7", "kaisa-alanko", "lovb-atlanta-volleyball", 4, 3),
            _lovb_row("2", "8", "ana-ruiz", None, 4, 5, opp_ref=ref)]
    out = lovb.parse_match(_lovb_page(rows), "s", LOVB_GAME)
    assert [p["team"] for p in out["players"]] == ["Madison", "Madison"]


def test_lovb_playoffs_are_postseason():
    assert lovb.stage({"tag": "LOVB Playoffs"}) == "postseason"
    assert lovb.stage({"tag": "LOVB Championship"}) == "postseason"
    assert lovb.stage({"tag": "LOVB Classic"}) == "regular"
    assert lovb.stage({"tag": "Head-to-head"}) == "regular"


def test_pro_leaders_regular_season_and_qualifying():
    import csv
    with tempfile.TemporaryDirectory() as tmp:
        old = build_pro_leaders.DATA_DIR
        build_pro_leaders.DATA_DIR = Path(tmp)
        try:
            folder = Path(tmp) / "2027"
            folder.mkdir()
            ms = [{"date": "2027-01-0%d" % i, "match": "m%d" % i, "stage": st, "tag": "",
                   "host": "Madison", "guest": "Atlanta", "host_sets": 3, "guest_sets": 1,
                   "sets_played": 4, "golden_set": False}
                  for i, st in ((1, "regular"), (2, "regular"), (3, "postseason"))]
            def pr(match, stage, aid, name, sets, kills):
                return {"date": "", "match": match, "stage": stage, "team": "Madison",
                        "team_slug": "", "opponent": "Atlanta", "athlete_id": aid, "player": name,
                        "position": "OH", "sets": sets, **{c: 0 for c in lovb.FIELDS}, "kills": kills}
            ps = [pr("m1", "regular", 1, "Starter", 4, 20), pr("m2", "regular", 1, "Starter", 4, 20),
                  pr("m3", "postseason", 1, "Starter", 4, 50),
                  pr("m1", "regular", 2, "Sub", 2, 12)]  # 6 kills a set, but 2 of 8 sets
            for name, cols, rows in (("matches.csv", lovb.MATCH_COLUMNS, ms),
                                     ("player_stats.csv", lovb.PLAYER_COLUMNS, ps)):
                with open(folder / name, "w", newline="") as f:
                    w = csv.DictWriter(f, fieldnames=cols)
                    w.writeheader()
                    w.writerows(rows)
            d = build_pro_leaders.build("2027")
        finally:
            build_pro_leaders.DATA_DIR = old
    kills = d["boards"]["kills"]
    assert d["matches"] == 2
    assert [(p["name"], p["v"]) for p in kills["total"]] == [("Starter", 40), ("Sub", 12)]
    assert [p["name"] for p in kills["perSet"]] == ["Starter"]



# ── LOVB Pro via volleydata (pyvolleydata's files) ─────────────────────────────

import collect_volleydata as vd  # noqa: E402


def _vd_row(match_id, when, team, name, set_no, kills=0, digs=0, libero=False):
    return {"match_id": match_id, "match_datetime": when, "team_name": team,
            "player_name": name, "set_number": str(set_no), "is_libero": str(libero),
            "attack_kills": str(float(kills)), "successful_digs": str(float(digs)),
            "assists": "", "serve_aces": "1.0", "block_points": "0.0"}


def test_volleydata_sets_add_up_per_match_and_season_by_date():
    schedule = [
        {"match_id": "1", "home_team": "Austin", "away_team": "Nebraska", "phase": "Week 1",
         "home_team_set_wins": "3", "away_team_set_wins": "1"},
        {"match_id": "2", "home_team": "Madison", "away_team": "Atlanta", "phase": "Week 17",
         "home_team_set_wins": "3", "away_team_set_wins": "0"},
        {"match_id": "3", "home_team": "Austin", "away_team": "Houston", "phase": "Week 3",
         "home_team_set_wins": "0", "away_team_set_wins": "0"},  # not played yet
        {"match_id": "4", "home_team": "Austin", "away_team": "Houston", "phase": "Week 18",
         "home_team_set_wins": "3", "away_team_set_wins": "2"},
        {"match_id": "0", "home_team": "Austin", "away_team": "Houston", "phase": "Week 9",
         "home_team_set_wins": "3", "away_team_set_wins": "2"},  # last season
    ]
    players = [
        # 8 PM Eastern Dec. 16, 2026 is 01:00 UTC Dec. 17: still Dec. 16, 2027 season
        _vd_row("1", "2026-12-17T01:00:00.000Z", "LOVB Austin", "Ana  Ruiz", 1, kills=5),
        _vd_row("1", "2026-12-17T01:00:00.000Z", "LOVB Austin", "Ana  Ruiz", 2, kills=7, digs=2),
        _vd_row("1", "2026-12-17T01:00:00.000Z", "LOVB Nebraska", "Lia Ko", 1, digs=4, libero=True),
        _vd_row("2", "2027-04-12T01:00:00.000Z", "LOVB Madison", "Mo Lee", 1, kills=3),  # Apr. 11 ET
        _vd_row("4", "2027-04-20T00:00:00.000Z", "LOVB Austin", "Ana  Ruiz", 1, kills=9),
        _vd_row("0", "2026-02-01T00:00:00.000Z", "LOVB Austin", "Ana  Ruiz", 1, kills=40),
    ]
    matches, rows = vd.convert(schedule, players, "2027")
    assert [(m["date"], m["stage"]) for m in matches] == [
        ("2026-12-16", "regular"), ("2027-04-11", "regular"), ("2027-04-19", "postseason")]
    ana = [r for r in rows if r["player"] == "Ana Ruiz"]
    assert [(r["team"], r["sets"], r["kills"], r["digs"]) for r in ana] == [
        ("Austin", 2, 12, 2), ("Austin", 1, 9, 0)]
    assert ana[0]["opponent"] == "Nebraska" and ana[0]["assists"] == 0
    lia = next(r for r in rows if r["player"] == "Lia Ko")
    assert lia["team"] == "Nebraska" and lia["position"] == "L"


def test_volleydata_needs_a_regular_season_end_date():
    try:
        vd.convert([], [], "2031")
    except SystemExit as e:
        assert "REGULAR_SEASON_END" in str(e)
    else:
        raise AssertionError("expected a clear error for an unknown season")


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
