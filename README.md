# 📍 Geo-Group Discord Bot

A Discord bot that automatically clusters server members into local groups based on their ZIP code — no arbitrary towns, no confusing ZIPs, no counties that are too big. Just people near each other.

---

## How It Works

1. Members run `/zip` and enter their ZIP code.
2. The bot confirms the location and stores their lat/lon.
3. When enough users register (default: 2+), the bot runs a DBSCAN clustering algorithm on everyone's coordinates.
4. Groups get a unique **channel** and **role** with a fun name like `#📍-cobalt-harbor`.
5. A welcome message with a **Massachusetts map** showing the group's center and radius is posted.
6. When groups are recalculated (someone joins/leaves), old channels enter **7-day archive mode** before being deleted.

---

## Setup

### 1. Install Dependencies

```bash
pip install -r requirements.txt
```

### 2. Configure the Bot

Edit `config.py` or set environment variables:

| Variable | Description |
|---|---|
| `DISCORD_TOKEN` | Your bot token from [Discord Developer Portal](https://discord.com/developers/applications) |
| `DB_PATH` | Path to SQLite DB file (default: `geo_bot.db`) |
| `GAZETTEER_PATH` | Path to your Census ZCTA gazetteer file |

### 3. Place the Gazetteer File

Put `2025_Gaz_zcta_national.txt` in the same directory as the bot (or set `GAZETTEER_PATH`).

Download it from: https://www.census.gov/geographies/reference-files/time-series/geo/gazetteer-files.html

### 4. Discord Bot Permissions

Your bot needs these permissions:
- `Manage Roles`
- `Manage Channels`
- `Send Messages`
- `Read Messages/View Channels`
- `Embed Links`
- `Attach Files`
- `Ban Members` (honeypot feature)

And these **Privileged Gateway Intents** (enable in Developer Portal):
- `Server Members Intent`

### 5. Run the Bot

```bash
DISCORD_TOKEN=your_token_here python bot.py
```

---

## Commands

| Command | Description |
|---|---|
| `/zip <zipcode>` | Register or update your ZIP code |

---

## Clustering Details

- Uses **DBSCAN** — no need to specify number of clusters in advance
- Minimum group size: **user set**
- Maximum group size: **user set** (larger groups split with k-means)
- Isolated users are merged into the nearest valid cluster
- ZIP changes are **throttled to once every 7 days** to prevent trolling
- KNN handles making distinct groups

---

## Tuning

Adjust these in `config.py`:

```python
MIN_GROUP_SIZE = 3      # Min users per group
MAX_GROUP_SIZE = 12     # Max users per group
```

And in `clustering.py`:

```python
eps_km = 80.0           # DBSCAN radius — increase for more spread-out groups -- DEPRECATED, autocalculated
```

---

## File Structure

```
geo-bot/
├── bot.py              # Main bot — commands, events, group lifecycle
├── clustering.py       # DBSCAN + k-means grouping logic
├── db.py               # SQLite database layer
├── zipcode.py          # Gazetteer ZIP → lat/lon lookup
├── map_gen.py          # Massachusetts map image generator
├── config.py           # All configuration in one place
├── requirements.txt    # Python Requirements
└── 2025_Gaz_zcta_national.txt # Zip code table
```
