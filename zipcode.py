import logging
from typing import Optional, Tuple, Dict

log = logging.getLogger(__name__)


class ZipCodeLookup:
    """
    Parses the Census ZCTA Gazetteer file and provides fast lat/lon lookups.

    Expected line format (pipe-delimited):
      GEOID | GEOID_DISPLAY | ALAND | AWATER | ALAND_SQMI | AWATER_SQMI | INTPTLAT | INTPTLON
      00601 | 860Z200US00601| 166836450 | 798613 | 64.416 | 0.308 | 18.180555 | -66.749961

    The ZIP is field 0, lat is field 6, lon is field 7.
    """

    def __init__(self, path: str):
        self._data: Dict[str, Tuple[float, float]] = {}
        self._load(path)

    def _load(self, path: str):
        try:
            with open(path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("GEOID"):
                        continue  # skip header / blank lines
                    parts = line.split("|")
                    if len(parts) < 8:
                        continue
                    zipcode = parts[0].strip().zfill(5)
                    try:
                        lat = float(parts[6].strip())
                        lon = float(parts[7].strip())
                        self._data[zipcode] = (lat, lon)
                    except ValueError:
                        continue
            log.info(f"Loaded {len(self._data):,} ZIP codes from gazetteer.")
        except FileNotFoundError:
            log.error(f"Gazetteer file not found: {path}")

    def get_coords(self, zipcode: str) -> Optional[Tuple[float, float]]:
        """Returns (lat, lon) for a ZIP code, or None if not found."""
        return self._data.get(zipcode.strip().zfill(5))

    def is_valid(self, zipcode: str) -> bool:
        return zipcode.strip().zfill(5) in self._data
