# The Rotation stats data

Data files for the Stats page on [therotationvb.com](https://www.therotationvb.com/stats).

- `leaders.json`: NCAA Division I women's volleyball stat leaders (kills, assists, digs, blocks, aces), per set and totals.
- `rankings.json`: College Power Rankings, the Rotation Rating, for every NCAA Division I team (rank, rating, record, sets, move, strength of schedule, best win). See `scripts/build_rankings.py` for how the rating works.
- `pro_leaders.json`: LOVB Pro stat leaders (kills, assists, digs, blocks, aces), per set and totals, regular season only. Same layout as `leaders.json`; the Stats page's **Pro** tab reads it. See "LOVB Pro" below.
- `mlv_leaders.json`: Major League Volleyball stat leaders, same layout as `pro_leaders.json`. Collection is switched off for now; see "Major League Volleyball" below.
- `bracket.json`: the NCAA tournament bracket with results, set-by-set scores, box-score stats and Rotation Rating win chances (`scripts/build_bracket.py`). The **Update bracket** workflow refreshes it every 2 minutes while matches are live during the tournament (Dec. 3-21), and the daily run refreshes the win chances with the new ratings.

## How it updates

The **Update stats** workflow (`.github/workflows/update-stats.yml`) runs every day at 5:30 AM Eastern on GitHub's servers. It downloads the NCAA box scores through yesterday with `scripts/collect_ncaa_stats.py`, rebuilds the leaders with `scripts/build_leaders.py` and the rankings with `scripts/build_rankings.py`, and commits the new `leaders.json` and `rankings.json`. The Stats page shows the new numbers a few minutes later.

To update right away, open the repo's **Actions** tab, pick **Update stats**, and click **Run workflow**. To stop the daily runs after the season, open the workflow and choose **Disable workflow**.

## LOVB Pro

LOVB's stats are recorded by VolleyStation and built into lovb.com's own pages. There's no public stats feed, so `scripts/collect_lovb_stats.py` reads the season schedule page (`lovb.com/2027/schedule`) and each finished match's page, which carries a player-by-player box score. `scripts/build_pro_leaders.py` turns those rows into `pro_leaders.json`.

- **Regular season only.** Playoff and championship matches are kept in the data but left off the leaders, the way LOVB's own season totals leave them off.
- **Golden sets don't count.** A golden set is the tiebreak set to 15 that decides some matches; LOVB keeps its stats separate.
- **Blocks** are LOVB's block points. LOVB doesn't split solo and assisted blocks the way the NCAA does.
- Checked against the 2026 season: the totals for kills, assists, digs, blocks and aces match LOVB's official season totals for all six teams.

**Currently switched off** (`LOVB_ENABLED: "false"` in `.github/workflows/update-stats.yml`) while we ask LOVB for permission: lovb.com's terms of use forbid automated collection without its OK. Set it to `"true"` to turn it back on. While it's off, `pro_leaders.json` stays as it is and the Pro tab shows "The LOVB Pro season opens December 16."

When on, the daily **Update stats** run does this too, in its own step so a lovb.com problem never holds up the college stats. To run it by hand:

```
python3 scripts/collect_lovb_stats.py --season 2027
python3 scripts/build_pro_leaders.py --season 2027
cp site/pro_leaders.json pro_leaders.json
```

For a new season, change `LOVB_SEASON` in `.github/workflows/update-stats.yml` to the year lovb.com uses in the schedule address (the 2027 season starts in December 2026).

## Major League Volleyball

MLV's stats are recorded by VolleyStation, like LOVB's, and served as JSON by mlvb.com's own site (provolleyball.com now redirects there): the same data its Statistics page shows. `scripts/collect_mlv_stats.py` reads the season's match list and each finished match's player-by-player stats sheet, and writes the same CSV layout as the LOVB collector. `scripts/build_pro_leaders.py --league mlv` turns those rows into `mlv_leaders.json`.

- **Regular season only.** Playoff matches (titled by seed, like "No. 1 Indy Ignite vs. No. 4 Omaha Supernovas", and the "MLV Championship") and the All-Star Match are kept in the data but left off the leaders, the way MLV's own season totals leave them off.
- **Blocks** are VolleyStation's block points, as with LOVB.
- Checked against the 2026 season: for 103 of 135 players, kills, assists, digs, blocks, aces and sets match MLV's own season totals exactly. The 28 Atlanta and Columbus players are short by one match: mlvb.com has no box score for Atlanta at Columbus on May 3, 2026. The other 4 differences are small and come from MLV's totals (two players traded mid-season, Morgan Hentz and Elena Oglivie, and two reserves).

**Currently switched off** (`MLV_ENABLED: "false"` in `.github/workflows/update-stats.yml`) while we ask MLV for permission: the Terms of Service linked from mlvb.com's footer (WMT Digital's, the company that runs the site) allow personal, noncommercial use only and forbid automated data collection without written permission. Set it to `"true"` to turn it on. The 2027 season opens January 7, 2027.

When on, the daily **Update stats** run does this in its own step, so an mlvb.com problem never holds up the other stats. To run it by hand:

```
python3 scripts/collect_mlv_stats.py --season 2027
python3 scripts/build_pro_leaders.py --league mlv --season 2027
cp site/mlv_leaders.json mlv_leaders.json
```

For a new season, change `MLV_SEASON` in the workflow to the season year mlvb.com uses (the 2027 season starts in January 2027).
