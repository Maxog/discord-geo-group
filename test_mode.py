"""
Test mode for the geo-group bot.
Run with: python test_mode.py

Simulates fake users with real MA zip codes, runs clustering,
and generates a map image you can open locally — no Discord needed.
"""

import argparse
import asyncio
import os
import sys
import subprocess

# ── Fake users (real MA zip codes) ───────────────────────────────────────────
# Feel free to add your own zip to see where you land!

FAKE_USERS = [
    # Boston area
    {"discord_id": 1001, "zipcode": "02101", "label": "Downtown Boston"},
    {"discord_id": 1002, "zipcode": "02134", "label": "Allston"},
    {"discord_id": 1003, "zipcode": "02445", "label": "Brookline"},
    {"discord_id": 1004, "zipcode": "02143", "label": "Somerville"},
    {"discord_id": 1005, "zipcode": "02139", "label": "Cambridge"},

    # North Shore
    {"discord_id": 1006, "zipcode": "01905", "label": "Lynn"},
    {"discord_id": 1007, "zipcode": "01915", "label": "Beverly"},
    {"discord_id": 1008, "zipcode": "01970", "label": "Salem"},

    # South Shore
    {"discord_id": 1009, "zipcode": "02301", "label": "Brockton"},
    {"discord_id": 1010, "zipcode": "02043", "label": "Hingham"},

    # Worcester area
    {"discord_id": 1011, "zipcode": "01602", "label": "Worcester"},
    {"discord_id": 1012, "zipcode": "01604", "label": "Worcester East"},
    {"discord_id": 1013, "zipcode": "01520", "label": "Holden"},

    # Pioneer Valley / Amherst
    {"discord_id": 1014, "zipcode": "01002", "label": "Amherst"},
    {"discord_id": 1015, "zipcode": "01060", "label": "Northampton"},
    {"discord_id": 1016, "zipcode": "01103", "label": "Springfield"},

    # Cape Cod
    {"discord_id": 1017, "zipcode": "02601", "label": "Hyannis"},
    {"discord_id": 1018, "zipcode": "02540", "label": "Falmouth"},
]


def load_zips(gazetteer_path):
    from zipcode import ZipCodeLookup
    return ZipCodeLookup(gazetteer_path)


def resolve_users(fake_users, zip_lookup):
    resolved = []
    for u in fake_users:
        coords = zip_lookup.get_coords(u["zipcode"])
        if coords:
            resolved.append({
                "discord_id": u["discord_id"],
                "lat": coords[0],
                "lon": coords[1],
                "zipcode": u["zipcode"],
                "label": u["label"],
            })
        else:
            print(f"  ⚠️  ZIP {u['zipcode']} ({u['label']}) not found in gazetteer — skipping.")
    return resolved


def run_test(gazetteer_path, min_size, max_radius_km=40.0, density=2, your_zip=None):
    print("\n🧪 Geo-Group Bot — Test Mode\n" + "─" * 40)

    zip_lookup = load_zips(gazetteer_path)
    users = resolve_users(FAKE_USERS, zip_lookup)

    # Optionally inject the real user's zip
    if your_zip:
        coords = zip_lookup.get_coords(your_zip)
        if coords:
            users.append({
                "discord_id": 9999,
                "lat": coords[0],
                "lon": coords[1],
                "zipcode": your_zip,
                "label": f"YOU ({your_zip})",
            })
            print(f"➕ Added YOU at ZIP {your_zip} → {coords[0]:.4f}, {coords[1]:.4f}\n")
        else:
            print(f"⚠️  Your ZIP {your_zip} not found in gazetteer.\n")

    print(f"👥 Total users: {len(users)}")
    print(f"⚙️  Min group size: {min_size}   Max radius: {max_radius_km} km   Density: {density}   (eps derived: {max_radius_km * 0.6:.1f} km)\n")

    from clustering import recalculate_groups
    groups = recalculate_groups(users, min_size=min_size, max_radius_km=max_radius_km, density=density)

    if not groups:
        print("❌ No groups formed. Try lowering --min-size or raising --eps.")
        return

    print(f"✅ {len(groups)} group(s) formed:\n")

    # Build a lookup from discord_id → label
    id_to_label = {u["discord_id"]: u["label"] for u in users}

    from map_gen import generate_group_map
    import random

    GROUP_NAMES = ["Crimson Compass", "Azure Harbor", "Golden Summit", "Silver Beacon", "Emerald Cove"]

    for i, group in enumerate(groups):
        name = GROUP_NAMES[i % len(GROUP_NAMES)]
        members = [id_to_label.get(uid, f"User {uid}") for uid in group["member_ids"]]
        print(f"  📍 Group {i+1}: {name}")
        print(f"     Members ({len(members)}): {', '.join(members)}")
        print(f"     Center: {group['center_lat']:.4f}, {group['center_lon']:.4f}")
        print(f"     Radius: {group['radius_km']:.1f} km")

        map_path = generate_group_map(
            group["center_lat"],
            group["center_lon"],
            group["radius_km"],
            name,
        )
        if map_path:
            print(f"     🗺️  Map saved: {map_path}")
            # Try to open it automatically
            try:
                if sys.platform == "linux":
                    subprocess.Popen(["xdg-open", map_path])
                elif sys.platform == "darwin":
                    subprocess.Popen(["open", map_path])
                elif sys.platform == "win32":
                    os.startfile(map_path)
            except Exception:
                pass  # Can't auto-open, that's fine
        print()


def main():
    parser = argparse.ArgumentParser(
        description="Test the geo-group clustering and map generation locally."
    )
    parser.add_argument(
        "--gazetteer",
        default="2025_Gaz_zcta_national.txt",
        help="Path to the Census ZCTA gazetteer file (default: 2025_Gaz_zcta_national.txt)"
    )
    parser.add_argument(
        "--min-size",
        type=int,
        default=3,
        help="Minimum users per group (default: 3)"
    )
    parser.add_argument(
        "--density",
        type=int,
        default=2,
        help="Density preference 1-5: higher = tighter/denser groups, more users left waiting (default: 2)"
    )
    parser.add_argument(
        "--max-radius",
        type=float,
        default=40.0,
        help="Hard radius cap in km — clusters wider than this are force-split (default: 40.0)"
    )
    parser.add_argument(
        "--zip",
        type=str,
        default=None,
        help="Your own ZIP code to include in the test (optional)"
    )
    args = parser.parse_args()

    if not os.path.exists(args.gazetteer):
        print(f"❌ Gazetteer file not found: {args.gazetteer}")
        print("   Set the path with --gazetteer <path>")
        sys.exit(1)

    run_test(
        gazetteer_path=args.gazetteer,
        min_size=args.min_size,
        max_radius_km=args.max_radius,
        density=args.density,
        your_zip=args.zip,
    )


if __name__ == "__main__":
    main()
