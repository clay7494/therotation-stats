# The Rotation stats data

Data files for the Stats page on [therotationvb.com](https://www.therotationvb.com/stats).

- `leaders.json`: NCAA Division I women's volleyball stat leaders (kills, assists, digs, blocks, aces), per set and totals.
- `rankings.json`: College Power Rankings, the Rotation Rating, for every NCAA Division I team (rank, rating, record, sets, move, strength of schedule, best win). See `scripts/build_rankings.py` for how the rating works.
- `bracket.json`: the NCAA tournament bracket with results, set-by-set scores, box-score stats and Rotation Rating win chances (`scripts/build_bracket.py`). The **Update bracket** workflow refreshes it every 2 minutes while matches are live during the tournament (Dec. 3-21), and the daily run refreshes the win chances with the new ratings.

## How it updates

The **Update stats** workflow (`.github/workflows/update-stats.yml`) runs every day at 7:30 AM Eastern on GitHub's servers. It downloads the NCAA box scores through yesterday with `scripts/collect_ncaa_stats.py`, rebuilds the leaders with `scripts/build_leaders.py` and the rankings with `scripts/build_rankings.py`, and commits the new `leaders.json` and `rankings.json`. The Stats page shows the new numbers a few minutes later.

To update right away, open the repo's **Actions** tab, pick **Update stats**, and click **Run workflow**. To stop the daily runs after the season, open the workflow and choose **Disable workflow**.
