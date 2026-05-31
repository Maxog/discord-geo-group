"""
Generates a map image showing a group's center and radius.
Fetches OpenStreetMap tiles over HTTP and stitches them together —
no system libraries, no PROJ, no contextily. Just requests + Pillow.
"""

import logging
import math
import io
import tempfile
from typing import Optional

import requests
from PIL import Image, ImageDraw, ImageFont

log = logging.getLogger(__name__)

TILE_SIZE = 256  # OSM tile pixels
USER_AGENT = "GeoGroupDiscordBot/1.0"


# ── Tile math ─────────────────────────────────────────────────────────────────

def _lat_lon_to_tile(lat, lon, zoom):
    """Return (x, y) tile coords for a lat/lon at a given zoom level."""
    n = 2 ** zoom
    x = int((lon + 180) / 360 * n)
    y = int((1 - math.log(math.tan(math.radians(lat)) + 1 / math.cos(math.radians(lat))) / math.pi) / 2 * n)
    return x, y


def _tile_to_pixel(tile_x, tile_y, origin_tx, origin_ty):
    """Convert tile coords to pixel offset from the top-left origin tile."""
    return (tile_x - origin_tx) * TILE_SIZE, (tile_y - origin_ty) * TILE_SIZE


def _lat_lon_to_pixel(lat, lon, zoom, origin_tx, origin_ty):
    """Convert lat/lon to absolute pixel position on the stitched image."""
    n = 2 ** zoom
    x_tile_frac = (lon + 180) / 360 * n
    y_tile_frac = (1 - math.log(math.tan(math.radians(lat)) + 1 / math.cos(math.radians(lat))) / math.pi) / 2 * n
    px = (x_tile_frac - origin_tx) * TILE_SIZE
    py = (y_tile_frac - origin_ty) * TILE_SIZE
    return px, py


def _km_to_pixels(radius_km, lat, zoom):
    """Approximate km → pixels at a given lat and zoom."""
    meters_per_pixel = 156543.03392 * math.cos(math.radians(lat)) / (2 ** zoom)
    return (radius_km * 1000) / meters_per_pixel


def _fetch_tile(x, y, zoom):
    """Fetch a single OSM tile. Returns a PIL Image or None."""
    url = f"https://tile.openstreetmap.org/{zoom}/{x}/{y}.png"
    try:
        r = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=10)
        r.raise_for_status()
        return Image.open(io.BytesIO(r.content)).convert("RGBA")
    except Exception as e:
        log.warning(f"Failed to fetch tile {zoom}/{x}/{y}: {e}")
        return None


# ── Main function ─────────────────────────────────────────────────────────────

def generate_group_map(
    center_lat: float,
    center_lon: float,
    radius_km: float,
    group_name: str,
) -> Optional[str]:
    """
    Fetches OSM tiles, stitches them, draws a circle for the group radius,
    and saves a PNG. Returns the file path, or None on failure.
    """
    try:
        # Pick zoom level based on radius
        if radius_km < 10:
            zoom = 12
        elif radius_km < 30:
            zoom = 11
        elif radius_km < 80:
            zoom = 10
        else:
            zoom = 9

        # How many tiles to grab in each direction from center
        TILE_PADDING = 2
        cx_tile, cy_tile = _lat_lon_to_tile(center_lat, center_lon, zoom)

        # Tile range to fetch
        tx_min = cx_tile - TILE_PADDING
        tx_max = cx_tile + TILE_PADDING
        ty_min = cy_tile - TILE_PADDING
        ty_max = cy_tile + TILE_PADDING

        tiles_wide = tx_max - tx_min + 1
        tiles_tall = ty_max - ty_min + 1
        img_w = tiles_wide * TILE_SIZE
        img_h = tiles_tall * TILE_SIZE

        # Stitch tiles into one image
        canvas = Image.new("RGBA", (img_w, img_h), (200, 200, 200, 255))
        for tx in range(tx_min, tx_max + 1):
            for ty in range(ty_min, ty_max + 1):
                tile = _fetch_tile(tx, ty, zoom)
                if tile:
                    px = (tx - tx_min) * TILE_SIZE
                    py = (ty - ty_min) * TILE_SIZE
                    canvas.paste(tile, (px, py))

        # Draw the radius circle on a separate transparent overlay, then composite
        cx_px, cy_px = _lat_lon_to_pixel(center_lat, center_lon, zoom, tx_min, ty_min)
        r_px = _km_to_pixels(radius_km, center_lat, zoom)

        overlay = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
        overlay_draw = ImageDraw.Draw(overlay)

        # Semi-transparent filled circle
        overlay_draw.ellipse(
            [cx_px - r_px, cy_px - r_px, cx_px + r_px, cy_px + r_px],
            fill=(88, 101, 242, 60),        # Discord blurple, ~24% opacity
        )
        # Solid outline drawn separately so it doesn't inherit the fill alpha
        overlay_draw.ellipse(
            [cx_px - r_px, cy_px - r_px, cx_px + r_px, cy_px + r_px],
            fill=None,
            outline=(88, 101, 242, 220),
            width=3,
        )

        # Composite overlay onto map
        canvas = Image.alpha_composite(canvas, overlay)

        # Center dot drawn on top after compositing
        draw = ImageDraw.Draw(canvas)
        dot = 8
        draw.ellipse(
            [cx_px - dot, cy_px - dot, cx_px + dot, cy_px + dot],
            fill=(88, 101, 242, 255),
            outline=(255, 255, 255, 255),
            width=2,
        )

        # Label bar at the bottom
        bar_h = 36
        bar = Image.new("RGBA", (img_w, bar_h), (30, 31, 34, 210))
        canvas_with_bar = Image.new("RGBA", (img_w, img_h + bar_h), (0, 0, 0, 0))
        canvas_with_bar.paste(canvas, (0, 0))
        canvas_with_bar.paste(bar, (0, img_h))

        bar_draw = ImageDraw.Draw(canvas_with_bar)
        label = f"📍 {group_name}   •   Center: {center_lat:.3f}°N, {abs(center_lon):.3f}°W   •   Radius: {radius_km:.1f} km"
        try:
            font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 14)
        except Exception:
            font = ImageFont.load_default()
        bar_draw.text((10, img_h + 10), label, fill=(220, 220, 220, 255), font=font)

        # Save
        tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
        canvas_with_bar.convert("RGB").save(tmp.name, "PNG")
        log.info(f"Map saved to {tmp.name}")
        return tmp.name

    except Exception as e:
        log.error(f"Map generation failed: {e}", exc_info=True)
        return None
