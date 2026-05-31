import discord
from discord.ext import commands, tasks
from discord import app_commands
import asyncio
import logging
from datetime import datetime
from db import Database
from clustering import recalculate_groups
from zipcode import ZipCodeLookup
from map_gen import generate_group_map
import config

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger(__name__)

intents = discord.Intents.default()
intents.members = True
intents.guilds = True

bot = commands.Bot(command_prefix="!", intents=intents)
db = Database(config.DB_PATH)
zip_lookup = ZipCodeLookup(config.GAZETTEER_PATH)


@bot.event
async def on_ready():
    log.info(f"Logged in as {bot.user} ({bot.user.id})")
    await bot.tree.sync()
    check_destructions.start()
    log.info("Slash commands synced. Destruction checker running.")


@bot.event
async def on_member_remove(member: discord.Member):
    """Handle a member leaving — only touch their group, leave everyone else alone."""
    guild = member.guild
    user = db.get_user(member.id)
    if not user:
        return  # wasn't registered, nothing to do

    group_id = user.get("current_group")
    db.remove_user(member.id)
    log.info(f"User {member.id} left the server.")

    if not group_id:
        return  # wasn't in a group

    group = db.get_group(group_id)
    if not group or group["status"] != "active":
        return

    # Remove their role
    role = guild.get_role(group["role_id"])
    if role:
        discord_member = guild.get_member(member.id)
        if discord_member:
            try:
                await discord_member.remove_roles(role, reason="Left server")
            except Exception:
                pass

    # Check if the remaining group is still viable
    import json
    remaining_ids = [uid for uid in json.loads(group["member_ids"]) if uid != member.id]
    db.update_group_members(group_id, remaining_ids)

    if len(remaining_ids) < config.MIN_GROUP_SIZE:
        # Group is now too small — archive it and let remaining members know
        log.info(f"Group {group_id} dropped below min size after {member.id} left — archiving.")
        import datetime as dt
        destroy_at = (datetime.utcnow() + dt.timedelta(days=7)).replace(microsecond=0)
        channel = guild.get_channel(group["channel_id"])
        if channel:
            try:
                await channel.send(embed=discord.Embed(
                    title="👋 A member has left",
                    description=(
                        f"This group no longer has enough members to stay active.\n\n"
                        f"This channel and role will be deleted on <t:{int(destroy_at.timestamp())}:F>. "
                        f"You'll be regrouped automatically when more people nearby join!"
                    ),
                    color=discord.Color.orange()
                ))
            except Exception as e:
                log.warning(f"Could not post leave message: {e}")
        db.archive_group(group_id, destroy_at.isoformat())
    else:
        log.info(f"Group {group_id} still viable with {len(remaining_ids)} members after departure.")


# ─── /zip command ────────────────────────────────────────────────────────────

@bot.tree.command(name="zip", description="Register or update your ZIP code to join a local group.")
@app_commands.describe(zipcode="Your 5-digit ZIP code")
async def zip_command(interaction: discord.Interaction, zipcode: str):
    zipcode = zipcode.strip().zfill(5)

    if not (zipcode.startswith("01") or zipcode.startswith("02")):
        await interaction.response.send_message(
            f"❌ ZIP code `{zipcode}` is not a Massachusetts ZIP code.",
            ephemeral=True
        )
        return

    # Validate ZIP
    coords = zip_lookup.get_coords(zipcode)
    if not coords:
        await interaction.response.send_message(
            f"❌ ZIP code `{zipcode}` wasn't found in our database. Double-check and try again!",
            ephemeral=True
        )
        return

    lat, lon = coords
    user_id = interaction.user.id
    existing = db.get_user(user_id)

    # Throttle: 7-day cooldown on changes
    if existing:
        last_changed = existing["zip_last_changed"]
        if last_changed:
            delta = (datetime.utcnow() - datetime.fromisoformat(last_changed)).days
            if delta < 7:
                days_left = 7 - delta
                await interaction.response.send_message(
                    f"⏳ You can only change your ZIP once every 7 days. "
                    f"You can update again in **{days_left} day(s)**.",
                    ephemeral=True
                )
                return

    # Ask for confirmation
    embed = discord.Embed(
        title="📍 Confirm your ZIP code",
        description=(
            f"ZIP: **{zipcode}**\n"
            f"Coordinates: `{lat:.4f}, {lon:.4f}`\n\n"
            f"Does this look right?"
        ),
        color=discord.Color.blurple()
    )

    view = ConfirmView(interaction.user, zipcode, lat, lon, existing is not None)
    await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


class ConfirmView(discord.ui.View):
    def __init__(self, user, zipcode, lat, lon, is_update):
        super().__init__(timeout=60)
        self.user = user
        self.zipcode = zipcode
        self.lat = lat
        self.lon = lon
        self.is_update = is_update

    @discord.ui.button(label="✅ Yes, that's me!", style=discord.ButtonStyle.success)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.user.id:
            await interaction.response.send_message("This isn't your confirmation!", ephemeral=True)
            return

        db.upsert_user(self.user.id, self.zipcode, self.lat, self.lon)
        action = "updated" if self.is_update else "registered"
        await interaction.response.edit_message(
            content=f"✅ ZIP code {action}! You'll be placed in a local group soon.",
            embed=None, view=None
        )
        log.info(f"User {self.user.id} {action} ZIP {self.zipcode} ({self.lat}, {self.lon})")
        await trigger_recalculation(interaction.guild)

    @discord.ui.button(label="❌ Cancel", style=discord.ButtonStyle.danger)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content="Cancelled. No changes were made.", embed=None, view=None)


# ─── Recalculation Logic ─────────────────────────────────────────────────────

async def _create_group(guild: discord.Guild, group_data: dict, category: discord.CategoryChannel):
    """Create a new channel, role, and welcome message for a group."""
    import json
    member_ids = group_data["member_ids"]
    center_lat = group_data["center_lat"]
    center_lon = group_data["center_lon"]
    radius_km = group_data["radius_km"]

    group_name = generate_group_name()
    color = generate_group_color()

    role = await guild.create_role(
        name=f"📍 {group_name}", color=color, mentionable=True, hoist=True, reason="Geo-group auto-created"
    )
    overwrites = {
        guild.default_role: discord.PermissionOverwrite(read_messages=False),
        role: discord.PermissionOverwrite(read_messages=True, send_messages=True),
        guild.me: discord.PermissionOverwrite(read_messages=True, send_messages=True),
    }
    channel_name = group_name.lower().replace(" ", "-")
    channel = await guild.create_text_channel(
        name=f"📍-{channel_name}", category=category, overwrites=overwrites, reason="Geo-group auto-created"
    )

    # Place the role above IRL events for coloring purposes
    events_role = discord.utils.get(guild.roles, name="IRL Events")
    if events_role:
        await guild.edit_role_positions(positions={
            role: events_role.position + 1
        })

    # Add pluralkit to the channel
    pk_role = discord.utils.get(guild.roles, name="PluralKit")
    await channel.set_permissions(pk_role, read_messages=True, send_messages=True)

    # Only add the new role — never strip old geo-group roles here.
    # Stale group roles are left on members so they can keep reading the archive
    # channel during the 7-day window. Discord removes the role from everyone
    # automatically when check_destructions deletes it after 7 days.
    for uid in member_ids:
        member = guild.get_member(uid)
        if member:
            await member.add_roles(role, reason="Geo-group assignment")
            # DM the member so they know they've been placed
            try:
                dm_embed = discord.Embed(
                    title="📍 You've been placed in a local group!",
                    description=(
                        f"Hey {member.display_name}! You've been added to "
                        f"**{group_name}** based on your location.\n\n"
                        f"Head over to {channel.mention} to say hi! 👋"
                    ),
                    color=color
                )
                await member.send(embed=dm_embed)
            except discord.Forbidden:
                log.debug(f"Could not DM user {uid} — DMs likely disabled.")
            except Exception as e:
                log.warning(f"Could not DM user {uid}: {e}")

    group_id = db.create_group(
        channel_id=channel.id, role_id=role.id, name=group_name,
        center_lat=center_lat, center_lon=center_lon, radius_km=radius_km,
        member_ids=member_ids
    )
    db.set_user_group(member_ids, group_id)

    map_file = generate_group_map(center_lat, center_lon, radius_km, group_name)
    embed = discord.Embed(
        title=f"👋 Welcome to **{group_name}**!",
        description=(
            f"You've been grouped with **{len(member_ids)} people** near you.\n"
            f"📍 Group center: `{center_lat:.4f}, {center_lon:.4f}`\n"
            f"📏 Radius: `{radius_km:.1f} km`\n\n"
            f"Say hi and plan something! 🎉"
        ),
        color=color
    )
    if map_file:
        file = discord.File(map_file, filename="map.png")
        embed.set_image(url="attachment://map.png")
        await channel.send(embed=embed, file=file)
    else:
        await channel.send(embed=embed)

    log.info(f"Created group '{group_name}' with {len(member_ids)} members in #{channel_name}")


async def trigger_recalculation(guild: discord.Guild):
    """
    Recalculate groups smartly:

    - Proposed group is an existing group + new members
      → just assign roles to new members, update DB. No archive, no new channel.
    - Proposed group is completely new
      → create channel + role as normal.
    - Existing group no longer appears in any proposed result
      → archive it with 7-day countdown.

    Leave events are handled separately in on_member_remove and never call this.
    """
    import json, datetime as dt

    log.info("Triggering group recalculation...")
    users = db.get_all_users()
    if len(users) < config.MIN_GROUP_SIZE:
        log.info(f"Not enough users ({len(users)}) to form groups (min={config.MIN_GROUP_SIZE}).")
        return

    # Snapshot existing active groups keyed by their member frozenset
    active_groups = db.get_active_groups()
    existing: dict[frozenset, dict] = {}
    for g in active_groups:
        existing[frozenset(json.loads(g["member_ids"]))] = g

    # Run clustering
    new_groups = recalculate_groups(
        users,
        min_size=config.MIN_GROUP_SIZE,
        max_size=config.MAX_GROUP_SIZE,
        max_radius_km=config.MAX_RADIUS_KM,
        density=config.DENSITY,
    )
    log.info(f"Clustering produced {len(new_groups)} group(s).")

    # Find or create the category
    category = discord.utils.get(guild.categories, name=config.CATEGORY_NAME)
    if not category:
        category = await guild.create_category(config.CATEGORY_NAME)

    # ── Classify each proposed group ─────────────────────────────────────────
    # For each proposed group, check if it's a superset of an existing group.
    # If an existing group's members are all still present, it just grew —
    # keep the channel/role and only onboard the new arrivals.

    matched_existing_keys = set()
    truly_new = []

    for proposed in new_groups:
        proposed_set = frozenset(proposed["member_ids"])

        # Find an existing group that is a subset of this proposed group
        match = next(
            (key for key in existing if key <= proposed_set),
            None
        )

        if match:
            matched_existing_keys.add(match)
            existing_group = existing[match]
            new_member_ids = list(proposed_set - match)

            if new_member_ids:
                role = guild.get_role(existing_group["role_id"])
                channel = guild.get_channel(existing_group["channel_id"])
                if role:
                    for uid in new_member_ids:
                        member = guild.get_member(uid)
                        if member:
                            try:
                                await member.add_roles(role, reason="Added to existing geo-group")
                            except Exception as e:
                                log.warning(f"Could not add role to {uid}: {e}")
                            # DM the new member so they know where they landed
                            try:
                                dm_embed = discord.Embed(
                                    title="📍 You've been placed in a local group!",
                                    description=(
                                        f"Hey {member.display_name}! You've been added to "
                                        f"**{existing_group['name']}** based on your location.\n\n"
                                        f"Head over to {channel.mention if channel else 'your new group channel'} "
                                        f"to say hi! 👋"
                                    ),
                                    color=role.color
                                )
                                await member.send(embed=dm_embed)
                            except discord.Forbidden:
                                log.debug(f"Could not DM user {uid} — DMs likely disabled.")
                            except Exception as e:
                                log.warning(f"Could not DM user {uid}: {e}")

                db.update_group_members(existing_group["id"], list(proposed_set))
                db.set_user_group(new_member_ids, existing_group["id"])

                # Update the group's center/radius in the DB
                db.update_group_stats(
                    existing_group["id"],
                    proposed["center_lat"],
                    proposed["center_lon"],
                    proposed["radius_km"]
                )

                # Announce new arrivals + updated radius in the group channel
                if channel:
                    mentions = " ".join(
                        f"<@{uid}>" for uid in new_member_ids
                    )
                    try:
                        await channel.send(embed=discord.Embed(
                            title="👋 New member(s) joined your group!",
                            description=(
                                f"Welcome {mentions}!\n\n"
                                f"📏 Updated radius: `{proposed['radius_km']:.1f} km`"
                            ),
                            color=role.color if role else discord.Color.blurple()
                        ))
                    except Exception as e:
                        log.warning(f"Could not post join announcement to {channel.id}: {e}")

                log.info(
                    f"Group '{existing_group['name']}' grew by {len(new_member_ids)} "
                    f"member(s) — no rebuild needed."
                )
            else:
                log.info(f"Group '{existing_group['name']}' unchanged — skipping.")
        else:
            truly_new.append(proposed)

    # ── Archive existing groups not matched by any proposed group ─────────────
    stale = [g for key, g in existing.items() if key not in matched_existing_keys]
    stale_role_ids = {g["role_id"] for g in stale}

    for group in stale:
        destroy_at = (datetime.utcnow() + dt.timedelta(days=7)).replace(microsecond=0)
        channel = guild.get_channel(group["channel_id"])
        if channel:
            try:
                await channel.send(embed=discord.Embed(
                    title="🗂️ This group is being reorganized",
                    description=(
                        f"Someone new joined nearby and the groups have been recalculated!\n\n"
                        f"This channel and role will be deleted on <t:{int(destroy_at.timestamp())}:F>. "
                        f"Check the new channels to find your updated group. 🙂"
                    ),
                    color=discord.Color.orange()
                ))
            except Exception as e:
                log.warning(f"Could not post archive message to {group['channel_id']}: {e}")
        db.archive_group(group["id"], destroy_at.isoformat())
        log.info(f"Archived stale group '{group['name']}' (id={group['id']})")

    # ── Create genuinely new groups ───────────────────────────────────────────
    log.info(f"{len(truly_new)} new group(s), {len(stale)} archived, {len(matched_existing_keys)} grown in place.")
    for group_data in truly_new:
        await _create_group(guild, group_data, category)
# ─── Destruction Checker ─────────────────────────────────────────────────────

@tasks.loop(minutes=30)
async def check_destructions():
    """Check for archived groups past their destruction date."""
    import datetime as dt
    now = datetime.utcnow().isoformat()
    expired = db.get_expired_groups(now)

    for group in expired:
        for guild in bot.guilds:
            channel = guild.get_channel(group["channel_id"])
            role = guild.get_role(group["role_id"])
            if channel:
                try:
                    await channel.delete(reason="Geo-group expired after 7-day archive period.")
                except Exception as e:
                    log.warning(f"Failed to delete channel {group['channel_id']}: {e}")
            if role:
                try:
                    await role.delete(reason="Geo-group expired after 7-day archive period.")
                except Exception as e:
                    log.warning(f"Failed to delete role {group['role_id']}: {e}")
        db.delete_group(group["id"])
        log.info(f"Destroyed expired group '{group['name']}' (id={group['id']})")



# ─── /redogroups admin command ───────────────────────────────────────────────

@bot.tree.command(name="redogroups", description="[Admin] Destroy ALL groups and recreate from scratch.")
@app_commands.checks.has_permissions(administrator=True)
async def redogroups(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    guild = interaction.guild

    # Pull every group regardless of status
    all_groups = (
        db.get_active_groups() +
        db.get_all_groups_by_status("archived")
    )

    purged = 0
    for group in all_groups:
        channel = guild.get_channel(group["channel_id"])
        role = guild.get_role(group["role_id"])
        if channel:
            try:
                await channel.delete(reason="Admin /redogroups — full reset.")
            except Exception as e:
                log.warning(f"Could not delete channel {group['channel_id']}: {e}")
        if role:
            # Strip role from all members who have it before deleting
            for member in guild.members:
                if role in member.roles:
                    try:
                        await member.remove_roles(role, reason="Admin /redogroups — full reset.")
                    except Exception:
                        pass
            try:
                await role.delete(reason="Admin /redogroups — full reset.")
            except Exception as e:
                log.warning(f"Could not delete role {group['role_id']}: {e}")
        db.delete_group(group["id"])
        purged += 1

    # Clear current_group on all users so nobody thinks they're still grouped
    db.clear_all_user_groups()

    log.info(f"/redogroups: purged {purged} group(s), rebuilding from scratch.")
    await interaction.followup.send(
        f"🗑️ Purged **{purged}** group(s). Rebuilding from scratch...",
        ephemeral=True
    )
    await trigger_recalculation(guild)
    await interaction.followup.send("✅ Done! Groups have been rebuilt.", ephemeral=True)


@redogroups.error
async def redogroups_error(interaction: discord.Interaction, error):
    if isinstance(error, app_commands.MissingPermissions):
        await interaction.response.send_message("❌ You need Administrator permissions to use this command.", ephemeral=True)


# ─── Name & Color Generators ─────────────────────────────────────────────────

import random

ADJECTIVES = [
    "Crimson", "Azure", "Golden", "Silver", "Emerald", "Indigo", "Amber",
    "Cobalt", "Scarlet", "Ivory", "Onyx", "Jade", "Violet", "Copper", "Teal",
    "Clever", "Brave", "Honest", "Quiet", "Witty", "Fantastic", "Lively"
]
NOUNS = [
    "Compass", "Harbor", "Summit", "Beacon", "Cove", "Ridge", "Hollow",
    "Crossing", "Lantern", "Anchor", "Pines", "Creek", "Bluff", "Basin", "Vale",
    "Wilds", "Nest", "Burrow", "Grotto", "Abyss", "Fissure", "Chasm", "Scar", "Rift",
    "Ziggurat", "Hideaway", "Estate", "Villa", "Sanctuary", "Castle", "Barracks",
    "Tabernacle", "Ark", "Sanctum", "Heights"
]
_used_names = set()

def generate_group_name():
    attempts = 0
    while attempts < 100:
        name = f"{random.choice(ADJECTIVES)} {random.choice(NOUNS)}"
        if name not in _used_names:
            _used_names.add(name)
            return name
        attempts += 1
    return f"Group {random.randint(1000, 9999)}"

def generate_group_color():
    # Feature TODO: Weight color by adjective
    r, g, b = random.randint(80, 230), random.randint(80, 230), random.randint(80, 230)
    return discord.Color.from_rgb(r, g, b)

# Additional functionality for honeypotting
HONEYPOT_ROLES = {"Under 18", "18-24"}  # replace with your actual role names

@bot.event
async def on_member_update(before: discord.Member, after: discord.Member):
    """Ban any member that gets assigned a honeypot role."""
    new_roles = set(after.roles) - set(before.roles)
    for role in new_roles:
        if role.name in HONEYPOT_ROLES:
            log.info(f"Honeypot triggered: banning {after} ({after.id}) — assigned role '{role.name}'")
            try:
                await after.send(embed=discord.Embed(
                    title="You have been banned.",
                    description="You have been banned from the server for being under the age limit. We are a 25+ server. Please appeal via DM to @plainest if this is in error.",
                    color=discord.Color.red()
                ))
            except discord.Forbidden:
                log.debug(f"Could not DM {after.id} before ban — DMs likely disabled.")
            except Exception as e:
                log.warning(f"Could not DM {after.id} before ban: {e}")
            try:
                await after.ban(reason=f"Honeypot role '{role.name}' assigned.", delete_message_days=1)
            except discord.Forbidden:
                log.warning(f"Could not ban {after.id} — missing ban permission.")
            except Exception as e:
                log.warning(f"Error banning {after.id}: {e}")
            break

if __name__ == "__main__":
    bot.run(config.DISCORD_TOKEN)
