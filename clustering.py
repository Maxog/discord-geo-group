"""
Geo-clustering for the Discord bot.

Strategy:
  1. Derive eps from max_radius_km * 0.6 so DBSCAN naturally forms tight clusters.
  2. Use DBSCAN with min_samples=min_size*density to prefer denser groupings.
  3. Clusters smaller than MIN_GROUP_SIZE get merged into nearest radius-safe neighbor.
  4. Clusters larger than MAX_GROUP_SIZE are split with k-means.
  5. Clusters wider than MAX_RADIUS_KM are recursively bisected with k-means.
  6. Orphaned fragments that can't be absorbed without busting the radius cap
     are left ungrouped until more nearby users join.
"""

import logging
import math
from typing import List, Dict, Any, Optional

import numpy as np

log = logging.getLogger(__name__)

EARTH_RADIUS_KM = 6371.0


def haversine_km(lat1, lon1, lat2, lon2) -> float:
    r = math.radians
    dlat = r(lat2 - lat1)
    dlon = r(lon2 - lon1)
    a = math.sin(dlat / 2) ** 2 + math.cos(r(lat1)) * math.cos(r(lat2)) * math.sin(dlon / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(a))


def _center_and_radius(members: List[Dict]) -> tuple:
    lats = [u["lat"] for u in members]
    lons = [u["lon"] for u in members]
    clat = sum(lats) / len(lats)
    clon = sum(lons) / len(lons)
    radius = max(haversine_km(clat, clon, u["lat"], u["lon"]) for u in members)
    return clat, clon, radius


def _split_by_radius(members: List[Dict], max_radius_km: float, min_size: int) -> List[List[Dict]]:
    """
    Recursively bisect a cluster until all pieces are within max_radius_km.
    Only stops when the radius is within cap, or we're down to 1 person.
    Sub-clusters below min_size are returned as-is for the caller to handle.
    """
    from sklearn.cluster import KMeans

    _, _, radius = _center_and_radius(members)
    if radius <= max_radius_km:
        return [members]
    if len(members) < 2:
        return [members]

    coords = np.array([[u["lat"], u["lon"]] for u in members])
    km = KMeans(n_clusters=2, n_init="auto", random_state=42)
    labels = km.fit_predict(coords)

    a = [u for u, lbl in zip(members, labels) if lbl == 0]
    b = [u for u, lbl in zip(members, labels) if lbl == 1]

    if not a or not b:
        return [members]

    result = []
    for sub in (a, b):
        if len(sub) >= min_size:
            result.extend(_split_by_radius(sub, max_radius_km, min_size))
        else:
            result.append(sub)  # undersized — handled in merge pass
    return result


def recalculate_groups(
    users: List[Dict],
    min_size: int = 3,
    max_size: int = 12,
    max_radius_km: float = 40.0,
    density: int = 2,
) -> List[Dict[str, Any]]:
    """
    Parameters
    ----------
    users          : list of dicts with keys discord_id, lat, lon
    min_size       : minimum cluster size
    max_size       : maximum cluster size (split with k-means if exceeded)
    max_radius_km  : hard radius cap — primary tuning knob for locality
    density        : DBSCAN min_samples multiplier (1=loose, 5=strict/dense)
                     eps is derived automatically as max_radius_km * 0.6

    Returns
    -------
    list of dicts: member_ids, center_lat, center_lon, radius_km
    """
    try:
        from sklearn.cluster import DBSCAN, KMeans
    except ImportError:
        log.error("scikit-learn is not installed.")
        return []

    if len(users) < min_size:
        log.warning(f"Only {len(users)} users — not enough to form groups (min={min_size}).")
        return []

    # eps derived from max_radius so DBSCAN does tight initial clustering
    eps_km = max_radius_km * 0.6
    eps_rad = eps_km / EARTH_RADIUS_KM
    min_samples = max(min_size, min_size * density // 2)

    log.info(f"Clustering {len(users)} users — eps={eps_km:.1f}km, min_samples={min_samples}, max_radius={max_radius_km}km")

    coords_rad = np.radians([[u["lat"], u["lon"]] for u in users])
    db = DBSCAN(eps=eps_rad, min_samples=min_samples, algorithm="ball_tree", metric="haversine")
    labels = db.fit_predict(coords_rad)

    clusters: Dict[int, List[Dict]] = {}
    noise = []
    for label, user in zip(labels, users):
        if label == -1:
            noise.append(user)
        else:
            clusters.setdefault(label, []).append(user)

    log.info(f"DBSCAN: {len(clusters)} cluster(s), {len(noise)} noise point(s).")

    # ── Absorb noise into nearest cluster that won't bust the radius cap ──────
    if clusters:
        for user in noise:
            best_label = None
            best_dist = float("inf")
            for lbl, members in clusters.items():
                clat, clon, _ = _center_and_radius(members)
                merged_radius = _center_and_radius(members + [user])[2]
                if merged_radius <= max_radius_km:
                    dist = haversine_km(user["lat"], user["lon"], clat, clon)
                    if dist < best_dist:
                        best_dist = dist
                        best_label = lbl
            if best_label is not None:
                clusters[best_label].append(user)
                log.debug(f"Noise user {user['discord_id']} absorbed into cluster {best_label}.")
            else:
                log.info(f"Noise user {user['discord_id']} left ungrouped — too far from all clusters.")
    else:
        if len(users) >= min_size:
            clusters[0] = list(users)
        else:
            return []

    # ── Split oversized clusters (by count) — loop until all are within max_size ──
    def _split_by_size(members: List[Dict], max_size: int) -> List[List[Dict]]:
        """Recursively split a cluster that exceeds max_size using k-means."""
        if len(members) <= max_size:
            return [members]
        n_sub = math.ceil(len(members) / max_size)
        sub_coords = np.array([[u["lat"], u["lon"]] for u in members])
        km = KMeans(n_clusters=n_sub, n_init="auto", random_state=42)
        sub_labels = km.fit_predict(sub_coords)
        sub_clusters: Dict[int, List[Dict]] = {}
        for slbl, user in zip(sub_labels, members):
            sub_clusters.setdefault(slbl, []).append(user)
        result = []
        for sub in sub_clusters.values():
            result.extend(_split_by_size(sub, max_size))
        return result

    intermediate: List[List[Dict]] = []
    for members in clusters.values():
        intermediate.extend(_split_by_size(members, max_size))

    # ── Hard radius cap — recursively bisect anything too wide ────────────────
    raw_splits: List[List[Dict]] = []
    for members in intermediate:
        split = _split_by_radius(members, max_radius_km, min_size)
        if len(split) > 1:
            _, _, r = _center_and_radius(members)
            log.info(f"Radius-split cluster of {len(members)} (r={r:.1f}km) → {len(split)} sub-groups.")
        raw_splits.extend(split)

    # ── Merge undersized fragments into nearest neighbor that fits both caps ──
    valid = [c for c in raw_splits if len(c) >= min_size]
    small = [c for c in raw_splits if len(c) < min_size]

    for fragment in small:
        fclat, fclon, _ = _center_and_radius(fragment)
        best: Optional[List[Dict]] = None
        best_dist = float("inf")
        for candidate in valid:
            merged = candidate + fragment
            # Must not exceed either the radius cap or the max group size
            if len(merged) > max_size:
                continue
            merged_radius = _center_and_radius(merged)[2]
            if merged_radius <= max_radius_km:
                dist = haversine_km(fclat, fclon, *_center_and_radius(candidate)[:2])
                if dist < best_dist:
                    best_dist = dist
                    best = candidate
        if best is not None:
            best.extend(fragment)
        else:
            log.info(f"Fragment of {len(fragment)} left ungrouped — no nearby group within caps.")

    # ── Build output ──────────────────────────────────────────────────────────
    results = []
    for members in valid:
        clat, clon, radius = _center_and_radius(members)
        results.append({
            "member_ids": [u["discord_id"] for u in members],
            "center_lat": clat,
            "center_lon": clon,
            "radius_km": radius,
        })

    log.info(f"Final: {len(results)} group(s), {len(small)} ungrouped fragment(s).")
    return results
