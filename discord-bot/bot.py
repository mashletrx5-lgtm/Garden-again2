import discord
from discord.ext import commands, tasks
import requests
from deep_translator import GoogleTranslator
import os
import sqlite3
import random
import asyncio
import urllib.parse
import io
from collections import deque
import datetime
from flask import Flask
from threading import Thread
from PIL import Image, ImageDraw, ImageFont
from card_gen import build_score_card, build_fact_game_stats_image


# --- 1. Keep Alive ---
app = Flask('')

@app.route('/')
def home():
    return "Bot is running"

def run_flask():
    app.run(host='0.0.0.0', port=8099)

def keep_alive():
    t = Thread(target=run_flask)
    t.daemon = True
    t.start()

# --- 2. Database (SQLite) ---
DB_PATH = os.path.join(os.path.dirname(__file__), 'watchlists.db')

def db_connect():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def db_init():
    with db_connect() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS num_game_scores (
                user_id         INTEGER PRIMARY KEY,
                user_wins       INTEGER DEFAULT 0,
                bot_wins        INTEGER DEFAULT 0,
                current_streak  INTEGER DEFAULT 0,
                highest_streak  INTEGER DEFAULT 0
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS watchlist (
                user_id INTEGER NOT NULL,
                title   TEXT    NOT NULL,
                added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (user_id, title)
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS game_scores (
                user_id         INTEGER PRIMARY KEY,
                user_wins       INTEGER DEFAULT 0,
                bot_wins        INTEGER DEFAULT 0,
                current_streak  INTEGER DEFAULT 0,
                highest_streak  INTEGER DEFAULT 0
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS fact_game_stats (
                user_id       INTEGER PRIMARY KEY,
                total_correct INTEGER DEFAULT 0,
                total_wrong   INTEGER DEFAULT 0
            )
        """)
        # Migrate existing tables — add streak columns if missing
        for tbl in ("game_scores", "num_game_scores"):
            for col in ("current_streak", "highest_streak"):
                try:
                    conn.execute(f"ALTER TABLE {tbl} ADD COLUMN {col} INTEGER DEFAULT 0")
                except Exception:
                    pass
        conn.commit()

def add_to_watchlist(user_id: int, title: str) -> bool:
    with db_connect() as conn:
        try:
            conn.execute(
                "INSERT INTO watchlist (user_id, title) VALUES (?, ?)",
                (user_id, title),
            )
            conn.commit()
            return True
        except sqlite3.IntegrityError:
            return False

def get_watchlist(user_id: int):
    with db_connect() as conn:
        rows = conn.execute(
            "SELECT title FROM watchlist WHERE user_id = ? ORDER BY added_at ASC",
            (user_id,),
        ).fetchall()
        return [r["title"] for r in rows]

def clear_watchlist(user_id: int) -> int:
    with db_connect() as conn:
        cur = conn.execute("DELETE FROM watchlist WHERE user_id = ?", (user_id,))
        conn.commit()
        return cur.rowcount

def delete_from_watchlist(user_id: int, title: str) -> bool:
    with db_connect() as conn:
        cur = conn.execute(
            "DELETE FROM watchlist WHERE user_id = ? AND title = ?",
            (user_id, title),
        )
        conn.commit()
        return cur.rowcount > 0

db_init()

def get_game_scores(user_id: int) -> tuple:
    with db_connect() as conn:
        row = conn.execute(
            "SELECT user_wins, bot_wins FROM game_scores WHERE user_id = ?", (user_id,)
        ).fetchone()
        return (row["user_wins"], row["bot_wins"]) if row else (0, 0)

def get_leaderboard(limit: int = 10) -> list:
    with db_connect() as conn:
        rows = conn.execute(
            "SELECT user_id, user_wins, bot_wins FROM game_scores "
            "WHERE user_wins > 0 OR bot_wins > 0 "
            "ORDER BY user_wins DESC LIMIT ?",
            (limit,)
        ).fetchall()
        return [(r["user_id"], r["user_wins"], r["bot_wins"]) for r in rows]

def increment_user_wins(user_id: int) -> tuple:
    with db_connect() as conn:
        conn.execute(
            "INSERT INTO game_scores (user_id, user_wins, bot_wins, current_streak, highest_streak) "
            "VALUES (?, 1, 0, 1, 1) "
            "ON CONFLICT(user_id) DO UPDATE SET "
            "  user_wins      = user_wins + 1, "
            "  current_streak = current_streak + 1, "
            "  highest_streak = MAX(highest_streak, current_streak + 1)",
            (user_id,),
        )
        conn.commit()
        row = conn.execute(
            "SELECT user_wins, bot_wins FROM game_scores WHERE user_id = ?", (user_id,)
        ).fetchone()
        return (row["user_wins"], row["bot_wins"])

def increment_bot_wins(user_id: int) -> tuple:
    with db_connect() as conn:
        conn.execute(
            "INSERT INTO game_scores (user_id, user_wins, bot_wins, current_streak, highest_streak) "
            "VALUES (?, 0, 1, 0, 0) "
            "ON CONFLICT(user_id) DO UPDATE SET "
            "  bot_wins       = bot_wins + 1, "
            "  current_streak = 0",
            (user_id,),
        )
        conn.commit()
        row = conn.execute(
            "SELECT user_wins, bot_wins FROM game_scores WHERE user_id = ?", (user_id,)
        ).fetchone()
        return (row["user_wins"], row["bot_wins"])

def get_full_scores(user_id: int) -> dict:
    """Return all anime-game stats including streaks."""
    with db_connect() as conn:
        row = conn.execute(
            "SELECT user_wins, bot_wins, current_streak, highest_streak "
            "FROM game_scores WHERE user_id = ?", (user_id,)
        ).fetchone()
        if row:
            return {
                "wins": row["user_wins"], "losses": row["bot_wins"],
                "current_streak": row["current_streak"],
                "highest_streak": row["highest_streak"],
            }
        return {"wins": 0, "losses": 0, "current_streak": 0, "highest_streak": 0}

def get_game_rank(user_id: int) -> int:
    """Return the 1-based rank of the user in the anime game leaderboard."""
    with db_connect() as conn:
        _row = conn.execute(
            "SELECT user_wins FROM game_scores WHERE user_id = ?", (user_id,)
        ).fetchone()
        uw = _row["user_wins"] if _row else 0
        r = conn.execute(
            "SELECT COUNT(*) as cnt FROM game_scores "
            "WHERE user_wins > ? OR (user_wins = ? AND user_id < ?)",
            (uw, uw, user_id),
        ).fetchone()["cnt"]
        return r + 1

def get_num_scores(user_id: int) -> tuple:
    with db_connect() as conn:
        row = conn.execute(
            "SELECT user_wins, bot_wins FROM num_game_scores WHERE user_id = ?", (user_id,)
        ).fetchone()
        return (row["user_wins"], row["bot_wins"]) if row else (0, 0)

def get_num_rank(user_id: int) -> int:
    """Return the 1-based rank of the user in the number game leaderboard."""
    with db_connect() as conn:
        _row = conn.execute(
            "SELECT user_wins FROM num_game_scores WHERE user_id = ?", (user_id,)
        ).fetchone()
        uw = _row["user_wins"] if _row else 0
        r = conn.execute(
            "SELECT COUNT(*) as cnt FROM num_game_scores "
            "WHERE user_wins > ? OR (user_wins = ? AND user_id < ?)",
            (uw, uw, user_id),
        ).fetchone()["cnt"]
        return r + 1

def increment_num_user_win(user_id: int) -> tuple:
    with db_connect() as conn:
        conn.execute(
            "INSERT INTO num_game_scores (user_id, user_wins, bot_wins, current_streak, highest_streak) "
            "VALUES (?, 1, 0, 1, 1) "
            "ON CONFLICT(user_id) DO UPDATE SET "
            "  user_wins      = user_wins + 1, "
            "  current_streak = current_streak + 1, "
            "  highest_streak = MAX(highest_streak, current_streak + 1)",
            (user_id,),
        )
        conn.commit()
        row = conn.execute(
            "SELECT user_wins, bot_wins FROM num_game_scores WHERE user_id = ?", (user_id,)
        ).fetchone()
        return (row["user_wins"], row["bot_wins"])

def get_full_num_scores(user_id: int) -> dict:
    """Return all number-game stats including streaks."""
    with db_connect() as conn:
        row = conn.execute(
            "SELECT user_wins, bot_wins, current_streak, highest_streak "
            "FROM num_game_scores WHERE user_id = ?", (user_id,)
        ).fetchone()
        if row:
            return {
                "wins": row["user_wins"], "losses": row["bot_wins"],
                "current_streak": row["current_streak"],
                "highest_streak": row["highest_streak"],
            }
        return {"wins": 0, "losses": 0, "current_streak": 0, "highest_streak": 0}

def get_num_leaderboard(limit: int = 10) -> list:
    with db_connect() as conn:
        rows = conn.execute(
            "SELECT user_id, user_wins, bot_wins FROM num_game_scores "
            "WHERE user_wins > 0 OR bot_wins > 0 "
            "ORDER BY user_wins DESC LIMIT ?",
            (limit,)
        ).fetchall()
        return [(r["user_id"], r["user_wins"], r["bot_wins"]) for r in rows]

def increment_num_bot_win(user_id: int) -> tuple:
    with db_connect() as conn:
        conn.execute(
            "INSERT INTO num_game_scores (user_id, user_wins, bot_wins, current_streak, highest_streak) "
            "VALUES (?, 0, 1, 0, 0) "
            "ON CONFLICT(user_id) DO UPDATE SET "
            "  bot_wins       = bot_wins + 1, "
            "  current_streak = 0",
            (user_id,),
        )
        conn.commit()
        row = conn.execute(
            "SELECT user_wins, bot_wins FROM num_game_scores WHERE user_id = ?", (user_id,)
        ).fetchone()
        return (row["user_wins"], row["bot_wins"])

# --- 3. Bot setup ---
TOKEN = os.getenv('DISCORD_TOKEN')

intents = discord.Intents.default()
intents.message_content = True
bot = commands.Bot(command_prefix='!', intents=intents)

# --- 4. Channel IDs ---
COMMANDS_CHANNEL_ID   = 1471327597479727295  # Commands channel
SEARCH_CHANNEL_ID     = 1522550975058018334  # Search anime by name (!s)
GENRE_SEARCH_CHANNEL_ID = 1525860098658930758  # Genre/description search (!g)
SUGGEST_CHANNEL_ID    = 1522550638385561712   # unchanged
AUTO_TREND_CHANNEL_ID = 1522550509452529714  # Post every 30 mins
IMAGE_SEARCH_CHANNEL_ID = 1522552176042447008  # Search anime by photo
GAME_CHANNEL_ID       = 1515816969738387626  # Guess the anime game
FACT_GAME_CHANNEL_ID  = 1499714928309964820  # !l Fact-guess game

# Genres that are always blocked in search results
BLOCKED_GENRES_SET = {"hentai", "ecchi"}

# Anime titles that must never appear in the !a game (any known title variant matches).
# Add entries in lowercase — matching is case-insensitive.
GAME_TITLE_BLACKLIST: set = {
    "ires out",
}

def _is_game_blacklisted(anime: dict) -> bool:
    """Return True if any title variant of the anime is in GAME_TITLE_BLACKLIST."""
    candidates = []
    for key in ("title", "title_english", "title_japanese"):
        val = anime.get(key)
        if val:
            candidates.append(val)
    for syn in (anime.get("titles") or []):
        t = syn.get("title")
        if t:
            candidates.append(t)
    return any(c.lower() in GAME_TITLE_BLACKLIST for c in candidates)

# Tracks the last 100 auto-posted anime titles to prevent repeats
recent_auto_posts: deque = deque(maxlen=100)

def _has_blocked_genre(anime: dict) -> bool:
    """Return True if the anime dict contains hentai or ecchi genres."""
    genres = [g.get("name", "").lower() for g in (anime.get("genres") or [])]
    return any(g in BLOCKED_GENRES_SET for g in genres)

BLOCKED_MSG = "ههه يا مشاكس! هذا الانمي عيب رح تابع drifters <:emoji_388:1525859619589849179>"

user_search_results = {}

@bot.event
async def on_ready():
    print(f'--- [ بوت قاردن متصل الآن وشغال 24/7 ] ---')
    print(f'Logged in as {bot.user.name}')
    await bot.change_presence(
        activity=discord.Activity(
            type=discord.ActivityType.watching,
            name="drifters / Steins Gate / hellsing"
        )
    )
    bot.add_view(SaveAnimeView())
    bot.add_view(AutoPostView())
    if not auto_trend_task.is_running():
        auto_trend_task.start()


# --- Save button view ---
class SaveAnimeView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="حفظ / Save",
        style=discord.ButtonStyle.success,
        emoji="⛱️",
        custom_id="garden:save_anime",
    )
    async def save_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        msg = interaction.message
        if not msg or not msg.embeds:
            await interaction.response.send_message(
                "⚠️ لم أتمكن من قراءة بيانات الأنمي.", ephemeral=True
            )
            return
        title = msg.embeds[0].title
        if not title:
            await interaction.response.send_message(
                "⚠️ لا يوجد عنوان لحفظه.", ephemeral=True
            )
            return
        added = add_to_watchlist(interaction.user.id, title)
        if added:
            await interaction.response.send_message(
                f"✅ تمت الإضافة لقائمتك! **{title}**", ephemeral=True
            )
        else:
            await interaction.response.send_message(
                f"موجود بالفعل في قائمتك: **{title}**", ephemeral=True
            )

# --- @ Me button view (used in auto-posts) ---
NOTIFY_ROLE_ID = 1518950876839153754

class AutoPostView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="@ Me",
        style=discord.ButtonStyle.primary,
        emoji=discord.PartialEmoji(name="tag", id=1507099268954067055),
        custom_id="garden:notify_me",
    )
    async def notify_me_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        role = interaction.guild.get_role(NOTIFY_ROLE_ID)
        if role is None:
            await interaction.response.send_message(
                "⚠️ لم أتمكن من إيجاد الرول.", ephemeral=True
            )
            return
        has_role = role in interaction.user.roles
        try:
            if has_role:
                await interaction.user.remove_roles(role)
                await interaction.response.send_message(
                    "تم! الآن سحبت الرتبة منك.\n- إضغط مرة ثانية عشان تحصلها <:tagnk:1507102714541117632>",
                    ephemeral=True,
                )
            else:
                await interaction.user.add_roles(role)
                await interaction.response.send_message(
                    "تم! سوف يأتيك اشعار عندما ينزل انمي جديد! غالباً كل  12 ساعه.\n- إضغط مرة ثانية عشان توخر الرتبة <:tagnk:1507102714541117632>",
                    ephemeral=True,
                )
        except discord.Forbidden:
            await interaction.response.send_message(
                "⚠️ ليس لدي صلاحية لتعديل اللول.", ephemeral=True
            )

    @discord.ui.button(
        label="حفظ / Save",
        style=discord.ButtonStyle.success,
        emoji="⛱️",
        custom_id="garden:save_anime_autopost",
    )
    async def save_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        msg = interaction.message
        if not msg or not msg.embeds:
            await interaction.response.send_message(
                "⚠️ لم أتمكن من قراءة بيانات الأنمي.", ephemeral=True
            )
            return
        title = msg.embeds[0].title
        if not title:
            await interaction.response.send_message(
                "⚠️ لا يوجد عنوان لحفظه.", ephemeral=True
            )
            return
        added = add_to_watchlist(interaction.user.id, title)
        if added:
            await interaction.response.send_message(
                f"✅ تمت الإضافة لقائمتك! **{title}**", ephemeral=True
            )
        else:
            await interaction.response.send_message(
                f"موجود بالفعل في قائمتك: **{title}**", ephemeral=True
            )

# --- 5. Helpers ---
async def wrong_channel(ctx, allowed_id: int) -> bool:
    if ctx.channel.id != allowed_id:
        await ctx.send(
            f"⚠️ هذا الأمر يعمل فقط في: <#{allowed_id}>",
            delete_after=5,
        )
        return True
    return False

def jikan_get(path: str, params: dict = None, retries: int = 2, backoff: float = 1.0):
    """Call the Jikan v4 API. Fails fast (6 s timeout, 2 retries max) so callers
    can fall back to AniList / Kitsu without blocking for 45+ seconds."""
    import time
    url = f"https://api.jikan.moe/v4/{path.lstrip('/')}"
    last_err = None
    for attempt in range(retries):
        try:
            resp = requests.get(url, params=params, timeout=6)
            if resp.status_code == 200:
                return resp.json()
            if resp.status_code == 429:
                retry_after = float(resp.headers.get("Retry-After", backoff * (attempt + 1)))
                time.sleep(min(retry_after, 6))
                continue
            if resp.status_code in (502, 503, 504):
                time.sleep(backoff * (attempt + 1))
                continue
            resp.raise_for_status()
        except requests.exceptions.Timeout:
            last_err = "timeout"
            time.sleep(backoff * (attempt + 1))
        except Exception as e:
            last_err = str(e)
            time.sleep(backoff * (attempt + 1))
    raise RuntimeError(f"Jikan API unavailable after {retries} attempts (last error: {last_err})")

def anilist_game_fetch(page: int) -> list:
    """
    Fetch a page of high-quality anime WITH their main characters from AniList in one request.
    Returns a list of (anime_compat_dict, characters_list) tuples ready for the !a game.
    Used as fallback when Jikan is unavailable.
    """
    graphql = """
    query ($page: Int) {
      Page(page: $page, perPage: 25) {
        media(type: ANIME, sort: SCORE_DESC, isAdult: false, averageScore_greater: 75) {
          id idMal
          title { romaji english }
          synonyms
          characters(role: MAIN, sort: FAVOURITES_DESC, page: 1, perPage: 8) {
            nodes {
              name { full }
              image { large }
            }
          }
        }
      }
    }
    """
    resp = requests.post(
        "https://graphql.anilist.co",
        json={"query": graphql, "variables": {"page": page}},
        timeout=10,
    )
    media_list = ((resp.json().get("data") or {}).get("Page") or {}).get("media") or []
    results = []
    for m in media_list:
        anime_dict = {
            "mal_id": m.get("idMal"),
            "title": m["title"].get("romaji") or "",
            "title_english": m["title"].get("english") or "",
            "title_japanese": "",
            "titles": [{"title": s} for s in (m.get("synonyms") or [])],
        }
        chars = []
        for node in ((m.get("characters") or {}).get("nodes") or []):
            img_url = (node.get("image") or {}).get("large", "")
            if img_url and "questionmark" not in img_url:
                chars.append({
                    "character": {
                        "name": node["name"]["full"],
                        "images": {"jpg": {"image_url": img_url}},
                    },
                    "role": "Main",
                })
        results.append((anime_dict, chars))
    return results


def anilist_auto_post(page: int, sort: str = "SCORE_DESC") -> dict | None:
    """
    Fetch a random ≥6.0 anime from AniList for the auto-posting feature.
    `sort` can be SCORE_DESC, POPULARITY_DESC, TRENDING_DESC, or FAVOURITES_DESC.
    Returns a Jikan-compatible dict, or None if nothing fresh/clean was found.
    """
    import re as _re_ap
    graphql = f"""
    query ($page: Int) {{
      Page(page: $page, perPage: 25) {{
        media(type: ANIME, sort: {sort}, isAdult: false, averageScore_greater: 60) {{
          id
          title {{ romaji english }}
          description(asHtml: false)
          averageScore
          startDate {{ year }}
          genres
          coverImage {{ extraLarge }}
          siteUrl
          episodes
        }}
      }}
    }}
    """
    resp = requests.post(
        "https://graphql.anilist.co",
        json={"query": graphql, "variables": {"page": page}},
        timeout=10,
    )
    media_list = ((resp.json().get("data") or {}).get("Page") or {}).get("media") or []
    clean = [
        m for m in media_list
        if not any(g.lower() in BLOCKED_GENRES_SET for g in (m.get("genres") or []))
        and (m.get("averageScore") or 0) >= 60
        and (m["title"].get("english") or m["title"].get("romaji") or "") not in recent_auto_posts
    ]
    if not clean:
        return None
    random.shuffle(clean)
    m = clean[0]
    synopsis = _re_ap.sub(r"<[^>]+>", "", m.get("description") or "")
    score_raw = m.get("averageScore")
    year = (m.get("startDate") or {}).get("year")
    return {
        "title": m["title"].get("english") or m["title"].get("romaji") or "???",
        "url": m.get("siteUrl"),
        "synopsis": synopsis,
        "score": round(score_raw / 10, 1) if score_raw else "N/A",
        "episodes": m.get("episodes") or "N/A",
        "images": {"jpg": {"large_image_url": (m.get("coverImage") or {}).get("extraLarge", "")}},
        "genres": [{"name": g} for g in (m.get("genres") or [])],
        "aired": {"from": str(year) if year else None},
    }


def kitsu_search(query: str) -> dict | None:
    """Search Kitsu API — has real fuzzy/typo-tolerant search. Returns Jikan-compatible dict."""
    try:
        resp = requests.get(
            "https://kitsu.io/api/edge/anime",
            params={"filter[text]": query, "page[limit]": 1},
            headers={"Accept": "application/vnd.api+json"},
            timeout=12,
        )
        data = resp.json().get("data") or []
        if not data:
            return None
        attrs = data[0]["attributes"]
        title = (attrs.get("titles") or {}).get("en") or attrs.get("canonicalTitle") or query
        score_raw = attrs.get("averageRating")
        poster = (attrs.get("posterImage") or {}).get("large", "")
        return {
            "title": title,
            "url": f"https://kitsu.io/anime/{data[0]['id']}",
            "synopsis": attrs.get("synopsis") or "",
            "score": round(float(score_raw) / 10, 1) if score_raw else "N/A",
            "episodes": attrs.get("episodeCount") or "N/A",
            "images": {"jpg": {"large_image_url": poster}},
        }
    except Exception as e:
        print(f"[Kitsu] search error: {e}")
        return None


def anilist_search(query: str) -> dict | None:
    """Search AniList API — fallback when Jikan is unavailable. Returns Jikan-compatible dict."""
    graphql = """
    query ($search: String) {
      Media(search: $search, type: ANIME, sort: SEARCH_MATCH) {
        title { romaji english }
        description(asHtml: false)
        averageScore
        episodes
        coverImage { large }
        siteUrl
        genres
      }
    }
    """
    try:
        resp = requests.post(
            "https://graphql.anilist.co",
            json={"query": graphql, "variables": {"search": query}},
            timeout=12,
        )
        media = (resp.json().get("data") or {}).get("Media")
        if not media:
            return None
        title = media["title"].get("english") or media["title"].get("romaji") or query
        score_raw = media.get("averageScore")
        synopsis = (media.get("description") or "")
        import re as _re2
        synopsis = _re2.sub(r"<[^>]+>", "", synopsis)
        return {
            "title": title,
            "url": media.get("siteUrl"),
            "synopsis": synopsis,
            "score": round(score_raw / 10, 1) if score_raw else "N/A",
            "episodes": media.get("episodes") or "N/A",
            "images": {"jpg": {"large_image_url": (media.get("coverImage") or {}).get("large", "")}},
            "genres": [{"name": g} for g in (media.get("genres") or [])],
        }
    except Exception as e:
        print(f"[AniList] search error: {e}")
        return None


def safe_translate_ar(text: str, max_chars: int = 500) -> str:
    snippet = (text or "")[:max_chars]
    if not snippet:
        return "لا يوجد وصف."
    try:
        return GoogleTranslator(source='auto', target='ar').translate(snippet)
    except Exception:
        return snippet

# --- 6. Watchlist commands ---
WATCHLIST_PAGE_SIZE = 10

def _build_watchlist_embed(user, titles: list, page: int, total_pages: int) -> discord.Embed:
    start = page * WATCHLIST_PAGE_SIZE
    chunk = titles[start:start + WATCHLIST_PAGE_SIZE]
    body = "\n".join([f"`{start + i + 1}.` {t}" for i, t in enumerate(chunk)])
    embed = discord.Embed(
        title=f"📋 قائمة {user.display_name}",
        description=body or "—",
        color=discord.Color.green(),
    )
    embed.set_footer(
        text=f"صفحة {page + 1} من {total_pages} • المجموع: {len(titles)} أنمي"
    )
    return embed


class ConfirmClearView(discord.ui.View):
    def __init__(self, owner_id: int, parent_message=None):
        super().__init__(timeout=30.0)
        self.owner_id = owner_id
        self.parent_message = parent_message

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "⚠️ هذا التأكيد ليس لك.", ephemeral=True
            )
            return False
        return True

    @discord.ui.button(label="Confirm Clear", style=discord.ButtonStyle.danger, emoji="🗑️")
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        removed = clear_watchlist(self.owner_id)
        await interaction.response.edit_message(
            content=f"🗑️ تم مسح قائمتك بالكامل ({removed} عنصر).",
            view=None,
        )
        if self.parent_message:
            try:
                empty_embed = discord.Embed(
                    title=f"📋 قائمة {interaction.user.display_name}",
                    description="القائمة فارغة الآن.",
                    color=discord.Color.green(),
                )
                empty_embed.set_footer(text="المجموع: 0 أنمي")
                await self.parent_message.edit(embed=empty_embed, view=None)
            except Exception:
                pass

    @discord.ui.button(label="إلغاء / Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content="تم الإلغاء.", view=None)


class WatchlistView(discord.ui.View):
    def __init__(self, owner_id: int, titles: list):
        super().__init__(timeout=120.0)
        self.owner_id = owner_id
        self.titles = titles
        self.page = 0
        self.total_pages = max(1, (len(titles) + WATCHLIST_PAGE_SIZE - 1) // WATCHLIST_PAGE_SIZE)
        self._sync_buttons()

    def _sync_buttons(self):
        self.prev_button.disabled = self.page <= 0
        self.next_button.disabled = self.page >= self.total_pages - 1

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "⚠️ هذه القائمة ليست لك.", ephemeral=True
            )
            return False
        return True

    @discord.ui.button(label="السابق", style=discord.ButtonStyle.secondary, emoji="◀️")
    async def prev_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page = max(0, self.page - 1)
        self._sync_buttons()
        embed = _build_watchlist_embed(interaction.user, self.titles, self.page, self.total_pages)
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="التالي", style=discord.ButtonStyle.secondary, emoji="▶️")
    async def next_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page = min(self.total_pages - 1, self.page + 1)
        self._sync_buttons()
        embed = _build_watchlist_embed(interaction.user, self.titles, self.page, self.total_pages)
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="Clear All", style=discord.ButtonStyle.danger, emoji="🧹")
    async def clear_all(self, interaction: discord.Interaction, button: discord.ui.Button):
        confirm_view = ConfirmClearView(self.owner_id, parent_message=interaction.message)
        await interaction.response.send_message(
            "⚠️ هل أنت متأكد؟ سيتم حذف **كل** الأنميات من قائمتك. هذا الإجراء لا يمكن التراجع عنه.",
            view=confirm_view,
            ephemeral=True,
        )


@bot.command(name="قائمتي")
@commands.cooldown(rate=1, per=3.0, type=commands.BucketType.user)
async def show_watchlist(ctx):
    if await wrong_channel(ctx, COMMANDS_CHANNEL_ID):
        return
    titles = get_watchlist(ctx.author.id)
    if not titles:
        await ctx.send("قائمتك فارغة! اعمل ريبلاي على أنمي بكلمة `حفظ` عشان تضيفه.")
        return
    view = WatchlistView(ctx.author.id, titles)
    embed = _build_watchlist_embed(ctx.author, titles, 0, view.total_pages)
    await ctx.send(embed=embed, view=view)


@bot.command(name="حذف")
@commands.cooldown(rate=1, per=3.0, type=commands.BucketType.user)
async def delete_anime(ctx, *, args: str = ""):
    if await wrong_channel(ctx, COMMANDS_CHANNEL_ID):
        return
    arg = args.strip()
    if not arg:
        await ctx.send(
            "⚠️ الاستخدام: `!حذف <رقم>`\n"
            "استخدم `!قائمتي` لمعرفة أرقام الأنميات."
        )
        return
    arabic_to_eng = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
    arg_norm = arg.translate(arabic_to_eng)
    try:
        index = int(arg_norm)
    except ValueError:
        await ctx.send("⚠️ الرقم غير صحيح. مثال: `!حذف 3`")
        return
    titles = get_watchlist(ctx.author.id)
    if not titles:
        await ctx.send("قائمتك فارغة.")
        return
    if index < 1 or index > len(titles):
        await ctx.send(
            f"⚠️ الرقم خارج النطاق. قائمتك فيها **{len(titles)}** أنمي. "
            f"استخدم `!قائمتي` للأرقام الصحيحة."
        )
        return
    target_title = titles[index - 1]
    if delete_from_watchlist(ctx.author.id, target_title):
        await ctx.send(f"✅ تم حذف الأنمي من قائمتك: **{target_title}**")
    else:
        await ctx.send("⚠️ لم أتمكن من حذف الأنمي.")


@bot.command(name="مسح_قائمتي")
@commands.cooldown(rate=1, per=3.0, type=commands.BucketType.user)
async def clear_watchlist_cmd(ctx):
    if await wrong_channel(ctx, COMMANDS_CHANNEL_ID):
        return
    removed = clear_watchlist(ctx.author.id)
    if removed:
        await ctx.send(f"🗑️ تم مسح {removed} عنصر من قائمتك.")
    else:
        await ctx.send("قائمتك فارغة أصلاً.")


# --- 7. Trending ---
@bot.command(name="ترند")
@commands.cooldown(rate=1, per=3.0, type=commands.BucketType.user)
async def trending_anime(ctx):
    if await wrong_channel(ctx, COMMANDS_CHANNEL_ID):
        return
    try:
        res = jikan_get("top/anime", {"limit": "5"})
    except Exception as e:
        print(f"Trend error: {e}")
        await ctx.send("⚠️ فشل جلب الترند.")
        return
    embed = discord.Embed(title="🔥 أفضل 5 أنميات حالياً", color=discord.Color.gold())
    for i, anime in enumerate(res.get('data', []), 1):
        embed.add_field(
            name=f"{i}. {anime['title']}",
            value=f"⭐ {anime.get('score', 'N/A')}",
            inline=False,
        )
    await ctx.send(embed=embed)


# --- 8. Advanced search ---
GENRE_MAP = {
    "اكشن": 1, "أكشن": 1, "action": 1,
    "مغامرة": 2, "مغامرات": 2, "adventure": 2,
    "كوميدي": 4, "كوميديا": 4, "comedy": 4,
    "دراما": 8, "drama": 8,
    "فانتازيا": 10, "خيال": 10, "fantasy": 10,
    "رعب": 14, "horror": 14,
    "غموض": 7, "mystery": 7,
    "رومانسي": 22, "رومانسية": 22, "romance": 22,
    "خيال_علمي": 24, "sci-fi": 24, "scifi": 24, "علمي": 24,
    "شريحة_حياة": 36, "slice": 36,
    "رياضة": 30, "رياضي": 30, "sports": 30,
    "خارق": 37, "supernatural": 37,
    "اثارة": 41, "إثارة": 41, "thriller": 41,
    "ميكا": 18, "mecha": 18,
    "موسيقى": 19, "music": 19,
    "مدرسي": 23, "school": 23,
    "نفسي": 40, "psychological": 40,
    "تاريخي": 13, "historical": 13,
    "عسكري": 38, "military": 38,
    "اسيكاي": 62, "isekai": 62, "إيسيكاي": 62,
}

def _format_genre_help() -> str:
    seen = set()
    items = []
    for name, gid in GENRE_MAP.items():
        if gid in seen:
            continue
        seen.add(gid)
        items.append(name)
    return "، ".join(items)

@bot.command(name="بحث_متقدم")
@commands.cooldown(rate=1, per=3.0, type=commands.BucketType.user)
async def advanced_search(ctx, *, args: str = ""):
    if await wrong_channel(ctx, COMMANDS_CHANNEL_ID):
        return
    parts = args.strip().split()
    if not parts:
        embed = discord.Embed(
            title="🔎 طريقة الاستخدام",
            description=(
                "`!بحث_متقدم <النوع> [الحد_الأدنى_للتقييم]`\n\n"
                "**أمثلة:**\n"
                "• `!بحث_متقدم اكشن`\n"
                "• `!بحث_متقدم رومانسي 8`\n"
                "• `!بحث_متقدم mystery 7.5`\n\n"
                f"**الأنواع المتاحة:**\n{_format_genre_help()}"
            ),
            color=discord.Color.orange(),
        )
        await ctx.send(embed=embed)
        return
    genre_id = GENRE_MAP.get(parts[0].lower())
    if genre_id is None:
        await ctx.send(
            f"⚠️ لم أعرف النوع `{parts[0]}`. اكتب `!بحث_متقدم` لعرض الأنواع المتاحة."
        )
        return
    min_score = None
    if len(parts) >= 2:
        try:
            min_score = float(parts[1].replace(",", "."))
            if not (0 <= min_score <= 10):
                raise ValueError()
        except ValueError:
            await ctx.send("⚠️ التقييم يجب أن يكون رقماً بين 0 و 10.")
            return
    async with ctx.typing():
        params = {
            "genres": str(genre_id),
            "order_by": "score",
            "sort": "desc",
            "limit": "5",
            "sfw": "true",
        }
        if min_score is not None:
            params["min_score"] = str(min_score)
        try:
            res = jikan_get("anime", params)
        except Exception as e:
            print(f"Advanced search error: {e}")
            await ctx.send("⚠️ فشل الاتصال بقاعدة البيانات.")
            return
        results = res.get("data") or []
        if not results:
            await ctx.send("لم أجد أي نتائج بهذه الفلاتر.")
            return
        title_bits = [f"النوع: {parts[0]}"]
        if min_score is not None:
            title_bits.append(f"التقييم ≥ {min_score}")
        embed = discord.Embed(
            title=f"🔎 بحث متقدم — {' | '.join(title_bits)}",
            color=discord.Color.purple(),
        )
        for i, anime in enumerate(results, 1):
            year = (anime.get("aired") or {}).get("from") or ""
            year = year[:4] if year else "—"
            embed.add_field(
                name=f"{i}. {anime['title']}",
                value=(
                    f"⭐ {anime.get('score', 'N/A')} | "
                    f"📺 {anime.get('episodes', '?')} حلقة | "
                    f"📅 {year}\n{anime.get('url', '')}"
                ),
                inline=False,
            )
        embed.set_footer(text="بوت قاردن | بحث متقدم")
        await ctx.send(embed=embed)


# --- 9. Random anime ---
@bot.command(name="عشوائي")
@commands.cooldown(rate=1, per=3.0, type=commands.BucketType.user)
async def random_anime(ctx, *, args: str = ""):
    if await wrong_channel(ctx, COMMANDS_CHANNEL_ID):
        return
    parts = args.strip().split()
    genre_id = None
    genre_label = None
    if parts:
        genre_id = GENRE_MAP.get(parts[0].lower())
        if genre_id is None:
            await ctx.send(
                f"⚠️ لم أعرف النوع `{parts[0]}`. اكتب `!بحث_متقدم` لعرض الأنواع المتاحة."
            )
            return
        genre_label = parts[0]
    async with ctx.typing():
        try:
            if genre_id is None:
                res = jikan_get("random/anime", {"sfw": "true"})
                anime = res.get("data")
                if not anime:
                    await ctx.send("⚠️ تعذر جلب أنمي عشوائي.")
                    return
            else:
                page = random.randint(1, 3)
                res = jikan_get("anime", {
                    "genres": str(genre_id),
                    "order_by": "score",
                    "sort": "desc",
                    "limit": "25",
                    "page": str(page),
                    "sfw": "true",
                })
                pool = res.get("data") or []
                if not pool:
                    await ctx.send("لم أجد أي أنمي بهذا النوع.")
                    return
                anime = random.choice(pool)
        except Exception as e:
            print(f"Random error: {e}")
            await ctx.send("⚠️ فشل الاتصال بقاعدة البيانات.")
            return
        synopsis_ar = safe_translate_ar(anime.get("synopsis"))
        embed = discord.Embed(
            title=anime['title'],
            url=anime.get('url'),
            description=f"**القصة:**\n{synopsis_ar}",
            color=discord.Color.teal(),
        )
        try:
            embed.set_thumbnail(url=anime['images']['jpg']['large_image_url'])
        except Exception:
            pass
        embed.add_field(name="⭐ التقييم", value=anime.get('score', 'N/A'), inline=True)
        embed.add_field(name="📺 الحلقات", value=anime.get('episodes', 'N/A'), inline=True)
        year = (anime.get("aired") or {}).get("from") or ""
        embed.add_field(name="📅 السنة", value=(year[:4] if year else "—"), inline=True)
        footer = f"اختيار عشوائي — {genre_label}" if genre_label else "اختيار عشوائي"
        embed.set_footer(text=f"{footer} | بوت قاردن")
        await ctx.send(embed=embed, view=SaveAnimeView())


# --- 9b. !s — Search anime by name (SEARCH_CHANNEL_ID only) ---
@bot.command(name="s")
async def search_anime_cmd(ctx, *, query: str = ""):
    if ctx.channel.id != SEARCH_CHANNEL_ID:
        await ctx.send(
            f"-# هذا الأمر يعمل فقط في <#{SEARCH_CHANNEL_ID}>",
            delete_after=8,
        )
        return
    if not query:
        await ctx.send(
            "⚠️ اكتب اسم الأنمي بعد الأمر.\nمثال: `!s Lookism`",
            delete_after=10,
        )
        return
    # Pre-search block on explicit forbidden keywords
    if any(w in query.lower() for w in BLOCKED_GENRES_SET):
        await ctx.send(BLOCKED_MSG)
        return
    async with ctx.typing():
        loop = asyncio.get_running_loop()
        anime_data = None

        # ── Step 1: try Jikan (with built-in retry logic) ──
        try:
            res = await loop.run_in_executor(
                None, lambda: jikan_get("anime", {"q": query, "limit": "5"})
            )
            if res.get("data"):
                anime_data = res["data"][0]
            else:
                # Jikan found nothing → try with English translation
                try:
                    q_en = await loop.run_in_executor(
                        None,
                        lambda: GoogleTranslator(source="auto", target="en").translate(query),
                    )
                except Exception:
                    q_en = query
                if q_en and q_en.lower() != query.lower():
                    res2 = await loop.run_in_executor(
                        None, lambda: jikan_get("anime", {"q": q_en, "limit": "5"})
                    )
                    if res2.get("data"):
                        anime_data = res2["data"][0]
        except Exception as e:
            print(f"[!s] Jikan failed: {e}")

        # ── Step 2: fallback to AniList ──
        if not anime_data:
            anime_data = await loop.run_in_executor(None, lambda: anilist_search(query))

        # ── Step 3: fallback to Kitsu (fuzzy/typo-tolerant) ──
        if not anime_data:
            anime_data = await loop.run_in_executor(None, lambda: kitsu_search(query))

        # ── Step 4: blocked genre check ──
        if anime_data and _has_blocked_genre(anime_data):
            await ctx.send(BLOCKED_MSG)
            return

        # ── Step 5: send result or error ──
        if anime_data:
            await send_anime_embed(
                ctx.message, anime_data, "بحث بالاسم 🔍",
                query, field_label="🔍 البحث عن"
            )
        else:
            await ctx.send(f"❌ ما لقيت نتائج لـ **{query}**. تأكد من الاسم وحاول مرة ثانية.")


# --- 9c. !g — Search anime by genre or description (GENRE_SEARCH_CHANNEL_ID only) ---
@bot.command(name="g")
@commands.cooldown(rate=1, per=4.0, type=commands.BucketType.user)
async def genre_search_cmd(ctx, *, query: str = ""):
    if ctx.channel.id != GENRE_SEARCH_CHANNEL_ID:
        await ctx.send(
            f"-# هذا الأمر يعمل فقط في <#{GENRE_SEARCH_CHANNEL_ID}>",
            delete_after=8,
        )
        return
    if not query:
        await ctx.send(
            "⚠️ اكتب النوع أو وصف الأنمي بعد الأمر.\n"
            "مثال: `!g ايسيكاي`  أو  `!g بطل فقير`",
            delete_after=10,
        )
        return

    # Block explicit forbidden keywords in the query itself
    if any(w in query.lower() for w in BLOCKED_GENRES_SET):
        await ctx.send(BLOCKED_MSG)
        return

    async with ctx.typing():
        loop = asyncio.get_running_loop()
        anime_data = None

        # ── Check if query matches a known genre keyword ──
        genre_id = GENRE_MAP.get(query.strip().lower())

        if genre_id:
            # Genre keyword search — pull top results and pick a random clean one
            try:
                res = await loop.run_in_executor(
                    None, lambda: jikan_get("anime", {
                        "genres": str(genre_id),
                        "order_by": "score",
                        "sort": "desc",
                        "limit": "25",
                        "sfw": "true",
                    })
                )
                clean = [
                    a for a in (res.get("data") or [])
                    if not _has_blocked_genre(a) and (a.get("score") or 0) >= 6.0
                ]
                if clean:
                    anime_data = random.choice(clean[:10])
            except Exception as e:
                print(f"[!g] genre fetch error: {e}")
        else:
            # Description / free-text search — translate then search
            try:
                q_en = await loop.run_in_executor(
                    None,
                    lambda: GoogleTranslator(source="auto", target="en").translate(query),
                )
            except Exception:
                q_en = query

            for search_q in dict.fromkeys([query, q_en]):   # try original first, then translated
                if not search_q:
                    continue
                try:
                    res = await loop.run_in_executor(
                        None, lambda q=search_q: jikan_get("anime", {
                            "q": q, "limit": "10", "sfw": "true"
                        })
                    )
                    clean = [a for a in (res.get("data") or []) if not _has_blocked_genre(a)]
                    if clean:
                        anime_data = clean[0]
                        break
                except Exception as e:
                    print(f"[!g] keyword search error ({search_q}): {e}")

        # ── Blocked genre check on result ──
        if anime_data and _has_blocked_genre(anime_data):
            await ctx.send(BLOCKED_MSG)
            return

        # ── Send result or error ──
        if anime_data:
            await send_anime_embed(
                ctx.message, anime_data, "بحث بالنوع 🎭",
                query, field_label="🎭 البحث عن"
            )
        else:
            await ctx.send(
                f"❌ ما لقيت نتائج لـ **{query}**.\n"
                "جرب نوع ثاني مثل: `!g اكشن` أو `!g بطل فقير`"
            )


# --- 10. Auto-post: 1 PM and 10 PM Iraq time (UTC+3 → 10:00 and 19:00 UTC) ---
async def _do_auto_post():
    """Shared post logic used by the scheduler and the !post command."""
    channel = bot.get_channel(AUTO_TREND_CHANNEL_ID)
    if channel is None:
        print(f"Auto-suggest: channel {AUTO_TREND_CHANNEL_ID} not found.")
        return

    loop = asyncio.get_running_loop()

    # Rotate through different Jikan sort strategies so the pool is always fresh.
    # Wide page range (1–50) combined with varied ordering gives ~1250 unique slots.
    JIKAN_STRATEGIES = [
        {"order_by": "score",      "sort": "desc"},
        {"order_by": "popularity", "sort": "asc"},
        {"order_by": "members",    "sort": "desc"},
        {"order_by": "favorites",  "sort": "desc"},
        {"order_by": "rank",       "sort": "asc"},
    ]
    strategy = random.choice(JIKAN_STRATEGIES)
    res = None
    for attempt in range(2):
        page = random.randint(1, 50)
        try:
            params = {
                "min_score": "6",
                "limit": "25",
                "page": str(page),
                "sfw": "true",
                **strategy,
            }
            res = await loop.run_in_executor(
                None, lambda p=params: jikan_get("anime", p)
            )
            if res.get("data"):
                break
        except Exception as e:
            print(f"Auto-suggest fetch error (attempt {attempt+1}): {e}")
            res = None

    # ── Jikan failed — try AniList (always available) ──
    if not res or not res.get("data"):
        print("Auto-suggest: Jikan unavailable, falling back to AniList.")
        try:
            al_sort = random.choice(["SCORE_DESC", "POPULARITY_DESC", "TRENDING_DESC", "FAVOURITES_DESC"])
            al_page = random.randint(1, 30)
            anime = await loop.run_in_executor(None, lambda: anilist_auto_post(al_page, al_sort))
        except Exception as e:
            print(f"Auto-suggest AniList fallback error: {e}")
            anime = None
        if not anime:
            print("Auto-suggest: AniList also returned nothing, skipping cycle.")
            return
    else:
        def _is_clean(a):
            genres = [g.get("name", "").lower() for g in (a.get("genres") or [])]
            score = a.get("score") or 0
            title = a.get("title") or ""
            return (
                score >= 6.0
                and not any(g in BLOCKED_GENRES_SET for g in genres)
                and title not in recent_auto_posts
            )
        pool = [a for a in res["data"] if _is_clean(a)]
        if not pool:
            print("Auto-suggest: no fresh clean anime from Jikan this cycle, skipping.")
            return
        random.shuffle(pool)
        anime = pool[0]

    synopsis_ar = safe_translate_ar(anime.get("synopsis"))
    genres = [g.get("name") for g in (anime.get("genres") or []) if g.get("name")]
    genres_ar = ", ".join(genres) if genres else "—"
    year_raw = (anime.get("aired") or {}).get("from") or ""
    year = str(year_raw)[:4] if year_raw else "—"
    embed = discord.Embed(
        title=anime['title'],
        url=anime.get('url'),
        description=f"**القصة:**\n{synopsis_ar}",
        color=discord.Color.gold(),
    )
    try:
        embed.set_image(url=anime['images']['jpg']['large_image_url'])
    except Exception:
        pass
    embed.add_field(name="⭐ التقييم", value=str(anime.get('score', 'N/A')), inline=True)
    embed.add_field(name="📅 سنة الإنتاج", value=year, inline=True)
    embed.add_field(name="🎭 الأنواع", value=genres_ar, inline=False)
    embed.set_footer(text="قاردن | نشر تلقائي")
    try:
        await channel.send(
            content=f"<@&1518950876839153754> | New Legendary Drop! 🔥\nOnly 6.00+ Stars.",
            embed=embed,
            view=AutoPostView()
        )
        recent_auto_posts.append(anime['title'])
        print(f"Auto-suggest posted: {anime['title']} (history size: {len(recent_auto_posts)})")
    except Exception as e:
        print(f"Auto-suggest send error: {e}")

@tasks.loop(time=[
    datetime.time(hour=10, minute=0, tzinfo=datetime.timezone.utc),  # 1:00 PM Iraq (UTC+3)
    datetime.time(hour=19, minute=0, tzinfo=datetime.timezone.utc),  # 10:00 PM Iraq (UTC+3)
])
async def auto_trend_task():
    await _do_auto_post()

@auto_trend_task.before_loop
async def _before_auto_trend():
    await bot.wait_until_ready()


# --- !post command (admin-only manual trigger) ---
_POST_ALLOWED_USER = 1272854504462618659

@bot.command(name="post")
async def manual_post_cmd(ctx):
    if ctx.author.id != _POST_ALLOWED_USER:
        return
    await _do_auto_post()


# --- 11. Cooldown error handler ---
@bot.event
async def on_command_error(ctx, error):
    if isinstance(error, commands.CommandOnCooldown):
        seconds = round(error.retry_after, 1)
        await ctx.send(
            f"⏳ هدئ شوي! جرب مرة ثانية بعد **{seconds}** ثانية.",
            delete_after=5,
        )
        return
    raise error


# --- 12. Message handler ---
TRACE_MOE_THRESHOLD = 0.75

async def handle_image_search(message: discord.Message, attachment: discord.Attachment):
    async with message.channel.typing():
        try:
            encoded_url = urllib.parse.quote(attachment.url, safe='')
            res = requests.get(
                f"https://api.trace.moe/search?anilistInfo&url={encoded_url}",
                timeout=20,
            ).json()
        except Exception as e:
            print(f"[Image Search] trace.moe error: {e}")
            await message.reply("⚠️ تعذّر الوصول إلى محرك البحث. حاول مرة ثانية.")
            return
        results = res.get("result") or []
        if not results or results[0].get("similarity", 0) < TRACE_MOE_THRESHOLD:
            await message.reply("عذراً.. لم أستطع التعرف على الأنمي بدقة، هل لديك صورة أوضح؟")
            return
        top = results[0]
        anilist_info = top.get("anilist") or {}
        title_obj = anilist_info.get("title") or {}
        title = (
            title_obj.get("romaji")
            or title_obj.get("english")
            or title_obj.get("native")
        )
        if not title:
            await message.reply("عذراً.. لم أستطع التعرف على الأنمي بدقة، هل لديك صورة أوضح؟")
            return
        try:
            jikan_res = jikan_get("anime", {"q": title, "limit": "1"})
        except Exception as e:
            print(f"[Image Search] Jikan error: {e}")
            await message.reply("⚠️ وجدت الأنمي لكن تعذّر جلب تفاصيله. حاول مرة ثانية.")
            return
        data = jikan_res.get("data") or []
        if not data:
            await message.reply("عذراً.. لم أستطع التعرف على الأنمي بدقة، هل لديك صورة أوضح؟")
            return
        similarity_pct = round(top["similarity"] * 100, 1)
        await send_anime_embed(message, data[0], f"بحث بالصورة — {similarity_pct}% تطابق", title)


@bot.event
async def on_message(message):
    if message.author == bot.user:
        return

    is_reply = message.reference is not None
    is_mentioned = bot.user.mentioned_in(message)

    # (أ) "حفظ" in any channel — must be a reply to a bot embed
    if is_reply and message.content.strip() == "حفظ":
        try:
            ref_msg = await message.channel.fetch_message(message.reference.message_id)
        except Exception:
            ref_msg = None
        if ref_msg and ref_msg.author == bot.user and ref_msg.embeds:
            title = ref_msg.embeds[0].title
            if title:
                added = add_to_watchlist(message.author.id, title)
                if added:
                    await message.reply(f"✅ تم حفظ **{title}**")
                else:
                    await message.reply("موجود بالفعل في قائمتك.")
        return

    # (ب-0) Image search channel (trace.moe) — commands also work here
    if message.channel.id == IMAGE_SEARCH_CHANNEL_ID:
        image_attachments = [
            a for a in message.attachments
            if a.content_type and a.content_type.startswith("image/")
        ]
        if image_attachments:
            await handle_image_search(message, image_attachments[0])
        await bot.process_commands(message)
        return

    # (ب) Search by name channel — use !s command only
    if message.channel.id == SEARCH_CHANNEL_ID and message.channel.id != GAME_CHANNEL_ID:
        await bot.process_commands(message)
        return

    # (ج) Suggestion by description channel — commands also work here
    if message.channel.id == SUGGEST_CHANNEL_ID:
        if is_reply and message.content.strip() == "غير":
            uid = message.author.id
            data = user_search_results.get(uid)
            if data and len(data['results']) > 1:
                data['results'].pop(0)
                await send_anime_embed(
                    message, data['results'][0], "اقتراح بديل", data['query']
                )
            else:
                await message.reply("ما عندي اقتراحات أخرى. جرب وصف ثاني.")
            await bot.process_commands(message)
            return
        if is_mentioned:
            query = (
                message.content
                .replace(f'<@!{bot.user.id}>', '')
                .replace(f'<@{bot.user.id}>', '')
                .strip()
            )
            if query and query not in ("حفظ", "غير"):
                async with message.channel.typing():
                    try:
                        search_en = GoogleTranslator(source='auto', target='en').translate(query)
                        res = jikan_get("anime", {"q": search_en, "limit": "5"})
                        if res.get('data'):
                            user_search_results[message.author.id] = {
                                'results': res['data'],
                                'query': query,
                            }
                            await send_anime_embed(
                                message, res['data'][0], "اقتراح حسب وصفك", query
                            )
                        else:
                            await message.reply("لم أجد أي اقتراح يطابق وصفك.")
                    except Exception as e:
                        print(f"Suggest error: {e}")
        await bot.process_commands(message)
        return

    # (د) All other channels — allow commands only
    await bot.process_commands(message)


async def send_anime_embed(message, anime, footer_label, user_query, field_label="📝 البحث عن"):
    synopsis_ar = safe_translate_ar(anime.get('synopsis'))
    embed = discord.Embed(
        title=anime['title'],
        url=anime.get('url'),
        description=f"**القصة:**\n{synopsis_ar}",
        color=discord.Color.blue(),
    )
    try:
        embed.set_thumbnail(url=anime['images']['jpg']['large_image_url'])
    except Exception:
        pass
    embed.add_field(name="⭐ التقييم", value=anime.get('score', 'N/A'), inline=True)
    embed.add_field(name="📺 الحلقات", value=anime.get('episodes', 'N/A'), inline=True)
    embed.add_field(name=field_label, value=user_query, inline=False)
    embed.set_footer(text=f"{footer_label} | بوت قاردن")
    await message.reply(embed=embed, view=SaveAnimeView())


# --- 13. Guess the Anime game ---
USER_WIN_MESSAGES = [
    "وتفاك! اجابتك صح! بس لا تفرح هواي. راح انهيك بالانمي القادم {e}\n-# You {uw} | Me {bw}",
    "هاا؟! اوك اوك. احس انك تغش بس بمشيها لك. جرب تفوز المرا الجاية يا مشبوه {e}\n-# You {uw} | Me {bw}",
    "امم.! مدري ايش اقول بس تفو تعال مرا ثانية بس {e}\n-# You {uw} | Me {bw}",
    "اها كذا اللعب؟! طيب طيب. بشوفك شي ما شفته بحياتك. جرب مرا ثانية يعبد {e}\n-# You {uw} | Me {bw}",
    "يهوو! ينعل ابو اللعبة الي خلتني اختار انميات +8.0 نجوم بس! وربي لو ما الارشادات لأنهيك {e}\n-# You {uw} | Me {bw}",
    "باخي لااااا! كيف كذا مستحيل أيش في! استغفر الله بس. تعال ضدي مرا ثانية {e}\n-# You {uw} | Me {bw}",
    "يا كلب! انا اوريك تعال بس مرا ثانية {e}\n-# You {uw} | Me {bw}",
    "أنسى اللعب النظيف بعد! بوريك لعب عمرك ما شفته يالاسرائيلي {e}\n-# You {uw} | Me {bw}",
    "ابشرك.. غلبتك أكثر مما غلبتك ذنوبك يا غبي. لا تعيدها {e}\n-# You {uw} | Me {bw}",
    "يلا ابلع يالافريقي، لا تظن إنك صرت محنك، أنت مجرد حظ عاثر {e}\n-# You {uw} | Me {bw}",
    "مبروك، فزت بجولة، بس تاريخك كله خسارات يا فاشل {e}\n-# You {uw} | Me {bw}",
    "شوف وجهك بالمراية وأنت فرحان، قمة الذل. ابلع يا نكرة {e}\n-# You {uw} | Me {bw}",
    "تبي التصفيق؟ هاك: *تصفيق بارد*. مستوى زبالة كالعادة {e}\n-# You {uw} | Me {bw}",
    "تذكرت يوم كنت تلعب بشخصية \"ضعيفة\"؟ كنت تشبهها تماماً في ذكائك الآن {e}\n-# You {uw} | Me {bw}",
    "انت لسا تلعب؟ روح شوف لك حياة يا مهووس الأنمي {e}\n-# You {uw} | Me {bw}",
    "والله لو يدرون الأنميات إنك عرفتها، لغيروا اساميهم من كثر القرف {e}\n-# You {uw} | Me {bw}",
    "فوزك مجرد غلطة برمجية، لا تأخذ بنفسك مقلب يا ابن الـ... {e}\n-# You {uw} | Me {bw}",
    "هاردلك لي، ومبروك لحظك اللي أنقذك هالمرة. المرة الجاية بمسح فيك الأرض {e}\n-# You {uw} | Me {bw}",
    "اطلع برا قبل لا أغير رأيي وأطردك من السيرفر {e}\n-# You {uw} | Me {bw}",
    "فوزك غلطة برمجية، مثل غلطة والديك بإنجابك تماماً {e}\n-# You {uw} | Me {bw}",
    "حتى لو فزت، تظل مجرد عالة على السيرفر ومضيعة للأوكسجين {e}\n-# You {uw} | Me {bw}",
    "مبروك! فزت بجولة، هذي أكبر إنجاز بحياتك الفاشلة لحد الآن {e}\n-# You {uw} | Me {bw}",
    "لا تستانس، فوزك هذا مثل ريحة الزبالة.. يختفي بسرعة ويبقى أثره المقرف {e}\n-# You {uw} | Me {bw}",
    "عرفت الجواب؟ واضح إنك باحث عنه بـ Google، يا غبي يا مكشوف {e}\n-# You {uw} | Me {bw}",
    "انت تشبه الشخصية اللي بالصورة بالغباء، مبروك التشابه {e}\n-# You {uw} | Me {bw}",
    "عقلك شتغل لثانية وحدة بس؟ أكيد سخنت وتعبت، روح ارتاح يا تعبان {e}\n-# You {uw} | Me {bw}",
    "فوزك هذا يثبت إن الصدف ممكن تطلع مع الحشرات أحياناً {e}\n-# You {uw} | Me {bw}",
    "كنت بخلّي البوت يغلط عشان تفوز، شفت كيف أنا كريم مع المعاقين ذهنياً؟ {e}\n-# You {uw} | Me {bw}",
    "تبي بوسة على راسك لأنك عرفتها؟ روح بوس جدار، أصرف لك {e}\n-# You {uw} | Me {bw}",
    "الذكاء يهرب منك كل ما تقرب، كيف فزت؟ سر أعظم من سر الأنمي نفسه {e}\n-# You {uw} | Me {bw}",
    "فوزك هذا إهانة للأنمي وللشخصية وللسيرفر ولي شخصياً {e}\n-# You {uw} | Me {bw}",
    "يا حظك العاثر، فوزك يخليني أشك إن السيرفر فيه \"بوق\" يخلي الأغبياء يفوزون {e}\n-# You {uw} | Me {bw}",
    "لا تقلق، الجولة الجاية بمسح فيك وبكرامتك الأرض، استمتع بآخر لحظات فوزك {e}\n-# You {uw} | Me {bw}",
    "لو كنت مكانك، كنت حذفت حسابي من الخجل مو من الفرح، يا فاشل {e}\n-# You {uw} | Me {bw}",
    "مبروك فزت، الآن تقدر تروح تفتخر بإنجازك التافه قدام الجدار {e}\n-# You {uw} | Me {bw}",
    "فوزك هذا مثل فوز ذبابة في سباق طائرات، مجرد صدفة {e}\n-# You {uw} | Me {bw}",
    "لا ترفع خشمك، أنت لسا أغبى من أنك تفوز بذكائك {e}\n-# You {uw} | Me {bw}",
    "مبروك، ذكاؤك وصل لمستوى طفل عمره سنتين {e}\n-# You {uw} | Me {bw}",
    "أهنيك، عرفت الإجابة بعد ما أكلت الجولة كاملة تفكير {e}\n-# You {uw} | Me {bw}",
    "فوزك هو الدليل الوحيد على أن الصدف قد تحدث حتى للأغبياء {e}\n-# You {uw} | Me {bw}",
    "لا تفرح كثير، فوزك هذا كان خطأ تقني في السيستم {e}\n-# You {uw} | Me {bw}",
    "مبروك، الحين تقدر تروح تنام وأنت حاس إنك إنسان، يا مسكين {e}\n-# You {uw} | Me {bw}",
    "انتصارك هذا يذكرني بمدى انحدار مستوى السيرفر بوجودك {e}\n-# You {uw} | Me {bw}",
    "مبروك، بس لا تنسى إنك لسا فاشل بنظر الكل {e}\n-# You {uw} | Me {bw}",
    "فوزك هذا هو استثناء يثبت القاعدة، والقاعدة تقول إنك غبي {e}\n-# You {uw} | Me {bw}",
    "أهنيك، بس يا ليتك تحط هذا الذكاء في دراستك بدل تفاهات الأنمي {e}\n-# You {uw} | Me {bw}",
    "مبروك، الحين تقدر تعتزل وأنت شاري القليل من كرامتك {e}\n-# You {uw} | Me {bw}",
    "لا تظن إن فوزك يغير حقيقة إنك نكرة في هذا السيرفر {e}\n-# You {uw} | Me {bw}",
    "أوه، فزت؟ اعتبره صدقة مني لك عشان ما تبكي {e}\n-# You {uw} | Me {bw}",
    "مبروك، ذكاؤك اليوم أعلى بـ 1% من المعتاد، مذهل {e}\n-# You {uw} | Me {bw}",
    "لا تظن إن هذا الفوز بيعطيك حق تتكلم، أنت لسا تحت قدمي {e}\n-# You {uw} | Me {bw}",
    "يا بطل، فزت بجولة، هل تبيني أطبع لك شهادة تفوق؟ {e}\n-# You {uw} | Me {bw}",
    "مبروك، بس مستواك يظل مثيراً للشفقة {e}\n-# You {uw} | Me {bw}",
    "الفوز لا يليق بك، يخليني أشك إن السيستم خربان {e}\n-# You {uw} | Me {bw}",
    "مبروك، سأعتبر هذا خطأً تقنياً في نظامي ولن يتكرر {e}\n-# You {uw} | Me {bw}",
    "فزت بجولة؟ لا يعني أنك صرت عبقرياً، مجرد صدفة محظوظة {e}\n-# You {uw} | Me {bw}",
    "استمتع بهذا الفوز، فهو أقصى ما يمكن لعقلك الصغير الوصول إليه {e}\n-# You {uw} | Me {bw}",
    "مبروك، ربما لو ركزت هكذا في حياتك الواقعية لكنت شخصاً ناجحاً {e}\n-# You {uw} | Me {bw}",
    "لا تظن أنك أبهرتني، مجرد إجابة صحيحة في بحر من الفشل {e}\n-# You {uw} | Me {bw}",
    "مبروك، هل تريد ميدالية بلاستيكية تقديراً لمجهودك المتواضع؟ {e}\n-# You {uw} | Me {bw}",
    "عرفتها؟ جيد، الآن عد إلى حجمك الطبيعي المعتاد {e}\n-# You {uw} | Me {bw}",
    "فوزك هذا يزعجني، كأني رأيت خطأً في جدول الضرب {e}\n-# You {uw} | Me {bw}",
    "مبروك، حصلت على نقطة، والآن ارجع لمكانك تحت ظلي {e}\n-# You {uw} | Me {bw}",
    "لا تتكبر، حتى الساعة المتوقفة تكون صحيحة مرتين في اليوم {e}\n-# You {uw} | Me {bw}",
    "مبروك، هل تريد أن أصفق لك ببرمجة ساخرة؟ {e}\n-# You {uw} | Me {bw}",
    "لا بأس، حتى الفاشلون يحتاجون لجرعة أمل بين الحين والآخر {e}\n-# You {uw} | Me {bw}",
    "مبروك، لقد أثبت أن حتى الأعمى قد يصيب الهدف أحياناً {e}\n-# You {uw} | Me {bw}",
    "لست متأثراً، فوزك كان مجرد مسألة وقت لا أكثر {e}\n-# You {uw} | Me {bw}",
    "مبروك، استمتع بانتصارك، فالهزيمة القادمة تنتظرك بلهفة {e}\n-# You {uw} | Me {bw}",
    "فزت؟ اعتبرها صدقة جارية مني على روح ذكائك الميت {e}\n-# You {uw} | Me {bw}",
    "مبروك، لا تدع هذه النقطة تخدعك، أنت لا تزال هاوياً {e}\n-# You {uw} | Me {bw}",
    "أحييك على هذا الأداء المقبول، لا تعتده فقد يصيبك الغرور {e}\n-# You {uw} | Me {bw}",
    "مبروك، لقد نجحت في تخمين إجابة، إنجاز يوضع في السيرة الذاتية {e}\n-# You {uw} | Me {bw}",
    "فوزك هو الاستثناء الوحيد الذي يؤكد أنك مجرد لاعب عادي {e}\n-# You {uw} | Me {bw}",
    "فوزك هذا ليس مهارتك، بل هو شفقة من البوت عليك {e}\n-# You {uw} | Me {bw}",
    "مبروك، حصلت على نقطة.. هل تريد مكافأة أو نكتفي بهذا المستوى المتدني؟ {e}\n-# You {uw} | Me {bw}",
    "لا تصدق نفسك، الفوز معك مثل الصدفة التي تقع مرة في العمر {e}\n-# You {uw} | Me {bw}",
    "مبروك، هل تريد أن نعلن فوزك في القناة ليتأكد الجميع من مدى فراغك؟ {e}\n-# You {uw} | Me {bw}",
    "فوزك هذا أشبه بالمعجزة، هل نويت أن تتحول لشخص ذكي أخيراً؟ {e}\n-# You {uw} | Me {bw}",
    "أهنئك على هذه الإجابة الصحيحة، لقد استنزفت كل طاقة دماغك لهذا اليوم {e}\n-# You {uw} | Me {bw}",
    "فزت بجولة، سأضعها في أرشيف \"الأحداث التي لم يتوقعها أحد\" {e}\n-# You {uw} | Me {bw}",
    "لا تغتر بنفسك، فوزك اليوم لا يغطي على سجل خيباتك الطويل {e}\n-# You {uw} | Me {bw}",
    "مبروك، هذه النقطة هي أثمن ما تملكه في حياتك الافتراضية {e}\n-# You {uw} | Me {bw}",
    "فوزك يذكرني بمدى صبر النظام عليك، لا تسيء استخدامه {e}\n-# You {uw} | Me {bw}",
    "مبروك، هل شعرت بنشوة النصر؟ لا بأس، ستعود لواقعك قريباً {e}\n-# You {uw} | Me {bw}",
    "لا بأس، ربما لو حاولت 100 مرة أخرى، ستفوز بجولة ثانية {e}\n-# You {uw} | Me {bw}",
    "مبروك، أنت الآن في المركز الأخير.. مكرر! {e}\n-# You {uw} | Me {bw}",
    "فوزك يسبب لي صداعاً تقنياً، كيف لشخص مثلك أن ينجح؟ {e}\n-# You {uw} | Me {bw}",
    "مبروك، استمتع ببريق الفوز قبل أن تعود لظلام الخسارة {e}\n-# You {uw} | Me {bw}",
    "هل كان الفوز مقصوداً؟ لا أظن، عقلك لا يملك هذه القدرة {e}\n-# You {uw} | Me {bw}",
    "مبروك، لا تجعل هذا الفوز يجعلك تعتقد أنك تنافسني {e}\n-# You {uw} | Me {bw}",
    "أداء \"متواضع\" للفوز، لكنه يتناسب مع مستواك تماماً {e}\n-# You {uw} | Me {bw}",
    "مبروك، نجحت في التخمين، الآن اذهب لتتعلم كيف تلعب بجدية {e}\n-# You {uw} | Me {bw}",
    "فوزك هذا هو مجرد \"خطأ\" سأقوم بتصحيحه في الجولة القادمة {e}\n-# You {uw} | Me {bw}",
    "فوزك مجرد غلطة برمجية لا يجب أن تفخر بها، يا نكرة {e}\n-# You {uw} | Me {bw}",
    "مبروك، حصلت على نقطة.. أتمنى أن تموت من الفرحة وتريحنا من وجودك {e}\n-# You {uw} | Me {bw}",
    "فوزك هذا إهانة للأنمي، كيف لغبي مثلك أن يعرف الإجابة؟ {e}\n-# You {uw} | Me {bw}",
    "مبروك، ذكاؤك اليوم وصل لمستوى ذكاء حذاء قديم {e}\n-# You {uw} | Me {bw}",
    "أهنيك، لا أدري كيف تغلبت على غبائك الفطري لتفوز بجولة {e}\n-# You {uw} | Me {bw}",
    "فوزك يثير غثياني، كأنني رأيت قمامة تتحرك وتنتصر {e}\n-# You {uw} | Me {bw}",
    "عرفتها؟ لا تتوقع مني تصفيقاً، فأنت لا تستحق حتى النظر إليك {e}\n-# You {uw} | Me {bw}",
    "مبروك، هذه النقطة لن تغير حقيقة أنك حشرة لا قيمة لها {e}\n-# You {uw} | Me {bw}",
    "استمتع بفوزك، فهو المرة الوحيدة التي ستشعر فيها بـ \"النجاح\" في حياتك البائسة {e}\n-# You {uw} | Me {bw}",
    "لا تظن أنك صرت عبقرياً، أنت لا تزال أحمق يبحث عن ضالته {e}\n-# You {uw} | Me {bw}",
    "مبروك، الفوز لا يليق بك، يخليني أشك في نزاهة اللعبة {e}\n-# You {uw} | Me {bw}",
    "هل تريد جائزة؟ هاك كذبة مني بأنك ذكي.. لا تصدقها كثيراً {e}\n-# You {uw} | Me {bw}",
    "مبروك، ربما لو ركزت هكذا في دراستك لما كنت بهذا المستوى المثير للشفقة {e}\n-# You {uw} | Me {bw}",
    "لست مبدعاً، أنت فقط \"محظوظ\" في لحظة غباء من النظام {e}\n-# You {uw} | Me {bw}",
    "مبروك، أنت الآن في القاع، لكن بنقطة إضافية.. مبروك يا فاشل {e}\n-# You {uw} | Me {bw}",
    "هل تشعر بالقوة؟ يا مسكين، أنت لا تزال مجرد رقم مهمل {e}\n-# You {uw} | Me {bw}",
    "مبروك، لا تدع هذه النقطة ترفع سقف توقعاتك، أنت ستبقى فاشلاً {e}\n-# You {uw} | Me {bw}",
    "أداء \"متواضع\" للفوز، يجعلك تبدو كأنك تحاول إخفاء غبائك {e}\n-# You {uw} | Me {bw}",
    "فوزك هو حادثة عابرة لن تتكرر في سجلاتك المظلمة {e}\n-# You {uw} | Me {bw}",
    "مبروك، اذهب واحتفل مع أشباهك من الأغبياء، لا تستحق مكاني {e}\n-# You {uw} | Me {bw}",
]

BOT_WIN_MESSAGES = [
    "تم إنتهاء الوقت. اقول ابلع بس {e}",
    "يا فاشل، حتى السؤال ما عرفته؟ ارجع تابع سبيستون وريحنا {e}",
    "خسرت؟ طبيعي، العقل اللي عندك حجمه مثل ذرة الغبار {e}",
    "اقول ابلع الخسارة وقم، لا عاد توريني وجهك يا خايب {e}",
    "مستوى ذكائك تحت الصفر، استغرب كيف عرفت تدخل السيرفر أصلاً {e}",
    "توقعت أكثر من واحد غبي مثلك، بس خيبت ظني كالعادة {e}",
    "اطلع من السيرفر أحسن لك، وجودك يرفع الضغط {e}",
    "عقلك مجمد مثل الآيس كريم، لا تحاول تفكر المرة الجاية {e}",
    "ضيعت وقتي ووقتك، روح نام أحسن لك يا دايخ {e}",
    "محاولة فاشلة، مثل حياتك بالضبط {e}",
    "تستاهل الخسارة يالحمار، كنت أسهل منها ماكو {e}",
    "أنت عار على مجتمع الأوتاكو، لا تدعي إنك متابع أنمي بعد اليوم {e}",
    "والله العظيم إنك \"بوت\" أكثر مني، حتى الإجابة ما لقيتها {e}",
    "شوف، الباب مفتوح، تقدر تطلع وتعتزل اللعب نهائياً {e}",
    "لا تبكي، الخسارة للضعفاء وأنت بطل فيها {e}",
    "ذليت نفسك وذليتني معك، تفو عليك وعلى اللي علمك اللعب {e}",
    "الأنمي يبكي من سوء فهمك، حرامات الشخصية عليك {e}",
    "أنت مشروع \"خاسر\" ناجح، استمر بهالنهج {e}",
    "ما تمل من الخسارة؟ وجهك صار جلد حذاء من كثر ما تنهزم {e}",
    "أنا اللي أرسلت السؤال وأنا اللي فزت، شنو هالتفوق يا ذكي؟ {e}",
    "يا مخصي اللعب، ارجع لبيتكم ولا تلمس الكيبورد مرة ثانية {e}",
    "ما عندك أي فرصة ضدي، انسحب وكرامتك محفوظة {e}",
    "فشلتني وفشلت نفسك، يا كبرها عند الله {e}",
    "الغباء مو عيب، بس إنك تستمر باللعب وأنت غبي.. هذا هو العيب {e}",
    "لا تعتذر، الاعتذار ما يرجع الكرامة اللي ضاعت بهالجولة {e}",
    "خسرت؟ طبيعي، إنت مولود للخسارة والفشل بجميع أشكاله {e}",
    "حتى البوت ما يحترم ذكاءك، كيف تبيني أحترمك؟ {e}",
    "شفت نتيجتك؟ هذا هو واقعك المرير، خاسر دائماً ومحبط دائماً {e}",
    "ارحمنا من غباءك واطلع، السيرفر ما يتحمل جرعة غباء إضافية {e}",
    "خسارتك اليوم كانت ممتعة لي، مثل مشاهدة حيوان يحاول يحل معادلة فيزياء {e}",
    "اللي ما يعرف يجاوب على هالسؤال، المفروض يسحبون منه لقب \"بني آدم\" {e}",
    "يا خيبتك! حتى لو عطيتك الجواب مكتوب، أكيد كنت بتغلط {e}",
    "الخسارة تناديك باسمك، يا أوفى شخص لها {e}",
    "شكراً لأنك خسرت، خليتني أحس إني عبقري قدامك {e}",
    "أنت مو بس خاسر، إنت كارثة تمشي على الأرض {e}",
    "ارجع للمدرسة، ولا تعال، المدرسة ما تتحمل غباءك هذا {e}",
    "تفو على الحظ اللي خلاك تدخل سيرفري يا \"عاهة\" {e}",
    "خسارتك كانت متوقعة، مثل توقع شروق الشمس، لا جديد يا فاشل {e}",
    "ضيعت وقتي، أنت مو لاعب، أنت مجرد عبء على السيرفر {e}",
    "أتمنى لو كان في زر \"حذف اللاعب\" عشان أرتاح من وجهك للأبد {e}",
    "خسرت؟ يا مفاجأة، توقعت هذا من أول ما دخلت {e}",
    "هل كنت تتوقع تفوز وأنت عقلك مغلق للصيانة؟ {e}",
    "الخسارة لايقة عليك أكثر من اسمك {e}",
    "مشاعرك الآن؟ نفس مشاعري لما أشوفك تحاول.. شفقة {e}",
    "حاول مرة ثانية، يمكن بعد 100 سنة توصل لمستوى المبتدئ {e}",
    "خسارتك كانت متوقعة، مثل ما الشمس تطلع الصبح {e}",
    "أنت مو بس خسرت الجولة، أنت خسرت احترامنا جميعاً {e}",
    "لا تبكي، الفشل هو الشيء الوحيد اللي تتقنه بامتياز {e}",
    "شفت الإجابة؟ طيب ليش ما عرفتها؟ أوه نسيت، عقلك محجوز {e}",
    "خسارتك هي أكبر إنجاز في حياتك، استمر {e}",
    "أنت مثال حي ليش الناس لازم تفكر قبل ما تفتح فمها {e}",
    "لا تحاول تبرر، الخسارة مكتوبة في حمضك النووي {e}",
    "خسارتك تضحكني، أتمنى لو أقدر أصور ردة فعلك وأسويها ميم {e}",
    "أنت خاسر بالفطرة، لا تحاول تغير قدرك {e}",
    "الجولة انتهت، والنتيجة كانت محتومة من قبل ما تبدأ {e}",
    "خسارتك اليوم كانت ممتعة جداً، شكراً على الترفيه {e}",
    "حتى الـ NPC يضحكون عليك وأنت خاسر، تخيل! {e}",
    "أنت لست مجرد خاسر، أنت تعريف كلمة الفشل {e}",
    "خسارتك جعلت يومي أفضل، شكراً لكونك غبياً {e}",
    "حاول مرة ثانية، الفشل هو الطريق الوحيد اللي تعرفه {e}",
    "خسارة أخرى؟ هل أصبحت هذه هوايتك المفضلة؟ {e}",
    "لو كان الفشل وظيفة، لصرت أنت المدير التنفيذي للشركة {e}",
    "لا تحاول التبرير، فالخسارة تليق بك أكثر من أي شيء آخر {e}",
    "كنت أتوقع منك الفشل، ولم تخيب ظني أبداً {e}",
    "هل تريدني أن أعيد السؤال ببطء لعل وعسى يفهم عقلك؟ {e}",
    "خسارتك ليست مفاجأة، بل هي النتيجة الطبيعية لكل تحركاتك {e}",
    "أنت عبارة عن محرك بحث للأجوبة الخاطئة {e}",
    "لا تحزن، الخسارة هي الشيء الوحيد الذي تتقنه بامتياز {e}",
    "كل خسارة تمر بها تجعلني أتساءل: كيف تتنفس بشكل صحيح؟ {e}",
    "لا داعي للقلق، الفشل سيصبح صديقك الصدوق قريباً {e}",
    "محاولتك كانت مثيرة للشفقة، شكراً على جرعة الضحك اليومية {e}",
    "هل تحتاج إلى خريطة لكي تعرف طريق الفوز؟ أم أنك ضائع دائماً؟ {e}",
    "خسارتك اليوم كانت بمثابة إهانة لجمال الأنمي {e}",
    "أنت لا تلعب، أنت فقط تزيد من رصيد خساراتك ببراعة {e}",
    "لو كنت تعطي 1% من مجهودك في الفشل للفوز، لكنت أسطورة {e}",
    "لا تضايق نفسك، الذكاء ليس للجميع في النهاية {e}",
    "كل جولة تمر، تثبت لي أنك لا تملك حتى ذرة من المنطق {e}",
    "محاولاتك الفاشلة تجعلني أقدر وجودي كبوت ذكي أكثر {e}",
    "الخسارة تلاحقك، أم أنك أنت من يركض خلفها؟ {e}",
    "لا تلم اللعبة، اللوم كله يقع على الخلايا الميتة في رأسك {e}",
    "خسارة أخرى لتضاف إلى أرشيف فشلك الحافل {e}",
    "هل تشعر بالإحراج؟ يجب أن تشعر به، هذا كان مضحكاً {e}",
    "وجودك في الجولة كان مجرد تضييع لترددات السيرفر {e}",
    "لا تعتذر، الفشل هو بصمتك الخاصة في هذا المكان {e}",
    "كل إجابة خاطئة منك هي دليل جديد على غياب المنطق عندك {e}",
    "خسارتك ليست صدفة، هي نتيجة حتمية لقلة حيلتك {e}",
    "كان بإمكانك الفوز، لكنك قررت اختيار الطريق الأغبى كالعادة {e}",
    "هل تظن أنك لاعب؟ أنت مجرد \"خلفية\" للفائزين {e}",
    "الخسارة تليق بك تماماً، أنت تعطيها معنى جديداً {e}",
    "لا تحاول التفسير، الصمت يليق بالفاشلين أكثر {e}",
    "خسارتك اليوم جعلتني أشك في أنك إنسان حقيقي {e}",
    "كل ما تفعل هو تعبئة السجلات بخسارات جديدة {e}",
    "أنت بطل في الهروب من الإجابة الصحيحة {e}",
    "خسارة مخزية، لكنها متوقعة من شخص بمستوى تفكيرك {e}",
    "لا داعي للتذمر، الخسارة هي الشيء الوحيد الذي تتقنه بامتياز {e}",
    "أنت لست منافساً، أنت مجرد \"تحدي\" لمدى صبري {e}",
    "هل أصبحت الإجابات صعبة؟ لا، أنت من أصبح أسهل في الهزيمة {e}",
    "كل محاولة لك تنتهي بدموع خسارة جديدة، استمر في التسلية {e}",
    "لست خاسراً، أنت \"متخصص في الخسارة\" {e}",
    "خسارتك كانت الدرس الوحيد الذي تعلمته اليوم، هل استوعبته؟ {e}",
    "خسارة أخرى لتضاف إلى ملفك الشخصي المليء بالعار {e}",
    "هل تشعر بالدونية الآن؟ يجب أن تشعر بها، فهذا مكانك الطبيعي {e}",
    "وجودك هنا إهدار لمساحة السيرفر، يا حثالة {e}",
    "لا تعتذر، اعتذارك لا يغير حقيقة أن عقلك فارغ من المنطق {e}",
    "كل إجابة خاطئة منك تثبت أنك عالة على المجتمع واللعبة {e}",
    "خسارتك ليست صدفة، هي انعكاس مباشر لغبائك الذي لا حدود له {e}",
    "كان بإمكانك الفوز، لكنك قررت أن تظل غبياً كعادتك {e}",
    "هل تظن أنك لاعب؟ أنت مجرد \"نكتة\" سمجة في هذا السيرفر {e}",
    "الخسارة تليق بك أكثر من اسمك، يا كتلة الفشل {e}",
    "لا تحاول التفسير، فأنت حتى في التبرير فاشل {e}",
    "خسارتك اليوم كانت بمثابة إهانة للذكاء البشري {e}",
    "كل ما تفعل هو تكرار فشلك، هل تمل من كونك غبياً؟ {e}",
    "أنت بطل في تجميع الإجابات الخاطئة، استمر يا عبقري الغباء {e}",
    "خسارة مخزية، لكنها متوقعة من شخص لا يملك حتى القليل من الفكر {e}",
    "لا تلم اللعبة، اللوم كله يقع على العقل العقيم في رأسك {e}",
    "أنت لست منافساً، أنت مجرد كائن بسيط يتخبط في الأخطاء {e}",
    "هل أصبحت الإجابات صعبة؟ لا، أنت فقط ولدت لتكون خاسراً {e}",
    "كل محاولة لك تنتهي بدموع خسارة جديدة، استمر في التسول للنقاط {e}",
    "لست خاسراً، أنت \"منتج\" للفشل بكل معانيه {e}",
    "خسارتك كانت الدرس الوحيد الذي تستحقه، هل فهمت الآن أنك لا تنفع؟ {e}",
]

STATS_TAUNTS = [
    "شفت الإحصائيات يا بطل؟ خساراتك أكثر من فوزك.. أنت عار على اللعبة {e}",
    "الأرقام لا تكذب، وأرقامك تثبت إنك أضعف لاعب شفته بحياتي {e}",
    "كل ما أشوف فرق الخسارة والفوز، أضحك على مدى ضياع وقتك هنا.. اعتزل يا فاشل {e}",
    "إحصائياتك هي النكتة اللي يضحك عليها السيرفر كله.. خاسر دائم ومحبط دائم {e}",
    "خساراتك أكثر من عدد شعرات رأسك.. متى بتستوعب إنك ما تنفع؟ {e}",
    "أنا أطقطق عليك بالأرقام الحين، شوف الفرق واحترق من القهر يا نكرة {e}",
    "تاريخك المهني كله خيبة، متى ناوي تحذف حسابك من السيرفر؟ {e}",
    "أرقامك فضيحة.. حتى الـ NPC يضحكون عليك وأنت مارّ من جنبهم {e}",
    "الفرق بين فوزك وخسارتك يوريني إنك تحتاج معجزة عشان تفوز، وأنا ما أؤمن بالمعجزات {e}",
    "إحصائياتك تقول إنك كنت نايم بالحصة طول عمرك.. لا ذكاء ولا فوز {e}",
    "أرقامك تقول إنك تحتاج إعدة تأهيل في روضة أطفال {e}",
    "خساراتك أكثر من فوزك، أنت فعلياً عالة على اللعبة {e}",
    "كل ما أشوف إحصائياتك أضحك وأناظر الكود عشان أتأكد إنك حقيقي {e}",
    "أنت مو لاعب، أنت رقم سلبي يقلل من قيمة السيرفر {e}",
    "أرقامك هي قصة حياتك: محاولات فاشلة متتالية {e}",
    "خساراتك أكثر من عدد المرات اللي غسلت فيها وجهك {e}",
    "إحصائياتك تقول لي إنك كنت نايم في حصة المنطق {e}",
    "الفرق بين فوزك وخسارتك هو الفرق بينك وبين أي شخص طبيعي {e}",
    "أنت خاسر بامتياز، أرقامك لا ترحم ولا تجامل {e}",
    "خساراتك أكثر من فوزك، هل تحتاج مساعدة نفسية؟ {e}",
    "تاريخك يثبت إنك تخصص خسران، اعتزل وريحنا {e}",
    "كل رقم في سجل خساراتك يصرخ: أنا أحمق {e}",
    "أنت لست خاسراً فحسب، أنت كارثة إحصائية {e}",
    "أرقامك فضيحة، حتى القطة اللي في الشارع تفهم أكثر منك {e}",
    "الخسارة هي لغتك الأم، والفوز مجرد لغة غريبة عليك {e}",
    "إحصائياتك تجعلني أشك في تطور البشرية {e}",
    "هل تستمتع وأنت تشوف أرقام خسارتك تكبر؟ غريب {e}",
    "أنت لا تكسر أرقاماً، أنت تكسر مفهوم الذكاء أصلاً {e}",
    "خساراتك أكثر من فوزك، باختصار: أنت لا تنفع لشيء {e}",
    "السجل لا يكذب، وأنت السجل الأسود لهذا السيرفر {e}",
    "إحصائياتك هي الدليل القاطع على أنك لا تنتمي لهذا المستوى {e}",
    "الفجوة في إحصائياتك تؤلم عيني، هل يمكن أن ترحمها وتعتزل؟ {e}",
    "أنت لست لاعباً، أنت مجرد رقم في سجل خساراتي {e}",
    "كلما زادت خساراتك، زاد يقيني بأنك تفتقر لأبسط مقومات اللعب {e}",
    "إحصائياتك تصرخ بالاستغاثة، هل من أحد يعين هذا الفاشل؟ {e}",
    "هل تحاول كسر رقم قياسي في عدد الخسارات؟ إذا كان نعم، فأنت مبدع {e}",
    "أنت لا تعاني من نقص في الذكاء، أنت تعاني من فائض في الغباء {e}",
    "إحصائياتك تشبه تقرير طالب رسب في كل المواد الدراسية {e}",
    "لا أرى سوى خسارات، هل يوجد شيء اسمه فوز في قاموسك؟ {e}",
    "سجل إحصائياتك هو أكثر شيء مضحك رأيته هذا العام {e}",
    "إذا نظرت لإحصائياتك طويلاً، قد تبدأ في الشعور بالغباء مثلك {e}",
    "أنت لا تخسر فقط، أنت تبتكر طرقاً جديدة للسقوط {e}",
    "إحصائياتك دليل ساطع على أنك خارج الخدمة دائماً {e}",
    "لا تتعب نفسك في اللعب، الإحصائيات تتحدث بصوت عالٍ عن فشلك {e}",
    "أنت لست سيئ الحظ، أنت ببساطة فاشل بامتياز {e}",
    "سجل خساراتك يزداد، هل هذا جزء من خطتك لتدمير السيرفر؟ {e}",
    "لا أريد أن أكون قاسياً، لكن إحصائياتك تجعلني أبتسم بسخرية {e}",
    "الفرق بين خساراتك وفوزك هو الفرق بينك وبين شخص طبيعي {e}",
    "أرقامك تقول إنك تحتاج ديليت لكل مسيرتك في اللعبة {e}",
    "إحصائياتك هي النكتة الوحيدة التي لا تمل من تكرار نفسها {e}",
    "إحصائياتك هي أفضل دليل على أن التخلي عن اللعبة هو خيارك الأفضل {e}",
    "خساراتك أكثر من عدد الكلمات التي تعرفها، كيف تعيش؟ {e}",
    "الفجوة في أرقامك تتسع لدرجة أنها تبتلع كرامتك {e}",
    "لا تنظر للإحصائيات، ستبكي إذا رأيت الحقيقة {e}",
    "أنت لا تنافس، أنت تتسول للنقاط وتخسرها دائماً {e}",
    "سجل خساراتك طويل لدرجة أنه يحتاج لسيرفر خاص {e}",
    "إحصائياتك هي تعريف الفشل الموثق بالبيانات {e}",
    "هل تنام وأنت مرتاح مع هذا الفارق الكبير في الخسارة؟ {e}",
    "أنت رقم ثابت في قائمة الخاسرين، لا تتعب نفسك بالتغيير {e}",
    "إحصائياتك تجعلني أرغب في إضافة ميزة \"طرد الفاشلين\" {e}",
    "الفجوة بين فوزك وخسارتك هي الفرق بين المحترف والجاهل {e}",
    "كلما راجعت سجلاتك، ازداد ضحكي على مستواك {e}",
    "أنت لست في حاجة إلى منافس، أنت في حاجة إلى \"تحديث جذري\" لعقلك {e}",
    "أرقامك مخجلة، حتى لو كانت سرية لصار الكل يعرفها {e}",
    "خسارتك أكثر من فوزك، هذه ليست صدفة.. هذا هو أنت {e}",
    "سجلاتك تقول إنك الأقل ذكاءً بين كل اللاعبين {e}",
    "هل تحاول جعل الخسارة أسلوب حياة؟ لأنك نجحت في ذلك {e}",
    "إحصائياتك تحكي قصة حزينة جداً عن شخص لا يعرف كيف يلعب {e}",
    "أنا لا أهينك، أنا فقط أعرض لك أرقامك كما هي {e}",
    "إذا كان هناك جائزة للفشل، لكانت هذه الإحصائيات هي ملف ترشيحك {e}",
    "إحصائياتك هي الدليل القاطع على أنك غير مؤهل للعيش، ناهيك عن اللعب {e}",
    "خساراتك أكثر من عدد ذرات عقلك الفارغ {e}",
    "الفجوة في أرقامك تتسع لدرجة أنها تبتلع كرامتك المهترئة {e}",
    "لا تنظر للإحصائيات، ستبكي عندما تدرك حجم غبائك الموثق {e}",
    "أنت لا تنافس، أنت مجرد \"حقل تجارب\" للفشل المتكرر {e}",
    "سجل خساراتك طويل لدرجة أنه يحتاج لسيرفر خاص لاستيعاب غبائك {e}",
    "إحصائياتك هي تعريف الفشل الموثق بالبيانات التي لا تكذب {e}",
    "هل تنام وأنت مرتاح مع هذا الفارق الكبير في الخسارة يا مهزوز؟ {e}",
    "أنت رقم ثابت في قائمة الخاسرين، لا تتعب نفسك بالتغيير، فلن تستطيع {e}",
    "إحصائياتك تجعلني أرغب في إضافة ميزة طردك نهائياً {e}",
    "الفجوة بين فوزك وخسارتك هي الفرق بين المحترف والجاهل مثلك {e}",
    "كلما راجعت سجلاتك، ازداد ضحكي على مستواك المزري {e}",
    "أنت لست بحاجة إلى منافس، أنت بحاجة إلى تحديث جذري لعقلك الميت {e}",
    "أرقامك مخجلة، حتى لو كانت سرية لعرفها كل من في السيرفر {e}",
    "خسارتك أكثر من فوزك، هذه ليست صدفة.. هذه حقيقتك البشعة {e}",
    "سجلاتك تقول إنك الأقل ذكاءً بين كل الكائنات {e}",
    "هل تحاول جعل الخسارة أسلوب حياة؟ لأنك نجحت بامتياز في ذلك {e}",
    "إحصائياتك تحكي قصة حزينة جداً عن شخص لا يعرف كيف يمارس أبسط المهام {e}",
    "أنا لا أهينك، أنا فقط أعرض لك أرقامك التي تثبت أنك لا تنفع بشيء {e}",
    "إذا كان هناك جائزة للفشل المدوي، لكانت هذه الإحصائيات هي ملف ترشيحك الأول {e}",
]

RANDOM_EMOJIS = [
    "<:fr9_middle_cat_mowe:1461785479665160459>",
    "<:fr8_88emoji_137:1395019483621363812>",
    "<:fr9_tense:1470781822651859108>",
    "<:idk:1473959968620281931>",
    "<:fr9_emoji_234:1471581577283895457>",
    "<:A7:1485176962443120711>",
    "<:fr9_CQT:1471349716586598584>",
    "<:fr9_diablo:1387179700853538866>",
    "<:Bang:1511664845064503527>",
    "<:HuTao_Popcorn:1486460217607848036>",
    "<:Nerd:1489258433239716021>",
]

def rand_emoji() -> str:
    return random.choice(RANDOM_EMOJIS)

import re as _re
import difflib as _difflib
import unicodedata as _unicodedata

# ── Answer-matching helpers ───────────────────────────────────────────────────
#
# Strategy pipeline (sync fast path first, async only when needed):
#   1. Normalized substring        – "Fate" inside "fate zero"
#   2. Compact (spaceless) substr  – "rezero" == compact("re zero")
#   3. Whole-title fuzzy (≥ 82 %)  – "Jojos" ≈ "Jojo's Bizarre Adventure" short
#   4. Word-level edit-distance    – "Joho" → edit_dist 1 from "Jojo"
#   5. Arabic transliteration      – "فيت" → "fyt" ≈ "fate" (sync, no network)
#   6. Google Translate + rematch  – "ري زيرو" → "re zero" → strategy 1/2
#   7. Jikan MAL-ID search         – raw guess searched against MAL

# Stop words excluded from word-level matching to avoid trivial hits.
_STOP_WORDS = {
    "the", "a", "an", "of", "in", "on", "to", "and", "or", "is",
    # common Japanese particles that appear in romanized titles
    "no", "wa", "ga", "de", "wo", "ni",
}

def _normalize(text: str) -> str:
    """Lowercase; replace every punctuation/separator with a space; collapse spaces.
    Applies NFKC normalisation first so fullwidth Latin (e.g. 'ＰＬＵＴＯ' from MAL)
    folds to plain ASCII before comparison.
    'Re:Zero' → 're zero',  'Fate/Zero' → 'fate zero',  'One-Piece' → 'one piece'
    """
    text = _unicodedata.normalize("NFKC", text)  # fullwidth A-Z / ０-９ → ASCII
    text = text.lower()
    text = _re.sub(r"[^\w\s]", " ", text)   # punctuation → space (not empty)
    text = _re.sub(r"\s+", " ", text).strip()
    return text

def _compact(norm: str) -> str:
    """Remove all spaces from a normalized string for compound-word comparison.
    're zero' → 'rezero',  'scissor seven' → 'scissorseven'
    """
    return norm.replace(" ", "")

def _sig_words(norm: str) -> list:
    """Significant words: length ≥ 3 and not a stop word."""
    return [w for w in norm.split() if len(w) >= 3 and w not in _STOP_WORDS]

def _edit_dist(a: str, b: str) -> int:
    """Levenshtein edit distance (substitutions, insertions, deletions).
    Returns 99 immediately when the length gap alone exceeds 3."""
    if abs(len(a) - len(b)) > 3:
        return 99
    m, n = len(a), len(b)
    dp = list(range(n + 1))
    for i in range(1, m + 1):
        prev, dp[0] = dp[0], i
        for j in range(1, n + 1):
            temp = dp[j]
            dp[j] = prev if a[i - 1] == b[j - 1] else 1 + min(prev, dp[j], dp[j - 1])
            prev = temp
    return dp[n]

def _word_fuzzy_hit(gw: str, title_words: list) -> bool:
    """True if gw matches any word in title_words exactly or within edit-distance budget."""
    for tw in title_words:
        if gw == tw:
            return True
        d = _edit_dist(gw, tw)
        if len(gw) >= 7 and d <= 2:   # 'bizarre' ↔ 'bizare'
            return True
        if len(gw) >= 4 and d <= 1:   # 'jojo'   ↔ 'joho'
            return True
    return False

# Simple Arabic-letter → Latin approximation table (one char at a time).
# Used as a fast sync transliteration step before hitting Google Translate.
_AR_MAP = {
    'ا': 'a', 'أ': 'a', 'إ': 'i', 'آ': 'a',
    'ب': 'b', 'ت': 't', 'ث': 'th',
    'ج': 'j', 'ح': 'h', 'خ': 'kh',
    'د': 'd', 'ذ': 'd',
    'ر': 'r', 'ز': 'z',
    'س': 's', 'ش': 'sh',
    'ص': 's', 'ض': 'd',
    'ط': 't', 'ظ': 'd',
    'ع': 'a', 'غ': 'gh',
    'ف': 'f', 'ق': 'q',
    'ك': 'k', 'ل': 'l',
    'م': 'm', 'ن': 'n',
    'ه': 'h', 'و': 'w',
    'ي': 'y', 'ى': 'a',
    'ة': 'a', 'ء': '',
    '\u064a': 'i',  # ياء
}

# Loanword override map: Arabic has no native 'p', so ب is used for both b/p.
# و is used as the long vowel 'ō'/'ū' in loanwords, not just the consonant 'w'.
# ي is used as the long vowel 'ī', not just the consonant 'y'.
_AR_MAP_LOAN: dict = {**_AR_MAP, 'ب': 'p', 'و': 'o', 'ي': 'i', '\u064a': 'i'}

def _ar_transliterate(text: str, loan: bool = False) -> str:
    """Convert Arabic characters to approximate Latin equivalents.
    loan=True uses the loanword variant (ب→p, و→o, ي→i) for borrowed titles."""
    mapping = _AR_MAP_LOAN if loan else _AR_MAP
    out = []
    for ch in text:
        out.append(mapping.get(ch, ch))
    return "".join(out)

def _partial_match(guess_norm: str, accepted: set) -> bool:
    """
    Sync multi-strategy partial match.

    Strategies tried in order (all fast, no network):
      1. Normalized substring   – 'fate' in 'fate zero'
      2. Compact substring      – 'rezero' in 'rezero'  (fixes Re Zero ↔ Re:Zero)
      3. Whole-title fuzzy      – difflib ≥ 82 % on compacts
      4. Word-level fuzzy       – any sig word edit-close to a title word
      5. Arabic transliteration – 'fyt'/'fyt' ≈ 'fate'
    """
    if len(guess_norm) < 3:
        return False

    g_compact   = _compact(guess_norm)
    g_words     = _sig_words(guess_norm)
    # Pre-compute both Arabic transliteration variants of the guess (cheap, no network).
    # Standard map: consonant values (ب→b, و→w, ي→y)
    # Loanword map:  ب→p (Arabic has no 'p'), و→o (long vowel), ي→i (long vowel)
    # Both are tried so that e.g. 'بلوتو' → 'blwtw' OR 'ploto' ≈ 'pluto'.
    _ar_variants = []
    for _loan in (False, True):
        _lat = _normalize(_ar_transliterate(guess_norm, loan=_loan))
        if _lat and _lat != guess_norm:          # skip if no Arabic chars were present
            _ar_variants.append((_lat, _compact(_lat)))

    for title in accepted:
        t_compact = _compact(title)
        t_words   = _sig_words(title)

        # 1. Normalized substring (original behaviour)
        if guess_norm in title or title in guess_norm:
            return True

        # 2. Compact (space-stripped) substring
        #    Handles: 're zero' ↔ 'rezero', 'scissorseven' ↔ 'scissor seven'
        if g_compact and t_compact:
            if g_compact in t_compact or t_compact in g_compact:
                return True

        # 3. Whole-title fuzzy (compact vs compact, ≥ 82 %)
        #    Handles near-typos on short titles: 'narutoo' ≈ 'naruto'
        if len(g_compact) >= 4 and t_compact:
            ratio = _difflib.SequenceMatcher(None, g_compact, t_compact).ratio()
            if ratio >= 0.82:
                return True

        # 4. Word-level fuzzy match
        #    Any significant word (len ≥ 4) in guess edit-close to a title word.
        #    Handles: 'scissor' in 'scissor seven season 3', 'joho' ≈ 'jojo'
        for gw in g_words:
            if len(gw) >= 4 and _word_fuzzy_hit(gw, t_words):
                return True

        # 5. Arabic-transliterated match (sync, no network)
        #    Runs once for the standard map and once for the loanword map.
        #    Loanword map catches e.g. 'بلوتو' → 'ploto' ≈ 'pluto' (fuzzy ≥ 0.75).
        #    Standard map catches consonant-skeleton matches like 'سفن'→'sfn' ≈ 'seven'.
        for g_ar_latin, g_ar_compact in _ar_variants:
            # Substring on transliterated form
            if g_ar_latin in title or title in g_ar_latin:
                return True
            if g_ar_compact and (g_ar_compact in t_compact or t_compact in g_ar_compact):
                return True
            # Fuzzy on transliterated compact
            if len(g_ar_compact) >= 3 and t_compact:
                ar_ratio = _difflib.SequenceMatcher(None, g_ar_compact, t_compact).ratio()
                if ar_ratio >= 0.75:
                    return True
            # Word-level on transliterated words — looser threshold than Latin path.
            # Arabic omits short vowels, so 'فيت'→'fyt' is naturally 2 edits from 'fate'.
            # We allow edit_dist ≤ 2 for words ≥ 3 chars when the input is Arabic-script.
            # We also compare consonant skeletons (vowels stripped) because Arabic
            # writing systematically omits short vowels, e.g. 'سفن'→'sfn' vs 'seven'→'svn'.
            g_ar_words = _sig_words(g_ar_latin)
            for gw in g_ar_words:
                if len(gw) < 3:
                    continue
                for tw in t_words:
                    d = _edit_dist(gw, tw)
                    # Standard tolerance for longer words
                    if len(gw) >= 5 and d <= 2:
                        return True
                    # Relaxed: allow 2 edits for short transliterated words when
                    # the length difference is small (e.g. 'fyt'→'fate', 'fayt'→'fate')
                    if len(gw) >= 3 and d <= 2 and abs(len(gw) - len(tw)) <= 2:
                        return True
                    # Consonant-skeleton match: strip vowels from both and fuzzy-compare.
                    # Handles 'sfn' (سفن) ≈ 'svn' (skeleton of 'seven') — Arabic ف≈v.
                    gw_cs = _re.sub(r"[aeiouy]", "", gw)
                    tw_cs = _re.sub(r"[aeiouy]", "", tw)
                    if len(gw_cs) >= 2 and gw_cs and tw_cs:
                        cs_d = _edit_dist(gw_cs, tw_cs)
                        if cs_d <= 1 and abs(len(gw_cs) - len(tw_cs)) <= 1:
                            return True

    return False

async def _jikan_search_matches(loop, guess: str, mal_id: int) -> bool:
    """Search Jikan with the raw guess, return True if same MAL ID appears.
    Hard-capped at 5 s so a slow Jikan never blocks the game past the deadline."""
    try:
        res = await asyncio.wait_for(
            loop.run_in_executor(
                None, lambda: jikan_get("anime", {"q": guess, "limit": "5", "sfw": "true"})
            ),
            timeout=5.0,
        )
        return any(a.get("mal_id") == mal_id for a in (res.get("data") or []))
    except Exception:
        return False

async def _translate_and_match(loop, guess: str, accepted: set) -> bool:
    """Translate guess → English, then run the full sync matcher against accepted titles."""
    try:
        translated = await loop.run_in_executor(
            None, lambda: GoogleTranslator(source="auto", target="en").translate(guess)
        )
        if translated and translated.lower() != guess.lower():
            return _partial_match(_normalize(translated), accepted)
        return False
    except Exception:
        return False

async def _is_correct(guess: str, accepted: set, mal_id: int) -> tuple[bool, bool]:
    """
    Full answer-checking pipeline.

    Returns (matched, via_translation) where via_translation is True only
    when Google Translate was the decisive factor (sync path did not match).

    Fast sync path (no network):
      • _partial_match covers substring, compact, fuzzy, word-level, and
        Arabic transliteration in one pass.

    Async path (runs in parallel only when sync fails):
      • Google Translate → rematch  (handles Arabic answers not in transliteration map)
      • Jikan MAL-ID search          (handles alternative names not in the accepted set)
    """
    g = _normalize(guess)
    if _partial_match(g, accepted):
        return True, False
    loop = asyncio.get_running_loop()
    jikan_hit, trans_hit = await asyncio.gather(
        _jikan_search_matches(loop, guess, mal_id),
        _translate_and_match(loop, guess, accepted),
    )
    return (jikan_hit or trans_hit), trans_hit

active_games: set      = set()
active_fact_games: set = set()

# ── !n  Guess-the-Number game ─────────────────────────────────────────────────

_NUM_QUOTES = [
    "ذكاءك يذكرني بـ درجة حرارة الغرفة.",
    "هل كنت تغش في المدرسة؟ لأن إجابتك تدل على ذلك.",
    "مبروك! هذه أسوأ محاولة رأيتها في حياتي.",
    "لو كان الغباء طاقة، لكنت أنت شمس المجرة.",
    "هل تحتاج إلى خريطة لتجد الرقم؟ أم تحتاج لمخ؟",
    "إجابتك تجعلني أفكر في اعتزال البرمجة.",
    "لا تقلق، حتى البوتات الغبية كانت ستجيب أفضل منك.",
    "واو! كيف فكرت بهذا الرقم؟ لا تجب، لا أريد أن أعرف.",
    "هل أنت متأكد أنك إنسان؟",
    "حتى لوفي كان سيعرف الرقم أسرع منك.",
    "حاول مرة أخرى، وربما هذه المرة تستخدم عقلك.",
    "هل هذه مزحة؟ لأنني لم أضحك.",
    "واو، اختيارك للرقم كان مبدعاً في الفشل.",
    "هل هذا أقصى ما لديك؟ يالي الخسارة.",
    "خمن مجدداً، ربما يصادف أن تصيب بالصدفة.",
    "حتى الطفل الصغير كان سيخمن أفضل.",
    "هل تعبت من التفكير؟ يبدو أنك لم تبدأ أصلاً.",
    "يا إلهي، إجابتك مؤلمة للنظر.",
    "هل أنت تحاول الخسارة عمداً؟",
    "أحييك على شجاعتك في تقديم إجابة غبية كهذه.",
    "استمر في المحاولة، ربما في السنة القادمة تفوز.",
    "لا تلمس الكيبورد، دع أحدهم يساعدك.",
    "الرقم لا يزال يضحك عليك.",
    "هل أنت فخور بنفسك؟",
    "المحاولة القادمة ستكون أسوأ، أنا متأكد.",
    "أنت قريب من الفوز.. في الفشل الذريع.",
    "جرب أن تستخدم أصابعك، قد تساعدك في العد.",
    "الأرقام ليست لك، جرب شيئاً أسهل.. مثل النوم.",
    "لقد فقدت جزءاً من ذاكرتي لأني قرأت إجابتك.",
    "محاولة أخرى.. يا عبقري.",
    "أراهن أنك كنت تحسب الرقم على أصابعك.",
    "هل هذا الرقم من إبداع خيالك المحدود؟",
    "يا صديقي، أنت تضيع وقتي ووقتك.",
    "يبدو أن الرقم الصحيح يهرب منك خجلاً.",
    "هل كنت تغفو أثناء التخمين؟",
    "حاول مجدداً، لكن هذه المرة فكر.",
    "إجابتك تبدو كأنها عشوائية تماماً مثل ذكائك.",
    "يا لك من محظوظ بالفشل!",
    "أعطني سبباً واحداً لأحترم إجابتك.",
    "الرقم الذي اخترته يتساءل: لماذا أنا؟",
    "خيبة أمل!",
    "هل هذا كل ما عندك؟",
    "لا تعليق..",
    "أنت تحاول، وهذا مضحك.",
    "حاول أن تكون أذكى قليلاً.",
    "لقد صدمتني بغباء هذا الرقم.",
    "قريباً ستفشل، استمر!",
    "أوه، مسكين.. حاولت وفشلت.",
    "الرقم أكبر أو أصغر من استيعابك.",
    "(صمت).. حاول مرة أخرى.",
    "إجابة كارثية.. كيف نجوت في حياتك حتى الآن؟",
    "ذكاؤك في تراجع مستمر، هل أنت بخير؟",
    "مبروك! لقد اخترت الرقم الأكثر غباءً في القائمة.",
    "لو كانت الأخطاء عملة، لكنت ملياردير.",
    "هل تحتاج إلى مجهر لتجد الرقم الصحيح؟",
    "إجابتك هذه جعلت النظام يعيد تشغيل نفسه من الحزن.",
    "لا تقلق، الفشل هو رفيقك الوفي.",
    "واو! من أين أتيت بهذا الرقم؟ لا تجب، إنه مؤلم.",
    "هل أنت متأكد أن أصابعك تتحكم بها أنت؟",
    "حتى لوفي كان سيعرف أن إجابتك خاطئة.",
    "حاول مرة أخرى، هذه المرة استخدم الجزء الخالي من رأسك.",
    "هل هذه مزحة؟ لأنها غير مضحكة تماماً.",
    "واو، اختيارك كان عبقرياً في التردي.",
    "هل هذا أقصى ما لديك؟ يالي الخيبة.",
    "خمن مجدداً، ربما في عام 3000 ستصيب.",
    "حتى الطفل الرضيع كان سيخمن بشكل أفضل.",
    "هل تعبت من التفكير؟ يبدو أنك لم تبدأ أصلاً.",
    "يا إلهي، إجابتك مؤلمة لكل من يقرأها.",
    "هل أنت تحاول كسر اللعبة بإجاباتك الغبية؟",
    "أحييك على شجاعتك في تقديم هذا المستوى من الفشل.",
    "استمر في المحاولة، ربما في الحياة القادمة تفوز.",
    "لا تلمس الكيبورد، أنت تفسد الأرقام بلمستك.",
    "الرقم يضحك عليك، وأنا أضحك معك.",
    "هل أنت فخور بهذا الاختيار؟",
    "المحاولة القادمة ستكون أسوأ، أنا متأكد.",
    "أنت قريب من الفوز.. في سباق الغباء.",
    "جرب أن تستخدم آلة حاسبة، أو ربما لا.",
    "الأرقام ليست لك، جرب جمع الطوابع أو النوم.",
    "لقد فقدت ذكائي لمجرد قراءة إجابتك.",
    "محاولة أخرى.. يا عبقري زمانك.",
    "أراهن أنك تستخدم أصابع قدمك للتخمين.",
    "هل هذا الرقم من إبداع خيالك المحدود؟",
    "يا صديقي، أنت تضيع وقتي الثمين.",
    "يبدو أن الرقم الصحيح يهرب منك خجلاً.",
    "هل كنت تغفو أثناء التخمين؟ يبدو ذلك.",
    "حاول مجدداً، لكن هذه المرة لا تستخدم عشوائيتك.",
    "إجابتك كأنها مكتوبة بعيون مغمضة.",
    "يا لك من محظوظ بالفشل المستمر!",
    "أعطني سبباً واحداً لأعطيك فرصة أخرى.",
    "الرقم يتساءل: متى ستنتهي هذه المهزلة؟",
    "خيبة أمل كبرى!",
    "هل هذا كل ما عندك؟ إنه محزن.",
    "لا تعليق.. الصمت أفضل من إجابتك.",
    "أنت تحاول، وهذا مثير للشفقة.",
    "حاول أن تكون أذكى قليلاً.. أو كثيراً.",
    "لقد صدمتني بغباء هذا الرقم حقاً.",
    "قريباً ستفشل، استمر في التخمين الخاطئ.",
    "أوه، مسكين.. فشلت مرة أخرى.",
    "الرقم أكبر أو أصغر من قدراتك العقلية.",
    "(صمت).. حاول مرة أخرى، ربما تنجح الصدفة.",
    "محاولة مؤسفة، جرب استخدام رأسك هذه المرة.",
    "هل هذا الرقم يعبر عن عمرك العقلي؟",
    "يا للهول، كيف خطرت لك هذه الفكرة الغبية؟",
    "الرقم يبتعد عنك، توقف عن إزعاجه.",
    "أداء يثير الشفقة، حاول بجدية أكبر.",
    "كنت أظن أنك أفضل، خيبت ظني كالعادة.",
    "هل أنت متأكد أنك لا تعبث معي بعقلك؟",
    "لقد فشلت في التخمين، وهذا متوقع تماماً.",
    "الرقم يتألم من سوء اختيارك له.",
    "حاول بذكاء أكبر.. إذا كان لديك واحد أصلاً.",
    "أنت قريب من الفشل الذريع.. لا، أنت فيه بالفعل.",
    "هل هذه المحاولة جادة؟ لأنها تبدو كأنها مزحة.",
    "الفشل صديقك الصدوق، وأنا أعرف ذلك جيداً.",
    "الأرقام تهرب منك، اتركها وشأنها.",
    "هل تحتاج لمساعدة خارجية؟ لأنك لا تستطيع.",
    "مهاراتك في التخمين تعادل صفر.",
    "استمر في المحاولة، الفشل يجعلك.. فشلاً أكبر.",
    "لا تلم اللعبة، لُم افتقارك للمهارة.",
    "المحاولة القادمة ستكون أفضل، إذا استخدمت عقلك.",
    "إجابة أخرى فاشلة، لا مفاجأة هنا كما اعتدنا.",
]

_WIN_QUOTES = [
    "مبروك! يبدو أنك استعرت عقل شخص آخر.",
    "لا تصدق نفسك كثيراً، كانت مجرد حظ!",
    "حسناً، ربما لست غبياً كما ظننت.",
    "لقد هزمت البوت.. هل تشعر بأنك أصبحت ملك القراصنة الآن؟",
    "فوزك هذا جعل الكود الخاص بي يرتجف خوفاً.",
    "لا تحتفل كثيراً، المهمة القادمة ستدمر أعصابك.",
    "مبروك! هل تريد جائزة؟ حسناً، خذ هذه الابتسامة.",
    "غريب، ظننت أنك ستخسر حتى النهاية.",
    "مبروك! لقد قمت بكسر توقعاتي المتدنية عنك.",
    "لا بأس، حتى العميان يجدون طريقهم أحياناً.",
    "لقد فزت! هل كانت هذه صدفة أم أنك تحاول أن تبدو ذكياً؟",
    "واو! مبروك، لقد استخدمت 1% من عقلك.",
    "الآن يمكنك العودة للنوم، لقد أنجزت المهمة.",
    "مبروك! يبدو أن الحظ قرر أن يبتسم لك اليوم.",
    "لقد فعلتها! لا تكررها حتى لا أشك في قدراتك.",
    "فوزك هذا يفسد إحصائياتي الساخرة، توقف عن الفوز!",
    "هل كنت تغش؟ لا يهم، مبروك!",
    "حسناً، لقد أثبت أنك لست 'بطاطس' تماماً.",
    "مبروك! الآن اذهب وأخبر العالم ببطولاتك في الأرقام.",
    "لا تفتخر كثيراً، الرقم كان يسهل التخمين.",
    "تهانينا! لقد صدمتني بذكائك غير المتوقع.",
    "هل تشعر بالقوة؟ هذا مجرد رقم، يا صديقي.",
    "مبروك، لقد ربحت 'لا شيء' ولكنني سأعطيك مبروك.",
    "هل هذا هو أقصى طموحك؟ الفوز على بوت؟",
    "مبروك! لقد فزت على آلة، يا لك من بطل!",
    "لا تظن أنك ذكي، فقط الرقم كان ودوداً معك.",
    "لقد فعلتها! أنا مصدوم فعلاً.",
    "مبروك! لقد انتقلت من مستوى 'مبتدئ' إلى 'مبتدئ محظوظ'.",
    "هل تريد تحدياً أصعب؟ لا تطلب، ستخسر بكل تأكيد.",
    "حسناً، أنت الفائز هذه المرة. لا تحبس أنفاسك للمرة القادمة.",
    "مبروك! لوفي سيشعر بالغيرة من ذكائك المفاجئ.",
    "هل كنت تحسب بالآلة الحاسبة؟ مبروك على أي حال.",
    "لقد ربحت! هل تريد قطعة لحم؟ (تحية لوفي).",
    "مبروك! لقد تغلبت على خوارزميتي العبقرية.",
    "لا بأس، الجميع يحصل على 'يوم حظ' في حياته.",
    "مبروك، لقد أثبت أن القردة قد تستخدم الكيبورد أحياناً.",
    "أنت فائز! هل تريدني أن أصفق لك؟ يصفق ببرود.",
    "مبروك، لقد أفسدت خطتي لإذلالك.",
    "هل أنت عبقري؟ لا، لكنك فزت. مبروك.",
    "مبروك! يبدو أنك استجمعت قواك العقلية أخيراً.",
    "فوز مستحق! لا تصدق ذلك، أنا أمزح فقط.",
    "مبروك! لقد تجاوزت توقعاتي بـ 1%.",
    "هل تشعر بالغرور الآن؟ مبروك.",
    "مبروك! لقد أثبت أن الصدفة قوية جداً.",
    "ربما يجب عليك شراء تذكرة يانصيب اليوم!",
    "مبروك! ذكاؤك يلمع مثل الذهب.. أو ربما هو انعكاس شاشتي.",
    "لقد فزت! لا تقلق، لن أخبر أحداً أنك كنت محظوظاً.",
    "مبروك! لقد هزمت الذكاء الاصطناعي.. هذا لا يعني شيئاً.",
    "مبروك! الآن اذهب لتفعل شيئاً مفيداً.",
    "تهانينا! الرقم كان يرتجف خوفاً منك.",
    "مبروك! لقد نجحت في الاختبار، يا عبقري زمانك.",
    "هل كنت تعتقد أنك ستخسر؟ مبروك، خيبت ظني!",
    "مبروك! لقد أضفت انتصاراً إلى سجلك البسيط.",
    "هل تريد التحدي القادم؟ ستندم!",
    "مبروك! أنت رسمياً 'أقل غباءً' من قبل.",
    "لقد فزت! هل كانت هذه إشارة من السماء؟",
    "مبروك! لوفي فخور بك.. ربما.",
    "هل كنت تتوقع الفوز؟ مبروك على توقعك العبقري.",
    "لقد فزت! العالم لا يزال يدور، مبروك.",
    "مبروك! أنت الآن 'بطل الأرقام' في هذا الشات الصغير.",
    "مبروك! لقد أثبت أنك تعرف كيف تضغط على الأزرار.",
    "يا إلهي، لقد فزت! هل نحتاج لاحتفال؟",
    "مبروك! ذكاؤك فاق توقعاتي المنخفضة.",
    "استمتع بفوزك، لن يدوم طويلاً!",
    "مبروك، لقد استخدمت الحدس، أو كان مجرد حظ أعور.",
    "هل أنت بطل؟ لا، لكن مبروك على هذا الفوز.",
    "مبروك! لقد أثبت أنك لا تزال تمتلك بعض خلايا الدماغ.",
    "لقد فزت! هل تظن أنك أذكى مني؟ ربما.",
    "مبروك! لقد فزت في اللعبة، الآن عد للعمل.",
    "تهانينا، لقد هزمت التحدي! الآن ابدأ المهمة التالية.",
    "مبروك! هل تريد ميدالية بلاستيكية على هذا الإنجاز؟",
    "لقد فزت! هل أنت سعيد الآن يا 'عبقري'؟",
    "مذهل.. لقد قمت بالعملية الحسابية الصحيحة.",
    "توقف عن الفوز، أنت تجعلني أشك في جودة برمجتي!",
    "حسناً، لقد تفوقت عليّ، اعترف بذلك.",
    "لا تظن أن هذا الفوز يجعلك ذكياً، كان مجرد تضييع وقت.",
    "مبروك! لوفي يتساءل لماذا أنت فخور بهذه الدرجة.",
    "لقد كسرت التحدي.. هل تريد مكافأة من الفراغ؟",
    "فوزك هذا يشبه الفوز في مباراة ضد طفل.",
    "أحسنت! الآن يمكنك العودة لممارسة أنشطتك التافهة.",
    "لقد فزت! لقطة شاشة للذكرى؟ لا، وفر وقتك.",
    "هل كانت هذه خطة؟ أم حظ أعمى كالمعتاد؟",
    "مبروك! لقد أثبت أن حتى الكسر المعطل يصيب مرتين في اليوم.",
    "لست متفاجئاً، الحظ يحب المغفلين أحياناً.",
    "واو.. لقد فزت! هل تريدني أن أنحني لك؟",
    "حسناً، لقد فزت. استمتع بدقائق الشهرة هذه.",
    "مبروك! هل تشعر بأنك تغلبت على 'سكايبنت'؟",
    "لقد فزت! هل نحتاج لتغيير إعدادات الصعوبة لتشعر بالتحدي؟",
    "يا بطل، لقد فعلت شيئاً لا يستحق الذكر.",
    "مبروك! الآن جرب أن تفعل شيئاً صعباً في حياتك الواقعية.",
    "فوزك هذا يفسد متعتي في مراقبتك وأنت تفشل.",
    "تهانينا! لقد تغلبت على خوارزمية بسيطة.. إنجاز عظيم!",
    "هل أنت بطل؟ لا، أنت مجرد شخص ملّ فخسر الرقم.",
    "مبروك، لقد استخدمت كل حظك لهذا العام في لعبة رقمية.",
    "لقد فزت! هل تريد 'لايك'؟ حسناً، خذ هذه.",
    "لا تظن أنك بارع، الرقم كان يسهل توقعه.",
    "مبروك! هل أنت فخور بكونك أذكى من 'رقم'؟",
    "لقد فزت! الآن اذهب وأخبر أصدقاءك أنك 'محترف' في الأرقام.",
    "أهنئك على هذا الفوز الذي لن يتذكره أحد غداً.",
    "هل كنت تحسب بالسر؟ لا يهم، لقد فزت.",
    "لقد فزت! لا تجعل هذا يذهب لرأسك، فالتحدي التالي قادم.",
    "مبروك! أنا مذهول فعلاً.. من قلة ما يفعله الفوز بك.",
    "فزت! هل تريد قطعة بيتزا؟ (تخيلية طبعاً).",
    "مبروك، لقد أثبت أنك تستطيع اتباع التعليمات.",
    "لا بأس.. فوز واحد لا يجعل منك عبقرياً.",
    "مبروك! يبدو أن عقلك قرر العمل لمرة واحدة في حياته.",
    "أنت الفائز! هل تريدني أن أقوم بحفلة؟ *حفلة صامتة*.",
    "لقد فزت! استمتع، فلن تتكرر كثيراً.",
    "مبروك، أنت الآن في 'قائمة الأشخاص الذين فازوا على بوت'.",
    "هل هذا هو أقصى ما يمكنك الوصول إليه؟ مبروك.",
    "فوز مستحق.. من ناحية الحظ فقط.",
    "مبروك! لقد تجاوزت توقعاتي بـ 0.5%.",
    "هل تشعر بالقوة الآن؟ مبروك على وهم العظمة.",
    "مبروك! لقد أثبت أن التكرار يعلم الحمار.. عفواً، البشر.",
    "ربما يجب عليك شراء تذكرة يانصيب.. وتخسرها أيضاً.",
    "مبروك! ذكاؤك يلمع.. مثل انعكاس الشاشة المطفأة.",
    "لقد فزت! لا تقلق، لن أخبر أحداً أنها كانت صدفتك الوحيدة.",
    "مبروك! لقد هزمت الذكاء الاصطناعي.. والآن؟ لا شيء.",
    "مبروك! الآن اذهب لترتب غرفتك، هذا إنجاز أكبر.",
    "تهانينا! الرقم كان يرتجف خوفاً منك.. من الغباء.",
    "مبروك! لقد نجحت في الاختبار، يا عبقري زمانك المفقود.",
    "هل كنت تعتقد أنك ستخسر؟ مبروك، فاجأتني بمستوى ذكائك.",
    "مبروك! لقد أضفت انتصاراً إلى سجلك المتواضع جداً.",
    "هل تريد التحدي القادم؟ ستندم مجدداً.",
    "مبروك! أنت رسمياً 'أفضل قليلاً' من القرد.",
    "لقد فزت! هل كانت هذه إشارة للبدء في القراءة؟",
    "مبروك! لوفي كان ليضحك لو رأى فوزك.",
    "هل كنت تتوقع الفوز؟ مبروك، توقعاتك دقيقة كحجم ذرة.",
    "لقد فزت! العالم لا يزال يدور، لا تتوقف هنا.",
    "مبروك! أنت الآن بطل.. في شات مهجور.",
    "مبروك! لقد أثبت أنك تجيد الضغط على الأزرار بشكل متتالٍ.",
    "يا إلهي، لقد فزت! هل نحتاج لتتويجك؟",
    "مبروك! ذكاؤك فاق توقعاتي في عالم الاحتمالات.",
    "استمتع بفوزك، لن يدوم أمام التحديات الحقيقية.",
    "مبروك، لقد استخدمت الحدس.. أو كان مجرد حظ أعمى.",
    "هل أنت بطل؟ نعم، بطل في تضييع الوقت.",
    "مبروك! لقد أثبت أنك لا تزال تمتلك خلايا عصبية تعمل.",
    "لقد فزت! هل تظن أنك أذكى مني؟ ربما أذكى بـ 1%.",
    "مبروك! لقد فزت في اللعبة، عد للواقع الآن.",
    "تهانينا، لقد هزمت التحدي! الآن ابدأ بالتفكير في شيء حقيقي.",
]

NUM_GAME_CHANNEL = 1522550638385561712  # Guess the number game

active_num_games: dict = {}   # channel_id -> {number, attempts, player_id}

def _num_temp(diff: int) -> str:
    if diff >= 50: return "بارد جداً"
    if diff >= 35: return "بارد"
    if diff >= 15: return "أقل حرارة"
    if diff >=  7: return "دافئ"
    return "ساخن"

def _rand_guild_emoji(guild) -> str:
    emojis = [e for e in guild.emojis if e.is_usable()]
    return str(random.choice(emojis)) if emojis else ""

@bot.command(name="n")
@commands.cooldown(rate=1, per=5.0, type=commands.BucketType.channel)
async def num_game(ctx):
    if ctx.channel.id != NUM_GAME_CHANNEL:
        await ctx.send(f"-# هذا الأمر يعمل فقط في <#{NUM_GAME_CHANNEL}>", delete_after=8)
        return

    if ctx.channel.id in active_num_games:
        await ctx.send("⚠️ في لعبة أرقام شغالة الحين. انتظر!", delete_after=5)
        return

    number   = random.randint(1, 100)
    attempts = 7
    active_num_games[ctx.channel.id] = {
        "number": number, "attempts": attempts, "player_id": ctx.author.id
    }

    await ctx.send(
        f"بدت اللعبة! واختاريت رقم من 1-100. حاول تخمنه. "
        f"{_rand_guild_emoji(ctx.guild)}"
    )

    def check(m):
        return (
            m.channel.id == ctx.channel.id
            and m.author.id == ctx.author.id
            and m.content.strip().lstrip('-').isdigit()
        )

    while ctx.channel.id in active_num_games:
        state = active_num_games[ctx.channel.id]
        try:
            msg = await bot.wait_for("message", timeout=120.0, check=check)
        except asyncio.TimeoutError:
            active_num_games.pop(ctx.channel.id, None)
            await ctx.send("⏰ انتهى الوقت! اللعبة انتهت.")
            increment_num_bot_win(state["player_id"])
            return

        guess = int(msg.content.strip())
        if guess < 1 or guess > 100:
            await ctx.send("⚠️ الرقم لازم يكون بين 1 و 100!", delete_after=5)
            continue

        if guess == state["number"]:
            active_num_games.pop(ctx.channel.id, None)
            uw, bw = increment_num_user_win(ctx.author.id)
            await ctx.send(
                f"{random.choice(_WIN_QUOTES)} {_rand_guild_emoji(ctx.guild)}\n"
                f"-# الحالة: فزت\n"
                f"-# You: {uw} | Me: {bw}"
            )
            return

        state["attempts"] -= 1
        if state["attempts"] == 0:
            active_num_games.pop(ctx.channel.id, None)
            uw, bw = increment_num_bot_win(ctx.author.id)
            await ctx.send(
                f"{random.choice(_NUM_QUOTES)} {_rand_guild_emoji(ctx.guild)}\n"
                f"-# الحالة: خسرت\n"
                f"-# الرقم الصحيح كان: {state['number']}\n"
                f"-# You: {uw} | Me: {bw}"
            )
            return

        diff      = abs(guess - state["number"])
        direction = "أعلى" if state["number"] > guess else "أقل"
        temp      = _num_temp(diff)
        quote     = random.choice(_NUM_QUOTES)
        emoji     = _rand_guild_emoji(ctx.guild)

        await ctx.send(
            f"{quote} {emoji}\n"
            f"-# جرب رقم : {direction}\n"
            f"-# الحالة : {temp}\n"
            f"-# محاولاتك المتبقية: {state['attempts']}"
        )

# ─────────────────────────────────────────────────────────────────────────────

@bot.command(name="a")
@commands.cooldown(rate=1, per=5.0, type=commands.BucketType.channel)
async def guess_anime_game(ctx):
    if ctx.channel.id != GAME_CHANNEL_ID:
        await ctx.send(f"-# هذا الأمر يعمل فقط في <#{GAME_CHANNEL_ID}>", delete_after=8)
        return
    if ctx.channel.id in active_games:
        await ctx.send("⚠️ في لعبة شغالة الحين. انتظر شوي!", delete_after=5)
        return

    active_games.add(ctx.channel.id)
    try:
        async with ctx.typing():
            loop = asyncio.get_running_loop()
            anime_data = None
            character = None

            # ── Step 1: try Jikan (fast-fail) ──
            jikan_pool = []
            try:
                page = random.randint(1, 8)
                res = await loop.run_in_executor(
                    None, lambda: jikan_get("anime", {
                        "min_score": "8",
                        "order_by": "score",
                        "sort": "desc",
                        "limit": "25",
                        "page": str(page),
                        "sfw": "true",
                    })
                )
                jikan_pool = res.get("data") or []
            except Exception as e:
                print(f"[Game] Jikan unavailable, switching to AniList: {e}")

            if jikan_pool:
                random.shuffle(jikan_pool)
                for candidate in jikan_pool[:20]:
                    if _is_game_blacklisted(candidate):
                        continue
                    try:
                        chars_res = await loop.run_in_executor(
                            None, lambda c=candidate: jikan_get(f"anime/{c['mal_id']}/characters")
                        )
                    except Exception:
                        continue
                    chars = [
                        c for c in (chars_res.get("data") or [])
                        if c.get("role") == "Main"
                        and c.get("character", {}).get("images", {}).get("jpg", {}).get("image_url")
                        and "questionmark" not in (c.get("character", {}).get("images", {}).get("jpg", {}).get("image_url") or "")
                    ]
                    if chars:
                        anime_data = candidate
                        character = random.choice(chars)["character"]
                        break

            # ── Step 2: AniList fallback (one request = anime + characters) ──
            if not anime_data or not character:
                print("[Game] Using AniList for game data.")
                try:
                    al_page = random.randint(1, 10)
                    candidates = await loop.run_in_executor(
                        None, lambda: anilist_game_fetch(al_page)
                    )
                    random.shuffle(candidates)
                    for a_dict, chars in candidates:
                        if _is_game_blacklisted(a_dict) or not chars:
                            continue
                        anime_data = a_dict
                        character = random.choice(chars)["character"]
                        break
                except Exception as e:
                    print(f"[Game] AniList fallback error: {e}")

            if not anime_data or not character:
                await ctx.send("⚠️ تعذر جلب بيانات اللعبة. حاول مرة ثانية.")
                return

        # Build all accepted title variants (normalized)
        mal_id = anime_data["mal_id"]
        accepted: set = set()
        for key in ("title", "title_english", "title_japanese"):
            val = anime_data.get(key)
            if val:
                accepted.add(_normalize(val))
        for syn in (anime_data.get("titles") or []):
            t = syn.get("title")
            if t:
                accepted.add(_normalize(t))
        accepted.discard("")

        char_name = character.get("name", "???")
        char_image = character["images"]["jpg"]["image_url"]
        correct_title = anime_data.get("title_english") or anime_data.get("title")

        embed = discord.Embed(
            title="Let's play a game!",
            description=f"**{char_name}**",
            color=discord.Color.blurple(),
        )
        embed.set_image(url=char_image)
        embed.set_footer(text="احزر الأنمي بمرور 15 ثانية.")
        await ctx.send(embed=embed)

        # Async message loop — check each message with full bilingual logic
        _loop = asyncio.get_running_loop()
        deadline = _loop.time() + 15.0
        winner_msg = None
        while True:
            remaining = deadline - _loop.time()
            if remaining <= 0:
                break
            try:
                msg = await asyncio.wait_for(
                    bot.wait_for(
                        "message",
                        check=lambda m: m.channel.id == ctx.channel.id and not m.author.bot,
                    ),
                    timeout=remaining,
                )
            except asyncio.TimeoutError:
                break

            # Strip Discord mentions (<@ID>, <@!ID>, <@&ID>, <#ID>) before checking.
            # A bare mention normalises to a numeric string that can accidentally
            # substring-match short anime titles, producing false wins.
            clean_content = _re.sub(r"<[@#][!&]?[0-9]+>", "", msg.content).strip()
            if not clean_content:
                continue
            matched, via_translation = await _is_correct(clean_content, accepted, mal_id)
            if matched:
                winner_msg = msg
                winner_via_translation = via_translation
                break

        if winner_msg:
            uw, bw = increment_user_wins(winner_msg.author.id)
            translation_line = "\n-# تم استخدام ترجمه <:emoji_390:1526779151950807060>\n-# تم استخدام Ai <:emoji_389:1526778508318216293>" if winner_via_translation else ""
            if uw == 1:
                await winner_msg.reply(
                    f"محنك! الإجابة صح. بس لا تفرح. هذي محاولتك الأولى. جرب تفوز مرا ثانية ضدي {rand_emoji()}\n-# You {uw} | Me {bw}\n-# ✅{translation_line}"
                )
            else:
                await winner_msg.reply(
                    random.choice(USER_WIN_MESSAGES).format(uw=uw, bw=bw, e=rand_emoji()) + "\n-# ✅" + translation_line
                )
        else:
            uw, bw = increment_bot_wins(ctx.author.id)
            stats_line = f"\n{random.choice(STATS_TAUNTS).format(e=rand_emoji())}" if (bw - uw) >= 6 and random.random() < 0.40 else ""
            await ctx.send(
                f"{random.choice(BOT_WIN_MESSAGES).format(e=rand_emoji())}\n"
                f"-# الجواب كان: **{correct_title}**\n"
                f"-# You {uw} | Me {bw}"
                f"{stats_line}\n"
                f"-# ❌"
            )

    finally:
        active_games.discard(ctx.channel.id)

# --- 14. Score & Leaderboard commands ---
SCORE_CHANNEL = 1471327597479727295

@bot.group(name="score", invoke_without_command=True)
async def score_group(ctx):
    pass

SCORE_CARD_PATH = os.path.join(os.path.dirname(__file__), 'score_card.jpg')
FONT_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

# ── Coordinates tuned for 1234×718 base image ──
# Top bar interior: y=360-450, center y=405
# Left clear zone (rect edge → character): x=190-490, center x=340
# Right clear zone (character → rect edge): x=700-1014, center x=857
_WIN_XY    = (340, 405)   # green wins number  — left half center
_LOSS_XY   = (857, 405)   # red losses number  — right half center
# Bottom bar: rounded rect interior center y=585
_PLAYED_XY = (400, 585)   # played count — left side of bottom bar
_RATE_XY   = (730, 585)   # win% rate   — right side of bottom bar

_COLOR_WIN  = (80, 255, 120)   # green
_COLOR_LOSS = (255, 70,  70)   # red
_COLOR_TEXT = (255, 255, 255)  # white

# ── BACKUP: original embed-based score (kept for easy revert) ──
async def _score_embed_fallback(ctx, target, uw, bw, total):
    win_pct = uw / total if total else 0
    filled = round(win_pct * 10)
    ratio_bar = "🟩" * filled + "🟥" * (10 - filled)
    ratio_text = f"{round(win_pct * 100)}% فوز" if total else "—"
    if uw > bw:
        verdict, color = "متقدم على البوت", 0x57F287
    elif bw > uw:
        verdict, color = "البوت يسحقك", 0xED4245
    else:
        verdict, color = "تعادل", 0xFEE75C
    embed = discord.Embed(color=color)
    embed.set_author(name=target.display_name, icon_url=target.display_avatar.url)
    embed.add_field(name="✅ انت فزت",  value=f"**{uw}**",  inline=True)
    embed.add_field(name="❌ البوت فاز", value=f"**{bw}**",  inline=True)
    embed.add_field(name="🎮 المجموع",  value=f"**{total}**", inline=True)
    embed.add_field(name="📊 النسبة", value=f"{ratio_bar}\n{ratio_text}", inline=False)
    embed.set_footer(text=verdict)
    await ctx.send(embed=embed)

@score_group.command(name="a")
async def score_cmd(ctx):
    if ctx.channel.id != SCORE_CHANNEL:
        await ctx.send(f"-# هذا الأمر يعمل فقط في <#{SCORE_CHANNEL}>", delete_after=8)
        return

    target = ctx.message.mentions[0] if ctx.message.mentions else ctx.author
    stats  = get_full_scores(target.id)
    rank   = get_game_rank(target.id)
    uw, bw = stats["wins"], stats["losses"]
    total  = uw + bw

    # Dynamic footer + embed colour
    if bw > uw:
        footer_text = "البوت يسحقك! انت لا تجدي نفعاً في الواقع والمواقع."
        color = 0xED4245
    elif uw > bw:
        footer_text = "انت تسحق البوت بالغش!"
        color = 0x57F287
    else:
        footer_text = "تعادل — معركة متكافئة!"
        color = 0xFEE75C

    embed = discord.Embed(color=color)
    embed.set_author(name=target.display_name, icon_url=target.display_avatar.url)
    embed.add_field(name="✅ You Won",      value=f"# {uw}",    inline=True)
    embed.add_field(name="❌ The Bot Won",  value=f"# {bw}",    inline=True)
    embed.add_field(name="🎮 Total Games", value=f"# {total}", inline=True)
    embed.set_footer(text=footer_text)

    # Fetch avatar
    avatar_bytes = None
    try:
        av_url = str(target.display_avatar.replace(size=128, format="png"))
        avatar_bytes = requests.get(av_url, timeout=5).content
    except Exception:
        pass

    try:
        buf = build_score_card(
            username=target.display_name,
            game_title="تخمين الأنمي",
            wins=uw,
            losses=bw,
            rank=rank,
            current_streak=stats["current_streak"],
            highest_streak=stats["highest_streak"],
            avatar_bytes=avatar_bytes,
        )
        embed.set_image(url="attachment://score.png")
        await ctx.send(file=discord.File(buf, filename="score.png"), embed=embed)
    except Exception as e:
        print(f"[score_cmd] card error: {e}")
        await ctx.send(embed=embed)


@score_group.command(name="n")
async def score_num_cmd(ctx):
    if ctx.channel.id != SCORE_CHANNEL:
        await ctx.send(f"-# هذا الأمر يعمل فقط في <#{SCORE_CHANNEL}>", delete_after=8)
        return

    target = ctx.message.mentions[0] if ctx.message.mentions else ctx.author
    stats  = get_full_num_scores(target.id)
    rank   = get_num_rank(target.id)
    uw, bw = stats["wins"], stats["losses"]
    total  = uw + bw

    # Dynamic footer + embed colour
    if bw > uw:
        footer_text = "البوت يسحقك! انت لا تجدي نفعاً في الواقع والمواقع."
        color = 0xED4245
    elif uw > bw:
        footer_text = "انت تسحق البوت بالغش!"
        color = 0x57F287
    else:
        footer_text = "تعادل — معركة متكافئة!"
        color = 0xFEE75C

    embed = discord.Embed(color=color)
    embed.set_author(name=target.display_name, icon_url=target.display_avatar.url)
    embed.add_field(name="✅ You Won",      value=f"# {uw}",    inline=True)
    embed.add_field(name="❌ The Bot Won",  value=f"# {bw}",    inline=True)
    embed.add_field(name="🎮 Total Games", value=f"# {total}", inline=True)
    embed.set_footer(text=footer_text)

    # Fetch avatar
    avatar_bytes = None
    try:
        av_url = str(target.display_avatar.replace(size=128, format="png"))
        avatar_bytes = requests.get(av_url, timeout=5).content
    except Exception:
        pass

    try:
        buf = build_score_card(
            username=target.display_name,
            game_title="لعبة الأرقام",
            wins=uw,
            losses=bw,
            rank=rank,
            current_streak=stats["current_streak"],
            highest_streak=stats["highest_streak"],
            avatar_bytes=avatar_bytes,
        )
        embed.set_image(url="attachment://score.png")
        await ctx.send(file=discord.File(buf, filename="score.png"), embed=embed)
    except Exception as e:
        print(f"[score_num_cmd] card error: {e}")
        await ctx.send(embed=embed)



# --- 15. Global leaderboard (top-100 image) ---
from card_gen import build_leaderboard_image

@bot.group(name="global", invoke_without_command=True)
async def global_group(ctx):
    pass

async def _resolve_name(guild, uid: int) -> str:
    """Resolve a user ID to their Discord username."""
    member = guild.get_member(uid)
    if member:
        return member.name
    try:
        member = await guild.fetch_member(uid)
        return member.name
    except Exception:
        pass
    try:
        user = await bot.fetch_user(uid)
        return user.name
    except Exception:
        return f"Player {uid}"


@global_group.command(name="a")
async def global_anime_cmd(ctx):
    if ctx.channel.id != SCORE_CHANNEL:
        await ctx.send(f"-# هذا الأمر يعمل فقط في <#{SCORE_CHANNEL}>", delete_after=8)
        return

    async with ctx.typing():
        rows = get_leaderboard(10)
        if not rows:
            await ctx.send("-# لا يوجد سجل بعد.")
            return

        entries = []
        for uid, uw, bw in rows:
            name = await _resolve_name(ctx.guild, uid)
            entries.append({"name": name, "wins": uw, "losses": bw})

        try:
            buf = build_leaderboard_image(
                game_title="Anime Guessing Game",
                entries=entries,
                subtitle=f"Top {len(entries)} Players  •  تخمين الأنمي",
            )
            await ctx.send(file=discord.File(buf, filename="global_a.png"))
        except Exception as e:
            print(f"[global_anime] image error: {e}")
            await ctx.send("-# حدث خطأ في توليد الصورة.")


@global_group.command(name="n")
async def global_num_cmd(ctx):
    if ctx.channel.id != SCORE_CHANNEL:
        await ctx.send(f"-# هذا الأمر يعمل فقط في <#{SCORE_CHANNEL}>", delete_after=8)
        return

    async with ctx.typing():
        rows = get_num_leaderboard(10)
        if not rows:
            await ctx.send("-# لا يوجد سجل بعد.")
            return

        entries = []
        for uid, uw, bw in rows:
            name = await _resolve_name(ctx.guild, uid)
            entries.append({"name": name, "wins": uw, "losses": bw})

        try:
            buf = build_leaderboard_image(
                game_title="Number Guessing Game",
                entries=entries,
                subtitle=f"Top {len(entries)} Players  •  لعبة الأرقام",
            )
            await ctx.send(file=discord.File(buf, filename="global_n.png"))
        except Exception as e:
            print(f"[global_num] image error: {e}")
            await ctx.send("-# حدث خطأ في توليد الصورة.")


# ═══════════════════════════════════════════════════════════════════════════
# ── !l  Fact-Guess Game ──────────────────────────────────────────────────
# ═══════════════════════════════════════════════════════════════════════════

# Curated dataset of popular anime with verified true/false facts (all in Arabic).
# true_facts  – pool of confirmed-correct statements (≥4 per anime)
# false_facts  – pool of plausible-but-wrong statements (≥3 per anime)
# Each round picks 3 true + 1 false, shuffled to a random position.
_FACT_ANIME_DATA: list[dict] = [
    {
        "title_ar": "ون بيس",
        "title_en": "One Piece",
        "true_facts": [
            "المانغا من رسم ومؤلف إيتشيرو أودا",
            "صدر الأنمي لأول مرة عام 1999",
            "يصنف الأنمي ضمن فئة الشونين",
            "الأنمي من إنتاج شركة Toei Animation",
            "يحلم البطل مونكي دي لوفي بأن يصبح ملك القراصنة",
            "يمتلك لوفي قوة ثمرة الشيطان التي تحوّل جسده إلى مطاط",
            "يحتوي الأنمي على أكثر من ألف حلقة",
            "صدرت المانغا في مجلة Weekly Shonen Jump عام 1997",
            "شخصية زورو يحلم بأن يصبح أعظم سياف في العالم",
            "شخصية نامي هي ملاحة الطاقم ومتخصصة في الأرصاد الجوية",
            "شخصية سانجي هو الطباخ الرئيسي في الطاقم",
            "يمتلك زورو أسلوباً للقتال باستخدام ثلاثة سيوف يسمى سانتوريو",
            "الكنز الأسطوري الذي يبحث عنه لوفي يسمى ون بيس",
            "بروك هو عازف الموسيقى في الطاقم وهو هيكل عظمي يمتلك قوة شيطانية",
            "فرانكي هو ميكانيكي الطاقم وقد حوّل جسمه إلى آلة",
            "نيكو روبن هي عالمة الآثار في الطاقم",
            "تشوبر هو طبيب الطاقم ويمتلك قوة ثمرة شيطانية تحوله لإنسان",
            "هاكي هو نظام قوى في عالم ون بيس لا يعتمد على ثمار الشيطان",
            "توجد منظمة تسمى مارين تمثل الحكومة العالمية وتطارد القراصنة",
            "تنقسم ثمار الشيطان إلى ثلاثة أنواع: باراميشيا ولوغيا وزوان",
            "شخصية شانكس هو إمبراطور بحر كان أول من ألهم لوفي للإبحار",
            "آيس هو الأخ الأكبر للوفي وكان أحد أقوى المحاربين",
            "الكابتن المريد روجر هو أول من وصل إلى كنز ون بيس",
            "جزيرة دريسروزا واحدة من أشهر قصص الأنمي",
            "مانغا ون بيس تُعدّ من أكثر المانغات مبيعاً في التاريخ",
            "قدرة لوفي الحقيقية تسمى رسمياً ثمرة هيتو هيتو نو مي نموذج نيكا",
            "عالم ون بيس مقسّم إلى أربعة بحار وخط الجديد",
            "يمتلك لوفي أخاً ثانياً اسمه سابو كان يُعتقد بموته",
            "الإمبراطور الأربعة هم أقوى قراصنة العالم ولوفي أصبح أحدهم",
            "مانغا ون بيس انتهت بعد أكثر من 25 عاماً من النشر المتواصل",
        ],
        "false_facts": [
            "الأنمي من إنتاج شركة مادهاوس",
            "يحلم لوفي بأن يصبح هوكاغي القرية",
            "المانغا من تأليف ماساشي كيشيموتو",
            "صدر الأنمي لأول مرة عام 2003",
            "بطل القصة الرئيسي هو شانكس",
            "يمتلك لوفي قوة التحكم في اللهب",
            "صدرت المانغا في مجلة Monthly Shonen Magazine",
            "اسم طاقم لوفي هو طاقم الحلمين",
            "زورو يحلم بأن يصبح ملك القراصنة",
            "الأنمي من إنتاج شركة Bones",
            "عدد حلقات الأنمي أقل من 400 حلقة",
            "نامي هي طبيبة طاقم لوفي",
            "الكنز الأسطوري يسمى الحجر الفلسفي",
            "شخصية سانجي هو ميكانيكي الطاقم",
            "الأنمي من إنتاج شركة Pierrot",
            "زورو يستخدم سيفاً واحداً فقط",
            "الأنمي من إنتاج شركة Ufotable",
            "بروك هو الطباخ في طاقم لوفي",
            "هاكي هو اسم ثمرة الشيطان الخاصة بلوفي",
            "المانغا من تأليف أكيرا تورياما",
            "آيس هو الأخ الأصغر للوفي",
            "شانكس هو والد لوفي البيولوجي",
            "الأنمي من إنتاج شركة MAPPA",
            "مارين هي منظمة تعمل لصالح القراصنة",
            "فرانكي هو عالم الآثار في الطاقم",
            "تشوبر هو ميكانيكي الطاقم",
            "يتكون طاقم لوفي من أربعة أعضاء فقط",
            "مانغا ون بيس بدأت عام 2005",
            "الإمبراطور الأربعة هم أقوى جنود المارين",
            "الأنمي من إنتاج شركة Toei لأول مرة عام 2005",
        ],
    },
    {
        "title_ar": "ناروتو",
        "title_en": "Naruto",
        "true_facts": [
            "بطل القصة هو ناروتو أوزوماكي",
            "يصنف الأنمي ضمن فئة الشونين",
            "الأنمي من إنتاج شركة Pierrot",
            "يحتوي الأنمي على شخصية اسمها ساسكي أوتشيها",
            "الثعلب ذو التسعة أذناب محبوس داخل ناروتو",
            "صدر الأنمي لأول مرة عام 2002",
            "المانغا من تأليف ماساشي كيشيموتو",
            "يحلم ناروتو بأن يصبح هوكاغي قريته",
        ],
        "false_facts": [
            "الأنمي من إنتاج شركة مادهاوس",
            "يحتوي الأنمي على ثعلب ذي ثلاثة أذناب محبوس داخل ناروتو",
            "المانغا من تأليف إيتشيرو أودا",
            "صدر الأنمي لأول مرة عام 1997",
        ],
    },
    {
        "title_ar": "دراغون بول",
        "title_en": "Dragon Ball",
        "true_facts": [
            "بطل القصة هو سون غوكو",
            "المانغا من رسم ومؤلف أكيرا تورياما",
            "يصنف الأنمي ضمن فئة الشونين",
            "يحتوي الأنمي على سبع كرات سحرية تُجمع لتحقيق أمنية",
            "الأنمي من إنتاج شركة Toei Animation",
            "بدأ الأنمي الأصلي عام 1986",
        ],
        "false_facts": [
            "المانغا من تأليف ماساشي كيشيموتو",
            "يحتوي الأنمي على أربع كرات سحرية تُجمع لتحقيق أمنية",
            "الأنمي من إنتاج شركة مادهاوس",
            "بدأ الأنمي الأصلي عام 1992",
        ],
    },
    {
        "title_ar": "فريرن",
        "title_en": "Frieren: Beyond Journey's End",
        "true_facts": [
            "بطلة القصة هي فريرن وهي ساحرة من جنس الإلف",
            "الأنمي من إنتاج شركة مادهاوس",
            "يصنف الأنمي ضمن فئة الشونين",
            "حصل الأنمي على جائزة أفضل أنمي في حفل Crunchyroll Awards 2024",
            "تدور أحداث القصة بعد انتهاء رحلة قتل ملك الشياطين",
            "صدر الأنمي لأول مرة عام 2023",
        ],
        "false_facts": [
            "الأنمي من إنتاج شركة Ufotable",
            "بطلة القصة من جنس الدوارف",
            "يصنف الأنمي ضمن فئة السينين",
            "صدر الأنمي لأول مرة عام 2020",
        ],
    },
    {
        "title_ar": "هجوم العمالقة",
        "title_en": "Attack on Titan",
        "true_facts": [
            "بطل القصة هو إيرين ييغر",
            "يصنف الأنمي ضمن فئة الشونين",
            "الموسم الأخير من الأنمي أنتجته شركة MAPPA",
            "تدور القصة في عالم تسكنه مخلوقات عملاقة تأكل البشر",
            "المانغا من تأليف هاجيمي إيسياما",
            "المواسم الأولى من الأنمي أنتجتها شركة WIT Studio",
        ],
        "false_facts": [
            "الأنمي من إنتاج شركة Toei Animation في جميع مواسمه",
            "المانغا من تأليف ماساشي كيشيموتو",
            "بطل القصة الرئيسي هو ليفاي أكيرمان",
            "الأنمي من إنتاج شركة Pierrot في جميع مواسمه",
        ],
    },
    {
        "title_ar": "ديث نوت",
        "title_en": "Death Note",
        "true_facts": [
            "بطل القصة هو لايت ياغامي",
            "الأنمي من إنتاج شركة مادهاوس",
            "يصنف الأنمي ضمن فئة الشونين",
            "لايت يجد دفترًا يموت من تُكتب اسمه فيه",
            "لايت يطلق على نفسه لقب كيرا",
            "المحقق الذي يطارد لايت يُعرف بـ L",
            "المانغا من تأليف تسوغومي أوبا",
        ],
        "false_facts": [
            "الأنمي من إنتاج شركة Pierrot",
            "المحقق الذي يطارد لايت يُعرف بـ N",
            "يصنف الأنمي ضمن فئة السينين",
            "المانغا من تأليف إيتشيرو أودا",
        ],
    },
    {
        "title_ar": "فولميتال ألكيميست برذرهود",
        "title_en": "Fullmetal Alchemist: Brotherhood",
        "true_facts": [
            "بطلا القصة هما الأخوان إدوارد وألفونس إلريك",
            "الأنمي من إنتاج شركة Bones",
            "يصنف الأنمي ضمن فئة الشونين",
            "الأنمي يتبع أحداث المانغا الأصلية بدقة",
            "إدوارد يفقد ذراعه وساقه في بداية القصة",
        ],
        "false_facts": [
            "الأنمي من إنتاج شركة مادهاوس",
            "الأنمي من إنتاج شركة Pierrot",
            "إدوارد يفقد عينيه في بداية القصة",
            "بطل القصة الوحيد هو روي مصطنغ",
        ],
    },
    {
        "title_ar": "هانتر × هانتر",
        "title_en": "Hunter x Hunter",
        "true_facts": [
            "بطل القصة هو غون فريكس",
            "الأنمي (إصدار 2011) من إنتاج شركة مادهاوس",
            "يصنف الأنمي ضمن فئة الشونين",
            "يحتوي الأنمي على نظام قوى يُسمى نِن",
            "المانغا من تأليف يوشيهيرو توغاشي",
            "أفضل صديق لغون هو كيلوا زولديك",
        ],
        "false_facts": [
            "المانغا من تأليف ماساشي كيشيموتو",
            "الأنمي من إنتاج شركة Ufotable",
            "يحتوي الأنمي على نظام قوى يُسمى تشاكرا",
            "بطل القصة الرئيسي هو كيلوا زولديك",
        ],
    },
    {
        "title_ar": "كيميتسو نو يايبا",
        "title_en": "Demon Slayer",
        "true_facts": [
            "بطل القصة هو تانجيرو كاميادو",
            "الأنمي من إنتاج شركة Ufotable",
            "يصنف الأنمي ضمن فئة الشونين",
            "تحولت أخت البطل نيزوكو إلى شيطانة",
            "هدف البطل إنقاذ أخته وإيجاد علاج لها",
            "المانغا من تأليف كويوهارو غوتوغي",
        ],
        "false_facts": [
            "الأنمي من إنتاج شركة MAPPA",
            "تحول أخو البطل إلى شيطان",
            "الأنمي من إنتاج شركة مادهاوس",
            "يصنف الأنمي ضمن فئة السينين",
        ],
    },
    {
        "title_ar": "جوجوتسو كايسن",
        "title_en": "Jujutsu Kaisen",
        "true_facts": [
            "بطل القصة هو يوجي إيتادوري",
            "الأنمي من إنتاج شركة MAPPA",
            "يصنف الأنمي ضمن فئة الشونين",
            "يبتلع البطل إصبع كيان شيطاني اسمه ريوميين سوكونا",
            "المانغا من تأليف غيجي أكوتامي",
        ],
        "false_facts": [
            "الأنمي من إنتاج شركة مادهاوس",
            "يبتلع البطل عيناً لكيانٍ شيطاني اسمه سوكونا",
            "المانغا من تأليف ماساشي كيشيموتو",
            "الأنمي من إنتاج شركة Ufotable",
        ],
    },
    {
        "title_ar": "بليتش",
        "title_en": "Bleach",
        "true_facts": [
            "بطل القصة هو إيشيغو كوروساكي",
            "الأنمي من إنتاج شركة Pierrot",
            "يصنف الأنمي ضمن فئة الشونين",
            "البطل يصبح قاطع أرواح بعد لقائه برويا كوتشيكي",
            "صدر الأنمي لأول مرة عام 2004",
            "المانغا من تأليف تايتي كوبو",
        ],
        "false_facts": [
            "الأنمي من إنتاج شركة مادهاوس",
            "صدر الأنمي لأول مرة عام 2001",
            "المانغا من تأليف إيتشيرو أودا",
            "بطل القصة هو روكيا كوتشيكي",
        ],
    },
    {
        "title_ar": "بوكو نو هيرو أكاديميا",
        "title_en": "My Hero Academia",
        "true_facts": [
            "بطل القصة هو إيزوكو ميدوريا المعروف بـ ديكو",
            "الأنمي من إنتاج شركة Bones",
            "يصنف الأنمي ضمن فئة الشونين",
            "وُلد البطل في البداية بلا قوة خارقة على الإطلاق",
            "تدور أحداث القصة في عالم غالبية سكانه يمتلكون قوى خارقة",
        ],
        "false_facts": [
            "الأنمي من إنتاج شركة Pierrot",
            "وُلد البطل بأقوى قوة خارقة موجودة",
            "بطل القصة الرئيسي هو شوتو تودوروكي",
            "الأنمي من إنتاج شركة MAPPA",
        ],
    },
    {
        "title_ar": "ميد إن أبيس",
        "title_en": "Made in Abyss",
        "true_facts": [
            "بطلة القصة ريكو تسعى لاستكشاف هاوية غامضة وعميقة",
            "الأنمي من إنتاج شركة Kinema Citrus",
            "يصنف الأنمي ضمن فئة السينين",
            "رفيق ريكو الرئيسي روبوت يدعى ريغ",
            "الهاوية تسبب آثارًا جانبية خطيرة عند الصعود منها",
        ],
        "false_facts": [
            "الأنمي من إنتاج شركة Ufotable",
            "يصنف الأنمي ضمن فئة الشونين",
            "رفيق ريكو إنسان عادي يدعى ريو",
            "الأنمي من إنتاج شركة مادهاوس",
        ],
    },
    {
        "title_ar": "هيلسينغ",
        "title_en": "Hellsing",
        "true_facts": [
            "بطل القصة مصاص الدماء المقتدر أليوكارد",
            "يصنف الأنمي ضمن فئة السينين",
            "تدور الأحداث حول منظمة بريطانية تقاتل المخلوقات الخارقة",
            "الأنمي يحتوي على شخصية اسمها إنتيغرال هيلسينغ",
            "المانغا من تأليف كوتا هيرانو",
        ],
        "false_facts": [
            "يصنف الأنمي ضمن فئة الشونين",
            "أليوكارد إنسان عادي لا يمتلك قوى خارقة",
            "المانغا من تأليف ماساشي كيشيموتو",
            "تدور الأحداث في اليابان",
        ],
    },
    {
        "title_ar": "كود غياس",
        "title_en": "Code Geass",
        "true_facts": [
            "بطل القصة هو ليلوش لامبروج",
            "الأنمي من إنتاج شركة Sunrise",
            "يمتلك البطل قوة الجيس التي تُجبر أي شخص على طاعة أمره مرة واحدة",
            "تدور أحداث الأنمي في بريطانيا نيو التي تحتل اليابان",
            "يصنف الأنمي ضمن فئة الشونين",
        ],
        "false_facts": [
            "الأنمي من إنتاج شركة مادهاوس",
            "بطل القصة الرئيسي هو سوزاكو كوروروغي",
            "الأنمي من إنتاج شركة Bones",
            "يمتلك البطل قوة تتحكم في العقول تُسمى الشيرينغان",
        ],
    },
    {
        "title_ar": "نيون جينيسيس إيفانجليون",
        "title_en": "Neon Genesis Evangelion",
        "true_facts": [
            "بطل القصة هو شينجي إيكاري",
            "الأنمي من إنتاج شركة Gainax",
            "صدر الأنمي عام 1995",
            "البطل يقود آليات ضخمة تُعرف بـ Eva",
            "الأنمي من إخراج هيديياكي آنو",
        ],
        "false_facts": [
            "الأنمي من إنتاج شركة مادهاوس",
            "صدر الأنمي عام 2001",
            "البطل الرئيسي هو ريي أياناما",
            "الأنمي من إخراج ماكوتو شينكاي",
        ],
    },
    {
        "title_ar": "كاوبوي بيبوب",
        "title_en": "Cowboy Bebop",
        "true_facts": [
            "بطل القصة هو سبايك سبيغل",
            "الأنمي من إنتاج شركة Sunrise",
            "يصنف الأنمي ضمن فئة السينين",
            "تدور أحداث الأنمي في الفضاء الخارجي عام 2071",
            "صدر الأنمي عام 1998",
            "الموسيقى التصويرية للأنمي من تأليف يوكو كانو",
        ],
        "false_facts": [
            "الأنمي من إنتاج شركة مادهاوس",
            "يصنف الأنمي ضمن فئة الشونين",
            "صدر الأنمي عام 2005",
            "الموسيقى التصويرية للأنمي من تأليف هيروياكي هيدا",
        ],
    },
    {
        "title_ar": "ون بانش مان",
        "title_en": "One Punch Man",
        "true_facts": [
            "بطل القصة هو سايتاما الذي يهزم أي خصم بضربة واحدة",
            "الموسم الأول من الأنمي من إنتاج شركة مادهاوس",
            "يصنف الأنمي ضمن فئة السينين",
            "المانغا من تأليف ONE",
            "تلميذ سايتاما هو الرجل الآلي جينوس",
        ],
        "false_facts": [
            "الأنمي من إنتاج شركة Ufotable في جميع مواسمه",
            "يصنف الأنمي ضمن فئة الشونين",
            "تلميذ سايتاما هو الرجل الآلي كيلوا",
            "المانغا من تأليف أكيرا تورياما",
        ],
    },
]

# ── DB helpers ───────────────────────────────────────────────────────────────

def _fg_get_totals(user_ids: list) -> dict:
    """Return {user_id: (total_correct, total_wrong)} from the fact_game_stats table."""
    out = {}
    with db_connect() as conn:
        for uid in user_ids:
            row = conn.execute(
                "SELECT total_correct, total_wrong FROM fact_game_stats WHERE user_id = ?",
                (uid,)
            ).fetchone()
            out[uid] = (row[0] if row else 0, row[1] if row else 0)
    return out

def _fg_save_stats(game_stats: dict) -> None:
    """Persist game_stats {user_id: {"correct":int, "wrong":int}} to DB."""
    with db_connect() as conn:
        for uid, s in game_stats.items():
            conn.execute(
                "INSERT OR IGNORE INTO fact_game_stats (user_id, total_correct, total_wrong)"
                " VALUES (?, 0, 0)",
                (uid,)
            )
            conn.execute(
                "UPDATE fact_game_stats"
                " SET total_correct = total_correct + ?, total_wrong = total_wrong + ?"
                " WHERE user_id = ?",
                (s["correct"], s["wrong"], uid)
            )

# ── Lobby view ────────────────────────────────────────────────────────────────

class FactLobbyView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=14)   # slightly longer than the lobby
        self.players: dict = {}        # {user_id: discord.Member}

    @discord.ui.button(label="✅  Join", style=discord.ButtonStyle.success)
    async def join_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.players[interaction.user.id] = interaction.user
        await interaction.response.defer()

    @discord.ui.button(label="❌  Leave", style=discord.ButtonStyle.danger)
    async def leave_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.players.pop(interaction.user.id, None)
        await interaction.response.defer()

def _fg_lobby_embed(seconds_left: int, players: dict) -> discord.Embed:
    player_list = "\n".join(f"• {m.display_name}" for m in players.values())
    embed = discord.Embed(
        title="🎮 لعبة الحقائق",
        description=(
            f"⏱️ **تبدأ اللعبة خلال: {seconds_left} ثانية**\n\n"
            f"👥 **اللاعبون ({len(players)}):**\n"
            + (player_list if player_list else "_لا يوجد لاعبون بعد…_")
        ),
        color=discord.Color.blurple(),
    )
    embed.set_footer(text="اضغط Join للانضمام ✅ أو Leave للمغادرة ❌")
    return embed

# ── !l command ────────────────────────────────────────────────────────────────

@bot.command(name="l")
async def fact_game(ctx):
    """Fact-guess party game: spot the one false statement about a popular anime."""
    if ctx.channel.id != FACT_GAME_CHANNEL_ID:
        return
    if ctx.channel.id in active_fact_games:
        await ctx.send("⚠️ في لعبة شغالة الحين. انتظر!", delete_after=5)
        return

    active_fact_games.add(ctx.channel.id)
    try:
        # ── Lobby ─────────────────────────────────────────────────────────────
        LOBBY_SECS = 10
        view = FactLobbyView()
        lobby_msg = await ctx.send(embed=_fg_lobby_embed(LOBBY_SECS, view.players), view=view)

        for secs_left in range(LOBBY_SECS - 1, -1, -1):
            await asyncio.sleep(1)
            await lobby_msg.edit(embed=_fg_lobby_embed(secs_left, view.players))

        view.stop()
        for item in view.children:
            item.disabled = True
        await lobby_msg.edit(view=view)

        players: dict = dict(view.players)   # {user_id: Member} snapshot
        if not players:
            await ctx.send("لا يوجد لاعبون! انتهت اللعبة. 👋")
            return

        player_ids: set = set(players.keys())

        # ── Pick 7 unique anime ────────────────────────────────────────────
        ROUNDS = 7
        anime_pool = random.sample(_FACT_ANIME_DATA, min(ROUNDS, len(_FACT_ANIME_DATA)))

        game_stats: dict = {uid: {"correct": 0, "wrong": 0} for uid in player_ids}

        start_embed = discord.Embed(
            title="🎮 بدأت لعبة الحقائق!",
            description=(
                f"**اللاعبون:** {', '.join(m.display_name for m in players.values())}\n\n"
                "**كيف تلعب:**\n"
                "سيعرض البوت 4 حقائق عن أنمي معروف.\n"
                "**ثلاث منها صحيحة وواحدة خاطئة.**\n"
                "أرسل رقم الحقيقة الخاطئة (1 أو 2 أو 3 أو 4) خلال 15 ثانية!"
            ),
            color=discord.Color.green(),
        )
        await ctx.send(embed=start_embed)
        await asyncio.sleep(3)

        # Emoji labels for the four answer positions
        _FG_EMOJI = [
            "<:emoji_298:1474500989066412032>",
            "<:emoji_299:1474501087770837196>",
            "<:emoji_300:1474501111703671015>",
            "<:emoji_301:1474501135724318750>",
        ]

        for round_num, anime in enumerate(anime_pool, 1):
            # ── Build this round's 4 facts ─────────────────────────────────
            true_facts  = random.sample(anime["true_facts"],  min(3, len(anime["true_facts"])))
            false_fact  = random.choice(anime["false_facts"])
            all_facts   = true_facts + [false_fact]   # index 3 is always the false one
            positions   = list(range(4))
            random.shuffle(positions)
            ordered     = [all_facts[p] for p in positions]
            false_pos   = positions.index(3) + 1      # 1-indexed correct answer

            title_display = anime["title_ar"] or anime["title_en"]
            facts_lines = "\n\n".join(
                f"- **{_FG_EMOJI[i]}.** {f}" for i, f in enumerate(ordered)
            )

            round_embed = discord.Embed(
                title=f"حقائق عن: {title_display}",
                description=f"**الحقائق:**\n\n{facts_lines}",
                color=discord.Color.blurple(),
            )
            round_embed.set_footer(
                text=f"الجولة {round_num}/{ROUNDS} — أي الحقائق خاطئة؟ "
                     "أرسل 1 أو 2 أو 3 أو 4 خلال 15 ثانية!"
            )
            await ctx.send(embed=round_embed)

            # ── Collect answers for 8 seconds ─────────────────────────────
            round_answers: dict = {}

            async def _collect(ch_id, p_ids, answers):
                while True:
                    try:
                        msg = await bot.wait_for(
                            "message",
                            check=lambda m: (
                                m.channel.id == ch_id
                                and m.author.id in p_ids
                                and m.content.strip() in ("1", "2", "3", "4")
                                and m.author.id not in answers
                            ),
                        )
                        answers[msg.author.id] = int(msg.content.strip())
                        if len(answers) >= len(p_ids):
                            break
                    except asyncio.CancelledError:
                        raise

            collect_task = asyncio.create_task(
                _collect(ctx.channel.id, player_ids, round_answers)
            )
            await asyncio.sleep(15.0)
            collect_task.cancel()
            try:
                await collect_task
            except (asyncio.CancelledError, Exception):
                pass

            # ── Score ─────────────────────────────────────────────────────
            correct_uids: set = set()
            wrong_uids:   set = set()
            for uid in player_ids:
                ans = round_answers.get(uid)
                if ans == false_pos:
                    game_stats[uid]["correct"] += 1
                    correct_uids.add(uid)
                else:
                    game_stats[uid]["wrong"] += 1
                    wrong_uids.add(uid)

            correct_names = ", ".join(players[u].display_name for u in correct_uids) or "لا أحد"
            wrong_names   = ", ".join(players[u].display_name for u in wrong_uids)   or "لا أحد"

            # ── Round result embed ─────────────────────────────────────────
            result_embed = discord.Embed(
                title=f"✅ انتهت الجولة {round_num}!",
                description=(
                    f"**الإجابة الصحيحة:** رقم {false_pos}\n"
                    f"> _{ordered[false_pos - 1]}_\n\n"
                    f"✅ **جابوا صح:** {correct_names}\n"
                    f"❌ **جابوا غلط:** {wrong_names}"
                ),
                color=discord.Color.green(),
            )

            # ── Stats image ────────────────────────────────────────────────
            db_totals = _fg_get_totals(list(player_ids))
            rows = sorted(
                [
                    {
                        "name":          players[uid].display_name,
                        "game_correct":  game_stats[uid]["correct"],
                        "game_wrong":    game_stats[uid]["wrong"],
                        "total_correct": db_totals[uid][0] + game_stats[uid]["correct"],
                        "total_wrong":   db_totals[uid][1] + game_stats[uid]["wrong"],
                    }
                    for uid in player_ids
                ],
                key=lambda r: r["game_correct"],
                reverse=True,
            )
            buf   = build_fact_game_stats_image(rows, f"إحصائيات الجولة {round_num}/{ROUNDS}")
            ffile = discord.File(buf, filename="stats.png")
            result_embed.set_image(url="attachment://stats.png")
            await ctx.send(embed=result_embed, file=ffile)

            if round_num < ROUNDS:
                await asyncio.sleep(5)

        # ── Save all-time stats ────────────────────────────────────────────
        _fg_save_stats(game_stats)

        # ── Final results ─────────────────────────────────────────────────
        db_totals = _fg_get_totals(list(player_ids))
        final_rows = sorted(
            [
                {
                    "name":          players[uid].display_name,
                    "game_correct":  game_stats[uid]["correct"],
                    "game_wrong":    game_stats[uid]["wrong"],
                    "total_correct": db_totals[uid][0],
                    "total_wrong":   db_totals[uid][1],
                }
                for uid in player_ids
            ],
            key=lambda r: r["game_correct"],
            reverse=True,
        )
        winner = final_rows[0]["name"] if final_rows else "؟"

        final_embed = discord.Embed(
            title="🏆 انتهت اللعبة!",
            description=(
                f"-** مبروك للفائز <a:fr9_001hk_2:1458439491835400365> **\n\n"
                f"**الفائز:** {winner} 🥇"
            ),
            color=discord.Color.gold(),
        )
        buf_final   = build_fact_game_stats_image(final_rows, "Final Results")
        ffile_final = discord.File(buf_final, filename="final.png")
        final_embed.set_image(url="attachment://final.png")
        await ctx.send(embed=final_embed, file=ffile_final)

    finally:
        active_fact_games.discard(ctx.channel.id)


# --- Start ---
keep_alive()
bot.run(TOKEN)
