"""Accuracy tests for the reply drafts and stat pages.

Each test pins down a wrong claim that reached a draft (Dec. 4, 2026) or a rule
that keeps one from happening. The daily stats run runs these before it
publishes anything; if one fails, nothing is published.

Run: python tests/test_accuracy.py   (pytest works too)
"""
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

import scanner  # noqa: E402
from hooks import find_hooks  # noqa: E402
from names import canonical_names, display_name, fix_caps, name_key  # noqa: E402


def row(player="Test Player", team_id="1", team_seo="test", game_id="g", date="2026-10-01",
        kills=0, errors=0, attempts=0, hit=0.0, digs=0, assists=0, aces=0,
        bs=0, ba=0, sets=4):
    return {"player": player, "team_id": team_id, "team": "Test", "team_seo": team_seo,
            "game_id": game_id, "date": date, "position": "OH",
            "kills": kills, "attackErrors": errors, "attackAttempts": attempts,
            "hittingPercentage": hit, "digs": digs, "assists": assists,
            "serviceAces": aces, "blockSolos": bs, "blockAssists": ba, "gamesPlayed": sets}


def stats(hooks):
    return {h.stat: h.text for h in hooks}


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


# ── Season highs ──────────────────────────────────────────────────────────────

def test_no_season_high_when_history_incomplete():
    ml = row(game_id="t1", date="2026-12-04", kills=24, attempts=55)
    hooks = find_hooks(ml, [ml, row(game_id="r1", kills=14)], history_ok=False)
    assert not any(h.priority in (3, 4, 6) for h in hooks), hooks
    assert "of the season" not in " ".join(h.text for h in hooks)


def test_later_matches_dont_count_as_history():
    ml = row(game_id="g1", date="2026-10-01", kills=20)
    later = row(game_id="g2", date="2026-11-01", kills=25)
    earlier = row(game_id="g0", date="2026-09-01", kills=12)
    assert "kills" in stats(find_hooks(ml, [earlier, ml, later]))


def test_streak_needs_tonight_too():
    prev = [row(game_id=f"g{i}", date=f"2026-10-0{i}", kills=22) for i in range(1, 4)]
    ml = row(game_id="g9", date="2026-10-09", kills=12)
    assert not any(h.priority == 4 for h in find_hooks(ml, prev + [ml]))


# ── Tournament leader ────────────────────────────────────────────────────────

def test_tournament_total_counts_tonight_once():
    # Rakhmanchik: one tournament match, 32 kills. The draft said "64 total".
    ml = row(player="Ksenia Rakhmanchik", game_id="t1", date="2026-12-04", kills=32, attempts=79)
    other = row(player="Someone Else", team_id="2", game_id="t0", date="2026-12-03", kills=30)
    hooks = find_hooks(ml, [ml], tourney_log=[ml, other])
    assert stats(hooks)["kills"] == "tournament kills leader (32 total)" or \
        any(h.text == "tournament kills leader (32 total)" for h in hooks), hooks


def test_tournament_total_joins_name_spellings():
    ml = row(player="Claire Little Chambers", game_id="t2", date="2026-12-04", kills=20)
    earlier = row(player="Claire Little chambers", game_id="t1", date="2026-12-03", kills=15)
    rival = row(player="Rival", team_id="2", game_id="t1", date="2026-12-03", kills=30)
    hooks = find_hooks(ml, [ml], tourney_log=[ml, earlier, rival])
    assert any(h.text == "tournament kills leader (35 total)" for h in hooks), hooks


def test_no_tournament_leader_when_box_score_missing():
    ml = row(game_id="t1", date="2026-12-04", kills=32)
    assert not any(h.priority == 5 for h in find_hooks(ml, [ml], tourney_log=[ml], tourney_ok=False))


# ── Double-doubles ────────────────────────────────────────────────────────────

def test_blocks_under_ten_are_not_a_double_double():
    # Draft said "double-double (32 kills, 4.0 blocks)": not a double-double.
    ml = row(game_id="t1", date="2026-12-04", kills=32, bs=2, ba=4)
    assert not any(h.stat in ("double_double", "triple_double") for h in find_hooks(ml, [ml]))


def test_ten_assists_count_toward_a_double_double():
    ml = row(game_id="t1", date="2026-12-04", kills=15, assists=12)
    assert any(h.stat == "double_double" for h in find_hooks(ml, [ml]))


def test_triple_double_lists_every_leg():
    ml = row(game_id="t1", date="2026-12-04", kills=15, digs=20, assists=32)
    t = stats(find_hooks(ml, [ml]))["triple_double"]
    assert t == "triple-double: 15 kills, 32 assists, 20 digs", t


# ── Season averages are season totals ───────────────────────────────────────

def test_season_hitting_average_uses_totals():
    # Per-match average of .500 and .000 is .250; the real season figure is
    # (10+2-0-2)/(20+40) = .167. Tonight's .300 is 1.8x the real one.
    prev = [row(game_id="g1", date="2026-10-01", kills=10, errors=0, attempts=20, hit=0.5),
            row(game_id="g2", date="2026-10-02", kills=2, errors=2, attempts=40, hit=0.0)]
    ml = row(game_id="g3", date="2026-10-03", kills=12, errors=3, attempts=30, hit=0.300)
    t = stats(find_hooks(ml, prev + [ml])).get("hitting_pct", "")
    assert t == "hit .300 tonight (season avg .167)", t


def test_kills_per_set_average_uses_totals():
    prev = [row(game_id="g1", date="2026-10-01", kills=12, sets=3),
            row(game_id="g2", date="2026-10-02", kills=10, sets=5)]
    ml = row(game_id="g3", date="2026-10-03", kills=20, sets=4)
    t = stats(find_hooks(ml, prev + [ml])).get("kills_per_set", "")
    assert t == "5.0 kills/set tonight (season avg 2.8)", t


def test_stat_line_grammar():
    from templates import stat_line
    line = stat_line(row(kills=30, errors=10, attempts=69, digs=1, bs=1, ba=0))
    assert line == "30 kills (.290, 69 att), 1 dig, 1 block", line


def test_hitting_format():
    from templates import _pct
    assert (_pct(0.29), _pct(-0.08), _pct(1.0), _pct(0)) == (".290", "-.080", "1.000", ".000")


# ── Whole scanner, on the two wrong Dec. 4 drafts ───────────────────────────

def _scan(player_rows, missing=()):
    tmp = Path(tempfile.mkdtemp())
    (tmp / "bracket.json").write_text(json.dumps({"games": [
        {"state": "final", "date": "12/04/2026", "url": "/game/t2",
         "teams": [{"seo": "creighton", "name": "Creighton"}, {"seo": "wisconsin", "name": "Wisconsin"}]}]}))
    (tmp / "missing.json").write_text(json.dumps(list(missing)))
    import csv
    with (tmp / "ps.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(player_rows[0]))
        w.writeheader()
        w.writerows(player_rows)
    scanner.BRACKET, scanner.STATS_CSV, scanner.MISSING = tmp / "bracket.json", tmp / "ps.csv", tmp / "missing.json"
    by_player, tourney = scanner.load_all_stats()
    return scanner.scan_date("2026-12-04", by_player, tourney, 8)


def _creighton_season(tonight_name):
    rows = [row(player="Trinity Shadd-Ceres", team_id="5", team_seo="creighton", game_id=f"r{i}",
                date=f"2026-09-{i + 10:02d}", kills=29 if i == 3 else 12, attempts=40, sets=4)
            for i in range(1, 11)]
    # The feed's lowercase spelling also showed up in the Dec. 3 match, so the
    # old code saw a one-match "season" (14 kills) and called 24 a season high.
    rows.append(row(player=tonight_name, team_id="5", team_seo="creighton", game_id="t1",
                    date="2026-12-03", kills=14, attempts=40, sets=4))
    rows.append(row(player=tonight_name, team_id="5", team_seo="creighton", game_id="t2",
                    date="2026-12-04", kills=24, attempts=55, digs=12, sets=5))
    return rows


def test_scanner_no_false_season_high_from_spelling_change():
    drafts = _scan(_creighton_season("Trinity Shadd-ceres"))
    assert drafts, "expected a draft"
    d = drafts[0]
    assert d["player"] == "Trinity Shadd-ceres" or name_key(d["player"]) == name_key("Trinity Shadd-Ceres")
    assert "season-high" not in json.dumps(d), d["hooks"]


def test_scanner_holds_back_claims_when_box_score_missing():
    rows = _creighton_season("Trinity Shadd-Ceres")
    rows[-1]["kills"] = 35  # would be a season high
    drafts = _scan(rows, missing=[{"game_id": "r99", "date": "2026-09-30", "teams": ["creighton"]}])
    assert drafts and "season-high" not in json.dumps(drafts[0]), drafts[0]["hooks"] if drafts else None
    drafts = _scan(rows)
    assert "season-high 35 kills" in json.dumps(drafts[0]["hooks"])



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
