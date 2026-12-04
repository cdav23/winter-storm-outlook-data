# Winter Storm Outlook data

Feed for the **Winter Storm Outlook** GDN app (192x32). Every 30 minutes a
GitHub Actions run pulls the NWS Weather Prediction Center's winter products
from NOAA's public map service (no keys) and publishes them on the `feed`
branch:

- `national.json`: US map, hot spots, winter alert counts, WPC's Heavy Snow
  Discussion headline, cities with any risk, and the list of grid tiles.
- `t/r<R>c<C>.json`: 1x1-degree tiles of a 0.1-degree grid over the lower 48.
  Each cell holds 7 days of Winter Storm Severity Index odds (Winter Weather
  Area through Extreme), 3 days of snow/ice odds (4, 8, 12 in+ and 0.25 in
  ice) and the deterministic WSSI for days 1-3. Code layout is documented at
  the top of `model/build_feed.py`.

Sources: WPC Probabilistic WSSI, WSSI, Probabilistic Winter Precipitation
(mapservices.weather.noaa.gov), NWS active alerts (api.weather.gov), WPC
Probabilistic Heavy Snow and Icing Discussion. Lower 48 only.

Network trouble keeps the last feed (model/softfail.py); a run fails (and
emails) only after the sources have been down an hour.
