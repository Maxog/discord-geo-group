import os

# ── Discord ──────────────────────────────────────────────────────────────────
DISCORD_TOKEN = os.getenv("DISCORD_TOKEN", "INSERT_DISCORD_TOKEN_HERE")

# ── Paths ────────────────────────────────────────────────────────────────────
DB_PATH = os.getenv("DB_PATH", "geo_bot.db")
GAZETTEER_PATH = os.getenv("GAZETTEER_PATH", "2025_Gaz_zcta_national.txt")

# ── Grouping ─────────────────────────────────────────────────────────────────
MIN_GROUP_SIZE = 2      # Minimum users per cluster
MAX_GROUP_SIZE = 5     # Soft cap — clusters are split if they exceed this

# Maximum radius of a group in km (~25 miles). This is the primary knob —
# eps (DBSCAN search radius) is derived automatically as MAX_RADIUS_KM * 0.6
# so DBSCAN does tight initial clustering and the radius-split pass cleans up the rest.
MAX_RADIUS_KM = 15.0

# Density preference (1–5). Higher = DBSCAN demands more neighbors before forming
# a cluster core, producing tighter/denser groups and pushing outliers to "waiting"
# until enough nearby users join. Default 2 is a good balance.
#   1 = very loose, almost any nearby pair clusters
#   3 = moderate — prefers denser pockets
#   5 = strict — only forms groups where people are genuinely concentrated
DENSITY = 1

ZIP_CHANGE_COOLDOWN_DAYS = 7

# ── Discord Structure ─────────────────────────────────────────────────────────
CATEGORY_NAME = "📍 Local Groups"

# ── Map ───────────────────────────────────────────────────────────────────────
# Currently only supports Massachusetts Zip Code Boundaries
MA_BOUNDS = {
    "min_lat": 41.2,
    "max_lat": 42.9,
    "min_lon": -73.5,
    "max_lon": -69.9,
}
