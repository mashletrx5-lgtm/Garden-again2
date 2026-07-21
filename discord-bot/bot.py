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
fact_game_starters: dict = {}   # channel_id -> starter user_id
fact_game_tasks:    dict = {}   # channel_id -> asyncio.Task (the running game body)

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
            "الكابتن غول دي روجر هو أول من وصل إلى كنز ون بيس",
            "مانغا ون بيس تُعدّ من أكثر المانغات مبيعاً في التاريخ",
            "قدرة لوفي الحقيقية تسمى رسمياً ثمرة هيتو هيتو نو مي نموذج نيكا",
            "عالم ون بيس مقسّم إلى أربعة بحار وخط الجديد",
            "يمتلك لوفي أخاً ثانياً اسمه سابو كان يُعتقد بموته",
            "الإمبراطور الأربعة هم أقوى قراصنة العالم ولوفي أصبح أحدهم",
            "اسم طاقم لوفي الرسمي هو طاقم قبعة القش",
            "أوسباد هو والد لوفي البيولوجي وهو قائد الثوار",
            "يوسوب هو قناص طاقم القبعة القش ويحلم بأن يصبح محارباً شجاعاً",
        ],
        "false_facts": [
            "يحلم لوفي بأن يصبح هوكاغي القرية",
            "المانغا من تأليف ماساشي كيشيموتو",
            "صدر الأنمي لأول مرة عام 2003",
            "بطل القصة الرئيسي هو شانكس",
            "يمتلك لوفي قوة التحكم في اللهب",
            "صدرت المانغا في مجلة Monthly Shonen Magazine",
            "اسم طاقم لوفي هو طاقم الحلمين",
            "زورو يحلم بأن يصبح ملك القراصنة",
            "عدد حلقات الأنمي أقل من 400 حلقة",
            "نامي هي طبيبة طاقم لوفي",
            "الكنز الأسطوري يسمى الحجر الفلسفي",
            "شخصية سانجي هو ميكانيكي الطاقم",
            "زورو يستخدم سيفاً واحداً فقط",
            "بروك هو الطباخ في طاقم لوفي",
            "هاكي هو اسم ثمرة الشيطان الخاصة بلوفي",
            "المانغا من تأليف أكيرا تورياما",
            "آيس هو الأخ الأصغر للوفي",
            "شانكس هو والد لوفي البيولوجي",
            "مارين هي منظمة تعمل لصالح القراصنة",
            "فرانكي هو عالم الآثار في الطاقم",
            "تشوبر هو ميكانيكي الطاقم",
            "يتكون طاقم لوفي من أربعة أعضاء فقط",
            "مانغا ون بيس بدأت عام 2005",
            "الإمبراطور الأربعة هم أقوى جنود المارين",
            "نيكو روبن هي طباخة الطاقم",
            "ثمرة لوفي الشيطانية تحوّله إلى حديد",
            "اسم طاقم لوفي هو طاقم الجمجمة",
            "يوسوب هو الملاح الرسمي للطاقم",
            "أوسباد هو أحد الإمبراطور الأربعة للبحار",
            "الكابتن روجر أول من وصل إلى الكنز هزمه المارين قبل وصوله",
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
            "أستاذ ناروتو الأول هو هاتاكي كاكاشي",
            "القرية التي يعيش فيها ناروتو تسمى قرية أوراق الخشب",
            "الثلاثي الذي يشكله ناروتو يضم أيضاً ساسكي وساكورا",
            "الجزء الثاني من الأنمي يُسمى ناروتو الشيبودن",
            "والد ناروتو هو الهوكاغي الرابع ميناتو ناميكازي",
            "تقنية ناروتو المميزة هي الرازنغان",
            "ناروتو يتعلم بعض تقنياته من جيرايا أحد الثلاثة الأسطوريين",
            "إيتاتشي أوتشيها هو أخ ساسكي الأكبر",
            "شخصية أوروتشيمارو أحد أشرار الأنمي الرئيسيين",
            "مجموعة الأكاتسوكي تسعى لجمع المخلوقات المُذيَّلة",
            "ناروتو يتزوج في النهاية من هيناتا هيوغا",
            "صدرت المانغا في مجلة Weekly Shonen Jump",
            "ناروتو في النهاية يصبح هوكاغي السابع للقرية",
            "كاكاشي يمتلك عين الشيرينغان رغم أنه لا ينتمي لعشيرة أوتشيها",
            "الأنمي الكامل يتجاوز 700 حلقة مع ناروتو الشيبودن",
            "ساسكي هدفه الانتقام من أخيه إيتاتشي في بداية القصة",
            "التشاكرا هو مصدر القوى في عالم ناروتو",
            "روك لي لا يستطيع استخدام التشاكرا لعمل تعاويذ يدوية",
            "شيكامارو ناراهارا معروف بكونه عبقري الاستراتيجية",
            "جيرايا هو أحد الثلاثة الأسطوريين وكاتب روايات شهيرة",
            "المانغا بدأت عام 1999 وانتهت عام 2014",
            "سورا هوراند أو أم ناروتو تسمى كوشينا أوزوماكي",
        ],
        "false_facts": [
            "يحلم ناروتو بأن يصبح ملك القراصنة",
            "المانغا من تأليف إيتشيرو أودا",
            "صدر الأنمي لأول مرة عام 1998",
            "أستاذ ناروتو الأول هو إيروكا وليس كاكاشي",
            "القرية التي يعيش فيها ناروتو تسمى قرية الرمال",
            "الثعلب المحبوس داخل ناروتو لديه سبعة أذناب",
            "الثلاثي الذي يشكله ناروتو يضم ساسكي وهيناتا",
            "الجزء الثاني من الأنمي يُسمى ناروتو البوروتو",
            "والد ناروتو هو الهوكاغي الثالث",
            "تقنية ناروتو المميزة هي القمة الجبلية",
            "ناروتو يتزوج في النهاية من ساكورا",
            "مجموعة الأكاتسوكي تسعى لحماية القرى من المخلوقات",
            "الأنمي يصنف ضمن فئة السينين",
            "ناروتو يصبح هوكاغي الخامس للقرية في النهاية",
            "إيتاتشي أوتشيها هو أخ ساسكي الأصغر",
            "كاكاشي ينتمي لعشيرة أوتشيها ويرث شيرينغانه منها",
            "المانغا بدأت عام 2005",
            "عدد حلقات الأنمي الكامل أقل من 300 حلقة",
            "ساسكي هدفه منذ البداية أن يصبح هوكاغي",
            "مصدر القوى في عالم ناروتو يسمى نِن",
            "روك لي هو من أقوى مستخدمي التعاويذ اليدوية في الأنمي",
            "جيرايا هو والد ناروتو البيولوجي",
            "القرية التي يعيش فيها ناروتو تسمى قرية الضباب",
            "صدرت المانغا في مجلة Monthly Shonen Magazine",
            "أوروتشيمارو هو الهوكاغي السادس في النهاية",
            "ناروتو يتعلم الرازنغان من إيتاتشي",
            "شيكامارو ناراهارا معروف بالقوة الجسدية الهائلة",
            "هيناتا هيوغا تنتمي لعشيرة أوتشيها",
            "المانغا انتهت عام 2020",
            "جيرايا يعيش حتى نهاية القصة ويحضر زفاف ناروتو",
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
            "المانغا صدرت في مجلة Weekly Shonen Jump عام 1984",
            "غوكو ينتمي لجنس المحاربين الفضائيين السايان",
            "الشكل المتطور الأشهر لغوكو يسمى سوبر سايان",
            "خصم غوكو اللدود في بداية دراغون بول Z هو فيغيتا",
            "فيغيتا هو أمير جنس السايان",
            "الشرير الأشهر في دراغون بول Z هو فريزا",
            "غوكو يتزوج من تشيتشي",
            "ابن غوكو يسمى غوهان وهو نصف سايان",
            "كريلن هو أفضل صديق بشري لغوكو",
            "مسلسل دراغون بول الأصلي مستوحى من قصة رحلة إلى الغرب",
            "غوكو في بداية القصة يمتلك ذيل قرد",
            "يمكن لغوكو وفيغيتا الاندماج معاً ليصبحا غوغيتا أو فيجيتو",
            "سيل هو أحد الأشرار الرئيسيين الذي خُلق من خلايا عدة مقاتلين",
            "بو الشرير كيان سحري أُطلق من صندوق بعد آلاف السنين",
            "بولما هي صديقة غوكو الأولى وعالمة اخترعت الرادار الكروي",
            "المسلسل يحتوي على عدة إصدارات منها Z وGT وSuper",
            "توفي مؤلف المانغا أكيرا تورياما عام 2024",
            "دراغون بول GT ليست مقتبسة من مانغا",
            "غوهان ابن غوكو لديه ابنة اسمها بان",
            "يمتلك غوكو تقنية نقل الكون الفوري",
            "بيكولو في البداية كان عدواً لغوكو ثم أصبح حليفه",
            "شخصية تيانشينهان كانت في البداية خصماً لغوكو",
            "غوهان في قصة خلية يصل لمرحلة سوبر سايان 2",
            "دراغون بول سوبر يُعدّ الاستمرار الرسمي بعد نهاية Z",
        ],
        "false_facts": [
            "المانغا من تأليف ماساشي كيشيموتو",
            "يحتوي الأنمي على أربع كرات سحرية تُجمع لتحقيق أمنية",
            "بدأ الأنمي الأصلي عام 1992",
            "غوكو ينتمي لجنس الإلف وليس السايان",
            "الشكل المتطور الأشهر لغوكو يسمى سوبر ناروتو",
            "فيغيتا هو ابن غوكو",
            "غوكو يتزوج من بولما",
            "فريزا هو بطل القصة الرئيسي",
            "المانغا صدرت في مجلة Monthly Shonen Magazine",
            "فيغيتا ملك جنس السايان وليس أميرهم",
            "كريلن هو أفضل صديق سايان لغوكو",
            "دراغون بول GT مقتبسة من مانغا أصلية كاملة",
            "أكيرا تورياما ما زال حياً حتى اليوم",
            "مسلسل دراغون بول لا علاقة له بأي أساطير صينية",
            "غوكو وُلد بدون ذيل على الإطلاق",
            "غوهان لديه ابن اسمه غوكو جونيور",
            "غوكو لا يستطيع الاندماج مع أي شخصية أخرى",
            "بيكولو كان حليف غوكو منذ أول ظهوره في الأنمي",
            "سيل خُلق من خلايا إنسان واحد فقط",
            "بو الشرير كيان يأتي من الفضاء الخارجي",
            "شخصية تيانشينهان كانت حليفة لغوكو منذ البداية",
            "المانغا صدرت عام 1999",
            "بدأ الأنمي الأصلي عام 1980",
            "دراغون بول سوبر يُعدّ الاستمرار الرسمي لـ Dragon Ball GT",
            "بولما هي أخت غوكو",
            "الشكل الأشهر لغوكو يسمى سوبر سايان 5",
            "يمتلك غوكو سيفاً سحرياً كسلاحه الرئيسي",
            "يصنف الأنمي ضمن فئة السينين",
            "غوهان يصل لمرحلة سوبر سايان 3 في قصة خلية",
            "بو الشرير أُطلق من قفص حديدي تحت الأرض",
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
            "رفيقة فريرن الرئيسية في رحلتها هي فيرن",
            "فريرن تبدو صغيرة السن بالرغم من عمرها الحقيقي الطويل جداً",
            "الأنمي يتناول موضوع الفقد والذاكرة بعمق",
            "قائد المجموعة الأصلية هيميل توفي بعد انتهاء الرحلة",
            "المانغا صدرت في مجلة Weekly Shonen Sunday",
            "شخصية شتارك هو مقاتل ينضم لمجموعة فريرن",
            "هدف فريرن هو الوصول إلى عالم الأرواح لمقابلة هيميل",
            "فريرن تجمع التعاويذ السحرية بشغف كهواية شخصية",
            "فيرن كانت يتيمة قبل أن تصبح تلميذة فريرن",
            "المجموعة الأصلية تتكون من فريرن وهيميل وهاير وإيزن",
            "الأنمي يستكشف مفهوم الوقت من منظور مخلوق طويل العمر",
            "المانغا فازت بجائزة Manga Taisho عام 2021",
            "فريرن تمتلك قوة سحرية هائلة رغم مظهرها الهادئ البسيط",
            "الأنمي مكوّن من 28 حلقة في موسمه الأول",
            "هاير هو الراهب القديم في مجموعة هيميل الأصلية",
            "فريرن تستغرق وقتاً طويلاً جداً لإتقان بعض التعاويذ البسيطة",
            "الأنمي حقق تقييمات مرتفعة جداً على موقع MyAnimeList",
            "قصة فريرن تبدأ بعد عشر سنوات من انتهاء الرحلة الأولى",
            "المانغا من تأليف يامادا تسوبساشيو ورسم آبي تسوكاسا",
            "فريرن تعيش لآلاف السنوات بينما البشر من حولها يموتون",
            "إيزن هو المعالج في مجموعة هيميل الأصلية",
            "الأنمي يبث على قناة Nippon TV اليابانية",
            "فيرن تتعلم السحر بسرعة لافتة وتتفوق على كثير من السحرة",
            "الأنمي مقتبس من مانغا بدأت عام 2020",
        ],
        "false_facts": [
            "بطلة القصة من جنس الدوارف",
            "يصنف الأنمي ضمن فئة السينين",
            "صدر الأنمي لأول مرة عام 2020",
            "رفيقة فريرن الرئيسية اسمها هيميل",
            "المانغا من تأليف ماساشي كيشيموتو",
            "فريرن تفهم المشاعر الإنسانية بشكل فطري ممتاز منذ البداية",
            "القصة تبدأ لحظة مقتل ملك الشياطين على يد فريرن وحدها",
            "هيميل ما زال حياً في أحداث الأنمي الرئيسية",
            "المانغا صدرت في مجلة Weekly Shonen Jump",
            "شخصية شتارك هي ساحرة في مجموعة فريرن",
            "فريرن تبدو كبيرة في السن بسبب طول عمرها",
            "هدف فريرن هو الوصول إلى قمة جبل مقدس",
            "فريرن تتعلم السحر بسرعة استثنائية وتتقنه في أيام",
            "المانغا فازت بجائزة Manga Taisho عام 2015",
            "المجموعة الأصلية تتكون من فريرن وستة أشخاص آخرين",
            "فريرن تجمع الأسلحة القديمة كهواية",
            "فيرن كانت تعيش مع عائلة كبيرة قبل أن تلتقي فريرن",
            "الأنمي حصل على جائزة Crunchyroll عام 2022",
            "الأنمي مكوّن من 50 حلقة في موسمه الأول",
            "قصة فريرن تبدأ في لحظة انطلاق رحلة قتل ملك الشياطين",
            "الأنمي لم يحصل على أي جوائز مهمة",
            "هاير هو المقاتل الذي ينضم لفريرن في رحلتها الجديدة",
            "الأنمي مقتبس من مانغا بدأت عام 2015",
            "فريرن تعيش حياة مستقرة في مدينة كبيرة بدون ترحال",
            "الأنمي يتناول قصة حب رومانسية بين فريرن وهيميل",
            "صدر الأنمي لأول مرة عام 2022",
            "إيزن هو المقاتل في مجموعة هيميل الأصلية",
            "فريرن بطيئة في تعلم السحر لأنها لا تحاول بجدية",
            "المانغا من رسم يامادا تسوبساشيو نفسه بدون رسام آخر",
            "فيرن التقت بفريرن عندما كانت طفلة صغيرة في مدينة كبيرة",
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
            "إيرين ييغر يمتلك قوة تحوّله إلى عملاق",
            "أصدقاء إيرين المقربان هما ميكاسا وأرمين",
            "قائد فيلق الاستطلاع الشهير هو ليفاي أكيرمان",
            "الأسوار الثلاثة تُسمى ماريا وروز وسينا",
            "المانغا انتهت عام 2021 بعد أكثر من 34 مجلداً",
            "العالم الخارجي موجود ويمتلك حضارة متطورة تُسمى مارلي",
            "إيرين يتحوّل لاحقاً إلى أحد أشرار القصة الرئيسيين",
            "ريينر براون هو عملاق المدرع",
            "إيرين يمتلك في النهاية قوة ثلاثة عمالقة مختلفة",
            "صدر الأنمي لأول مرة عام 2013",
            "المانغا صدرت في مجلة Bessatsu Shonen Magazine",
            "شخصية هيستوريا ريس تصبح الملكة الشرعية للأسوار",
            "قوة العمالقة تنتقل عبر الأكل",
            "الأنمي الكامل يحتوي على أربعة مواسم",
            "ميكاسا أكيرمان من نسل آسيوي نادر داخل عالم الأسوار",
            "يكشف الأنمي لاحقاً أن العمالقة هم بشر تحوّلوا قسراً",
            "ليفاي يُعدّ أقوى جندي في تاريخ البشرية داخل الأسوار",
            "أرمين أرليرت يصبح عملاق كولوسال في مرحلة متقدمة من القصة",
            "الأنمي يتناول موضوعات سياسية وأخلاقية معقدة",
            "جهاز المناورة ثلاثي الأبعاد هو الأداة الرئيسية لقتال العمالقة",
            "عملاق المرأة الضخمة هو آني ليونهارت",
            "الجدار كولوسال يظهر في بداية الأنمي ويغيّر أحداث القصة",
            "بيرتولت هاوفر هو عملاق كولوسال في بداية الأنمي",
            "حلقة الأنمي الأولى تُعدّ من أقوى حلقات الأنمي تأثيراً على المشاهدين",
        ],
        "false_facts": [
            "المانغا من تأليف ماساشي كيشيموتو",
            "بطل القصة الرئيسي هو ليفاي أكيرمان",
            "إيرين ييغر يمتلك قوة تحوله إلى حيوان",
            "أصدقاء إيرين المقربان هما جان وكوني",
            "الأسوار الثلاثة تُسمى ألفا وبيتا وغاما",
            "المانغا انتهت عام 2018",
            "إيرين يظل بطلاً نبيلاً حتى نهاية القصة بلا تحوّل",
            "ريينر براون هو عملاق الكولوسال",
            "قوة العمالقة تنتقل عبر اللمس",
            "صدر الأنمي لأول مرة عام 2010",
            "المانغا صدرت في مجلة Weekly Shonen Jump",
            "الأنمي يتكون من موسمين فقط",
            "ليفاي من نسل آسيوي نادر داخل الأسوار",
            "ميكاسا تنتمي لعائلة نبيلة داخل الأسوار",
            "العمالقة مخلوقات خرافية لا علاقة لها بالبشر",
            "المانغا تتكون من 20 مجلداً فقط",
            "أرمين يصبح عملاق المدرع في وقت لاحق",
            "عملاق المرأة الضخمة هو هيستوريا ريس",
            "الأنمي لم يتناول أي موضوعات سياسية أو أخلاقية",
            "إيرين يمتلك قوة عملاق واحد فقط طوال الأحداث",
            "المانغا صدرت عام 2005",
            "الموسم الأخير أنتجته شركة WIT Studio",
            "ليفاي يُعدّ جندياً عادياً لا يتميز عن غيره",
            "الأسوار مبنية لحماية العمالقة من البشر خارجها",
            "بيرتولت هاوفر هو عملاق المدرع في البداية",
            "الجدار كولوسال يظهر في نهاية الأنمي وليس البداية",
            "جهاز المناورة يعمل بالكهرباء وليس بالغاز",
            "العالم الخارجي مجرد خرافة لا وجود له في حقيقة الأنمي",
            "هيستوريا ريس تصبح قائدة فيلق الاستطلاع وليس ملكة",
            "الأنمي الكامل يحتوي على ستة مواسم",
        ],
    },
    {
        "title_ar": "ديث نوت",
        "title_en": "Death Note",
        "true_facts": [
            "بطل القصة هو لايت ياغامي",
            "الأنمي من إنتاج شركة مادهاوس",
            "يصنف الأنمي ضمن فئة الشونين",
            "لايت يجد دفتراً يموت من تُكتب اسمه فيه",
            "لايت يطلق على نفسه لقب كيرا",
            "المحقق الذي يطارد لايت يُعرف بـ L",
            "المانغا من تأليف تسوغومي أوبا",
            "مالك الدفتر الأصلي هو شينيغامي اسمه ريوك",
            "ريوك يحب التفاح بشكل مبالغ فيه",
            "لايت طالب عبقري ويُعدّ من أذكى طلاب اليابان",
            "الدفتر يحتوي على قواعد تحدد كيفية استخدامه بدقة",
            "شخصية ميسا أمانه هي محبة لايت وتمتلك هي الأخرى دفتراً",
            "L يؤمن بأن لايت هو كيرا لكن لا يستطيع إثبات ذلك",
            "المانغا رسمها تاكيشي أوباتا",
            "الأنمي مكوّن من 37 حلقة",
            "بعد وفاة L يأتي محققان آخران هما Near وMello",
            "النهاية تنتهي بمقتل لايت ياغامي",
            "صدر الأنمي لأول مرة عام 2006",
            "المانغا صدرت في مجلة Weekly Shonen Jump",
            "يمكن للمستخدم التحكم في طريقة وفاة الضحية ضمن قواعد الدفتر",
            "الشينيغامي يحصلون على سنوات عمر الضحايا بعد موتهم",
            "لايت يعمل بشكل مزدوج مع فريق التحقيق لإيهامهم ببراءته",
            "L يعيش حياة سرية تامة ويخفي هويته الحقيقية عن الجميع",
            "المانغا تكوّنت من 12 مجلداً",
            "لايت يتلاعب بميسا لأغراضه الخاصة بلا مشاعر حقيقية",
            "شخصية ريم هي شينيغامي تنقل دفترها لميسا",
            "المحقق L يأكل الحلويات بكميات مبالغ فيها في كل مشهد",
            "يمكن لمستخدم الدفتر رؤية عمر الشخص فوق رأسه بعد لمس الدفتر",
            "لايت يُخطط لبناء عالم خالٍ من المجرمين يحكمه كإله",
            "المانغا صدرت بين عامي 2003 و2006",
        ],
        "false_facts": [
            "المحقق الذي يطارد لايت يُعرف بـ N",
            "يصنف الأنمي ضمن فئة السينين",
            "المانغا من تأليف إيتشيرو أودا",
            "الدفتر يُحيي من تُكتب اسمه فيه",
            "لايت يطلق على نفسه لقب الإله المعتم",
            "مالك الدفتر الأصلي شينيغامي اسمه ريم وليس ريوك",
            "ريوك يحب الشاي بشكل مبالغ وليس التفاح",
            "لايت طالب عادي ضعيف أكاديمياً",
            "الدفتر ليس له قواعد محددة ويُستخدم بحرية تامة",
            "L يعمل وحده بدون أي فريق مساعد على الإطلاق",
            "ميسا أمانه لا تمتلك دفتراً خاصاً بها",
            "L يؤمن ببراءة لايت التامة طوال أحداث القصة",
            "المانغا رسمها ماساشي كيشيموتو",
            "الأنمي مكوّن من 50 حلقة",
            "لايت ياغامي ينجو ويختفي في نهاية القصة",
            "صدر الأنمي لأول مرة عام 2003",
            "المانغا صدرت في مجلة Monthly Shonen Magazine",
            "المستخدم لا يستطيع التحكم في طريقة وفاة الضحية بأي شكل",
            "Near وMello يأتيان للتحقيق قبل ظهور L في القصة",
            "المانغا تكوّنت من 20 مجلداً",
            "L يكشف هويته الحقيقية لمجموعة التحقيق منذ البداية",
            "الشينيغامي يفقدون سنوات من عمرهم عند كتابة أي اسم",
            "لايت يُخبر والده بسره كيرا منذ اللحظة الأولى",
            "ريوك يسعى لمساعدة لايت ويُشجعه على استخدام الدفتر",
            "ريم تعطي دفترها للمحقق L مباشرة",
            "المحقق L يأكل الأطعمة المالحة الحارة بشكل مبالغ",
            "بعد وفاة L لا يأتي أي محقق آخر لإكمال القضية",
            "مستخدم الدفتر يرى عمر الشخص قبل لمس الدفتر مباشرة",
            "لايت يُخطط لبناء عالم تحكمه الشرطة العالمية",
            "المانغا صدرت بين عامي 2008 و2012",
        ],
    },
    {
        "title_ar": "فولميتال ألكيميست برذرهود",
        "title_en": "Fullmetal Alchemist: Brotherhood",
        "true_facts": [
            "بطلا القصة هما الأخوان إدوارد وألفونس إلريك",
            "الأنمي من إنتاج شركة Bones",
            "يصنف الأنمي ضمن فئة الشونين",
            "الأنمي يتبع أحداث المانغا الأصلية بدقة أكبر من الإصدار الأول",
            "إدوارد يفقد ذراعه اليسرى وساقه اليمنى في بداية القصة",
            "ألفونس يفقد جسده كاملاً وتُقيَّد روحه بدرع فولاذي",
            "الأخوان يحاولان استعادة أجسادهما باستخدام الخيمياء",
            "المانغا من تأليف هيروموي أراكاوا",
            "الشرير الرئيسي يُدعى أبو الإنسانية أو الأب",
            "الهومونكولاي هم مخلوقات صنعية تمثل الخطايا السبع الكبرى",
            "روي مصطنغ هو ضابط طموح يسعى لقيادة البلاد",
            "مبدأ الخيمياء الأساسي هو قانون التبادل المتكافئ",
            "الخيمياء محظورة على تحضير الإنسان في هذا العالم",
            "الحجر الفلسفي هو مفتاح تجاوز قيود الخيمياء",
            "وينري روكبل هي صديقة الطفولة لإدوارد وتصنع له أطرافه الاصطناعية",
            "صدر الأنمي لأول مرة عام 2009",
            "المانغا صدرت في مجلة Monthly Shonen Gangan",
            "الأنمي يُعدّ من أفضل أنميات كل العصور وفق تقييمات كثيرة",
            "شخصية إيزابيلا آرمسترونغ معروف بحجمه الضخم وشاربه المميز",
            "لاست ووردز آف هيوز أو هيوز المسؤول العسكري يُقتل مبكراً في القصة",
            "عاصمة الدولة تسمى سنترال سيتي",
            "الكيميائيون العسكريون يحملون لقب ذا الصاعقة وذا اللهب وغيرها",
            "الأنمي الأول عام 2003 يختلف عن برذرهود في أحداثه بشكل كبير",
            "ألفونس يبحث طوال القصة عن طريقة لاستعادة جسده الإنساني",
            "الأخوان يكتشفان أن الحكومة تخفي أسراراً مظلمة خلف الخيمياء",
            "ليئون آيزنبرغ أو شخصية برايد هي هومونكولاس تتخفى كطفل",
            "أبو الإنسانية خلق الهومونكولاي ليجسّدوا الخطايا التي تخلّص منها",
            "القصة تدور في عالم بديل مستوحى من أوروبا أوائل القرن العشرين",
            "إدوارد يرفض استخدام الحجر الفلسفي لأنه مصنوع من أرواح بشرية",
            "نهاية الأنمي إيجابية ويستعيد الأخوان ما فقداه بشكل ما",
        ],
        "false_facts": [
            "إدوارد يفقد عينيه في بداية القصة",
            "بطل القصة الوحيد هو روي مصطنغ",
            "ألفونس يفقد قلبه ويُعوَّض بآلة اصطناعية",
            "المانغا من تأليف ماساشي كيشيموتو",
            "الشرير الرئيسي يُدعى داركنس أو الظلام الأكبر",
            "مبدأ الخيمياء الأساسي هو التحكم في العناصر الأربعة",
            "الهومونكولاي مخلوقات فضائية قادمة من كوكب آخر",
            "الحجر الفلسفي مصنوع من معدن نادر يُستخرج من الأرض",
            "روي مصطنغ يسعى للتقاعد المبكر من الجيش",
            "المانغا صدرت في مجلة Weekly Shonen Jump",
            "صدر الأنمي لأول مرة عام 2003",
            "وينري روكبل هي أخت إدوارد الكبرى",
            "الأخوان يسعيان لاستعادة ثروة فقدها والدهما",
            "عاصمة الدولة تسمى ريفانستون",
            "الأنمي الأول عام 2003 مطابق تماماً لأحداث برذرهود",
            "ألفونس جسده محاصر في دفتر سحري لا في درع",
            "الخيمياء في هذا العالم مسموح بها لتحضير الإنسان",
            "المانغا صدرت في مجلة Bessatsu Shonen Magazine",
            "شخصية هيوز تعيش حتى نهاية القصة وتساعد الأخوين",
            "أبو الإنسانية خلق الهومونكولاي ليحاربوا أعداء الدولة",
            "القصة تدور في عالم مستقبلي بتقنية عالية",
            "إدوارد يقبل استخدام الحجر الفلسفي بلا تردد",
            "نهاية الأنمي مأساوية ويموت الأخوان في النهاية",
            "ليئون آيزنبرغ هومونكولاس يتخفى كرجل عجوز",
            "الكيميائيون العسكريون يحملون لقب ذا الجليد وذا الماء وغيرها",
            "إدوارد يفقد ذراعه اليمنى وساقه اليسرى وليس العكس",
            "الأخوان يكتشفان أن الحكومة صادقة ولا تخفي أي أسرار",
            "المانغا من رسم تاكيشي أوباتا",
            "الهومونكولاي مخلوقات طبيعية تطورت في الصحراء",
            "وينري روكبل تصنع أسلحة للجيش وليس أطرافاً اصطناعية",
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
            "عائلة زولديك عائلة قتلة محترفين شهيرة في العالم",
            "غون يسعى للعثور على والده جِن فريكس المحقق الأسطوري",
            "امتحان الهانتر هو اختبار خطير يتحداه المتقدمون لنيل الرخصة",
            "كيلوا مُدرَّب على القتل منذ طفولته من قِبل عائلته",
            "هيسوكا شخصية غامضة ومعقدة تُعدّ من أقوى الشخصيات",
            "قصة مملكة النمل من أشهر قصص الأنمي وأعمقها",
            "النمل الكيميري مخلوقات تمتص قدرات البشر وتكوّن مملكتها",
            "كوابا ملك النمل الكيميري أحد أقوى الشخصيات في الأنمي",
            "إصدار 1999 سبق إصدار 2011 ولكنه لم يُكمل أحداث المانغا",
            "ليوريو بارينيبيبر هو صديق غون الثالث وطموحه أن يصبح طبيباً",
            "المانغا مشهورة بانقطاعات كاتبها المتكررة لفترات طويلة",
            "عالم الأنمي مقسم إلى مناطق مجهولة ومناطق معروفة",
            "كيلوا يمتلك قدرة نِن تُدعى غودسبيد تتعلق بالكهرباء",
            "الرخصة الذهبية للهانتر تفتح أبواباً هائلة في هذا العالم",
            "كيلوا يُعدّ نابغة جيله بفضل تدريبه المبكر المكثف",
            "قصة يورك نيو سيتي تُعدّ من أفضل قصص الأنمي",
            "نيتيرو هيزون هو رئيس رابطة الهانترز وأسطورة قتال",
            "جدار غون الداخلي يمنعه من استخدام كامل طاقته في البداية",
            "هيسوكا يستخدم أوراق اللعب كسلاح رئيسي في القتال",
            "الأنمي يمتلك شخصيات معقدة بدلاً من أبطال وأشرار واضحين",
            "كيلوا يُطوّر نِن الكهربائي إلى مستويات متقدمة جداً",
            "شريحة كيلوا الدماغية زُرعت من قِبل أخيه إيلوميي لتتحكم فيه",
            "كُرَبَة النمل كانت قريبة من غون وتُعتبر نقطة تحوّل في القصة",
            "المانغا لم تكتمل حتى الآن بسبب وضع صحة الكاتب",
        ],
        "false_facts": [
            "المانغا من تأليف ماساشي كيشيموتو",
            "يحتوي الأنمي على نظام قوى يُسمى التشاكرا",
            "بطل القصة الرئيسي هو كيلوا زولديك",
            "عائلة زولديك عائلة تجار أثرياء مشهورون بالتجارة",
            "غون يسعى للعثور على أمه المفقودة",
            "امتحان الهانتر اختبار آمن يركز على الذكاء فقط",
            "كيلوا نشأ في عائلة عادية بدون أي تدريب خاص",
            "هيسوكا شخصية ثانوية بسيطة لا تأثير لها في الأحداث",
            "قصة مملكة النمل من أقل القصص شهرة في الأنمي",
            "النمل الكيميري مخلوقات من الفضاء الخارجي",
            "كوابا ملك النمل الكيميري أضعف الشخصيات في القصة",
            "إصدار 1999 أكمل أحداث المانغا بالكامل",
            "ليوريو يطمح أن يصبح قائداً عسكرياً",
            "المانغا تصدر بانتظام شهري دون أي انقطاعات",
            "كيلوا يمتلك قدرة نِن تتعلق بالنار",
            "الرخصة الذهبية للهانتر لا تمنح أي مزايا فعلية",
            "نيتيرو هيزون رئيس رابطة الهانترز شخصية ضعيفة التأثير",
            "غون يستطيع استخدام كامل طاقته منذ بداية القصة",
            "هيسوكا يستخدم السيف كسلاحه الرئيسي",
            "الأنمي يُقدّم الشخصيات بشكل مبسط بين أبطال وأشرار واضحين",
            "شريحة كيلوا زُرعت من قِبل والده لتحميه من الأعداء",
            "المانغا اكتملت ونُشر فصلها الأخير عام 2022",
            "كيلوا لا يمتلك أي ميزة خاصة في القتال مقارنة بأقرانه",
            "قصة يورك نيو سيتي تُعدّ من أضعف قصص الأنمي",
            "غون يسعى لامتلاك رخصة هانتر فقط بسبب المال",
            "عالم الأنمي مكشوف بالكامل ولا توجد مناطق مجهولة فيه",
            "كُرَبَة النمل كانت عدوة لدودة لغون طوال القصة",
            "الرخصة الذهبية والفضية للهانتر متساويتان في الأهمية",
            "ليوريو هو صديق كيلوا الأول قبل أن يلتقي غون",
            "هيسوكا يستخدم العلكة السحرية كسلاحه ويسميها الرياضيات",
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
            "هدف البطل إنقاذ أخته وإيجاد علاج لتحويلها لإنسان",
            "المانغا من تأليف كويوهارو غوتوغي",
            "الشيطان الأقوى هو موزان كيبوتسيجي مؤسس جنس الشياطين",
            "قاطعو الشياطين يستخدمون تنفساً خاصاً يمنحهم قوى إضافية",
            "أسلوب تانجيرو يُسمى نفَس الماء ثم يطور نفَس الشمس",
            "رفاق تانجيرو الرئيسيون زينيتسو وإينوسوكي",
            "زينيتسو يستطيع القتال بكامل قوته فقط عندما يكون نائماً",
            "إينوسوكي ترعرع في الغابة مع الخنازير ويرتدي رأس خنزير",
            "المانغا انتهت عام 2020 بعد 23 مجلداً",
            "الأعمدة التسعة هم أقوى قاطعي الشياطين في المنظمة",
            "نيزوكو تُحارب الشياطين رغم كونها شيطانة بنفسها",
            "فيلم مقطورة لا متناهية حقق إيرادات ضخمة جداً في اليابان",
            "صدر الأنمي لأول مرة عام 2019",
            "المانغا صدرت في مجلة Weekly Shonen Jump",
            "تانجيرو يحمل قرطاً مميزاً ورثه عن والده",
            "الشياطين تتفتت في ضوء الشمس ولا يمكنها البقاء بالنهار",
            "القيصر أوباي اليمبو هو من الأعمدة التسعة ومشهور بقوته الهائلة",
            "نيزوكو تتميز بقدرة نادرة تسمح لها بالتجول نهاراً لاحقاً",
            "الأنمي يتميز بمشاهد الرسوم المتحركة عالية الجودة استثنائياً",
            "تانجيرو يمتلك حاسة شم قوية جداً تساعده في التعرف على الشياطين",
            "رنكو تسوئو هي من الأعمدة وتُعدّ من الشخصيات المحبوبة",
            "الأعمدة يُطلق عليهم اسم هاشيرا في اليابانية",
            "القصة تدور في اليابان خلال حقبة تايشو أوائل القرن العشرين",
            "نيزوكو تحمل صندوقاً صغيراً يحميها من ضوء الشمس أثناء السفر",
            "موزان كيبوتسيجي أكثر من ألف سنة يعيش متخفياً بين البشر",
            "أسلوب نفَس الشمس هو أصل جميع أنماط التنفس الأخرى في القصة",
        ],
        "false_facts": [
            "تحول أخو البطل إلى شيطان وليس أخته",
            "يصنف الأنمي ضمن فئة السينين",
            "الشيطان الأقوى هو أكازا قائد الشياطين الحقيقي",
            "قاطعو الشياطين يستخدمون سحراً يستدعون مخلوقات",
            "أسلوب تانجيرو يُسمى نفَس النار منذ البداية",
            "رفاق تانجيرو الرئيسيون هما كيانو وهيرو",
            "زينيتسو يستطيع القتال بكامل قوته فقط عندما يكون غاضباً",
            "إينوسوكه ترعرع في المدينة ويرتدي قناع حديدي",
            "المانغا انتهت عام 2023 بعد 30 مجلداً",
            "الأعمدة الأربعة هم أقوى قاطعي الشياطين",
            "نيزوكو تُساعد الشياطين الآخرين بسبب طبيعتها",
            "فيلم مقطورة لا متناهية كان فشلاً تجارياً في اليابان",
            "صدر الأنمي لأول مرة عام 2016",
            "المانغا صدرت في مجلة Monthly Shonen Magazine",
            "تانجيرو يحمل سيفاً ذهبياً ورثه عن جده",
            "الشياطين تزداد قوة في ضوء الشمس ولهذا تخرج نهاراً",
            "نيزوكو لديها قدرة تجعلها تتكلم بشكل طبيعي طوال القصة",
            "الأنمي يتميز بمشاهد رسوم متحركة عادية الجودة",
            "تانجيرو يمتلك حاسة سمع خارقة لاكتشاف الشياطين",
            "الأعمدة يُطلق عليهم اسم سامورا في اليابانية",
            "القصة تدور في اليابان الحديثة في القرن الحادي والعشرين",
            "نيزوكو لا تحتاج حمايةً من ضوء الشمس وتتجول بحرية",
            "موزان كيبوتسيجي ظهر للوجود منذ مئة عام فقط",
            "أسلوب نفَس الشمس يُعدّ أضعف أنماط التنفس",
            "القيصر أوباي اليمبو لم يكن يوماً من الأعمدة التسعة",
            "رنكو تسوئو هي من الأشرار الرئيسيين في القصة",
            "تانجيرو يبدأ برحلته وحيداً دون رفاق طوال الأحداث",
            "الشياطين تستطيع التكاثر عن طريق الكدمات",
            "الأعمدة التسعة ينحازون في النهاية لجانب موزان",
            "نفَس الماء أصل جميع أنماط التنفس في العالم",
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
            "المعالج في المدرسة العليا للسحر ساتوروغوجو أقوى شخصية في الأنمي",
            "يوجي يسعى لجمع جميع أصابع سوكونا وتدميرها",
            "صدر الأنمي لأول مرة عام 2020",
            "المانغا صدرت في مجلة Weekly Shonen Jump",
            "ميغومي فوشيغورو هو أحد رفاق يوجي ويستخدم تقنية العشرة ظلال",
            "نوباره يوشينو ترفاق يوجي وتستخدم دمى مسامير في القتال",
            "سوكونا له أربعة وعشرون إصبعاً وكل إصبع يزيد قوته",
            "اللعنات هي مخلوقات تتشكّل من مشاعر الخوف والكره البشري",
            "مدرسة طوكيو العليا للسحر هي المؤسسة الرئيسية في القصة",
            "قصة رباط شيبويا من أشهر وأعمق قصص الأنمي",
            "غوجو ساتورو يمتلك قدرة اللانهاية التي تجعله شبه محصّن",
            "يوجي يمتلك قوة جسدية هائلة حتى قبل ابتلاع أصابع سوكونا",
            "ريتسو زيبزوو أو يوتا أوكوتسو يظهر في مدرسة طوكيو أيضاً",
            "الأشباح السوداء هي لعنات مستوى خاص لا يقدر عليها أي معالج عادي",
            "كوغامي هو معالج ميت يُستدعى روحه لمهام خاصة",
            "نهاية سوكونا تُعدّ من أكثر نهايات الشخصيات إثارة للجدل",
            "المانغا بدأت عام 2018",
            "المعالجون يستخدمون طاقة اللعنة للقتال ضد المخلوقات",
            "صدرت موسم ثانٍ من الأنمي أنتجته MAPPA أيضاً",
            "كانجي نيشيمييا هي أحد شخصيات المدرسة العليا",
            "غيتو سوغورو كان يوماً معالجاً نبيلاً قبل أن ينحرف",
            "غوجو ساتورو يستخدم عيون السماء الزرقاء وهي تقنيته الخاصة",
            "يوجي يُنفّذ عقوبة الإعدام لأنه يحمل روح سوكونا",
            "سوكونا يُعدّ أقوى لعنة في التاريخ البشري",
            "الأنمي يمتزج فيه أسلوب الرعب مع الأكشن بشكل مميز",
        ],
        "false_facts": [
            "يبتلع البطل عيناً لكيان شيطاني اسمه سوكونا",
            "المانغا من تأليف ماساشي كيشيموتو",
            "غوجو ساتورو هو بطل القصة الرئيسي وليس يوجي",
            "المعالج في المدرسة العليا للسحر اسمه أوسامو دازاي",
            "يوجي يسعى لجمع أصابع سوكونا واستخدامها لنفسه",
            "صدر الأنمي لأول مرة عام 2016",
            "المانغا صدرت في مجلة Monthly Jump",
            "ميغومي فوشيغورو يستخدم تقنية العشرة عناصر",
            "نوباره تستخدم سيفاً طويلاً في القتال",
            "سوكونا له أربعة أصابع فقط وكل إصبع يمنح قدرة مختلفة",
            "اللعنات كائنات فضائية جاءت من عالم آخر",
            "مدرسة أوساكا العليا للسحر هي المؤسسة الرئيسية في القصة",
            "غوجو ساتورو يمتلك قدرة السرعة الخارقة فقط",
            "يوجي يمتلك قوة جسدية ضعيفة قبل ابتلاع أصابع سوكونا",
            "المانغا بدأت عام 2015",
            "المعالجون يستخدمون عناصر الطبيعة للقتال",
            "الموسم الثاني أنتجته شركة مختلفة عن الأولى",
            "غيتو سوغورو كان لعنة منذ ظهوره الأول",
            "غوجو ساتورو يستخدم عيون اللهب في تقنيته الخاصة",
            "يوجي يُبرأ من عقوبة الإعدام في بداية القصة نهائياً",
            "سوكونا يُعدّ أضعف لعنة في التاريخ ولهذا تُجزّأ أصابعه",
            "قصة رباط شيبويا هي من أقل قصص الأنمي شعبية",
            "المدرسة العليا للسحر تقع في مدينة أوساكا",
            "كانجي نيشيمييا هي رئيسة المدرسة العليا للسحر",
            "غوجو ساتورو أستاذ يتساوى مع طلابه في القوة",
            "نوباره يوشينو تستخدم قوة الماء في القتال",
            "سوكونا ليس اللعنة الأقوى بل يأتي في المرتبة الثالثة",
            "ميغومي فوشيغورو يطمح لأن يصبح معالجاً عادياً دون مغامرات",
            "اللعنات تنشأ من مشاعر الفرح والسعادة البشرية",
            "الأنمي يركز على الرومانسية أكثر من مشاهد القتال",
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
            "قاطعو الأرواح يحاربون الشياطين الجشعة المسماة هولوز",
            "رويا كوتشيكي تنتمي لعائلة نبيلة داخل مملكة الأرواح",
            "عالم الأموات يُسمى سيريتي في الأنمي",
            "كل قاطع أرواح يمتلك سيفاً روحانياً يُسمى زانباكوتو",
            "السيف الروحاني يملك روحاً داخله ويمكن التحاور معه",
            "إيشيغو يمتلك قوة هائلة غير عادية حتى بين قاطعي الأرواح",
            "الشرير الرئيسي في قصة أرانكار هو أيزن سوسوكي",
            "أيزن خطط لخيانة مملكة الأرواح منذ سنوات طويلة",
            "ألون بقار أو أولكويورا من الأرانكار الأقوياء المخلصين لأيزن",
            "شيرو إيشيغو هو الروح الداخلية البيضاء التي تعيش داخل إيشيغو",
            "المانغا انتهت عام 2016 بعد 74 مجلداً",
            "الأنمي عاد بفصل جديد عام 2022 اسمه حرب الدم الألف سنوي",
            "صدرت المانغا في مجلة Weekly Shonen Jump",
            "إيشيغو يمتلك قوى متعددة منها قاطع أرواح ونصف هولو",
            "رنجيكو ماتسوموتو هي معاونة الكابتن توشيرو هيتسوغايا",
            "الكابتن القرد شينسوي كيوراكو يُعدّ من أقوى الكابتنات",
            "ييتشيغو يواجه في البداية قوة هولو ضخمة لإنقاذ عائلته",
            "نقطة البانكاي هي المرحلة الثانية والنهائية في تحرير السيف",
            "القصة تحتوي على ثلاث قصص رئيسية كبرى",
            "أوريهيمي إينوي صديقة إيشيغو تمتلك قوة الحماية والشفاء",
            "إيشيغو يتدرب مع الكابتن السابق يوروئيتشي شيهوئين",
            "أيزن ابتكر حجر الهوغيوكو الذي يحوّل قاطعي الأرواح لأرانكار",
            "المانغا صدرت عام 2001 وانتهت بعد 15 عاماً",
            "الكابتن الجنرال هو القائد الأعلى لجميع كابتنات مملكة الأرواح",
        ],
        "false_facts": [
            "صدر الأنمي لأول مرة عام 2001",
            "المانغا من تأليف إيتشيرو أودا",
            "بطل القصة هو روكيا كوتشيكي",
            "قاطعو الأرواح يحاربون الشياطين المسماة هوموكولاي",
            "رويا كوتشيكي تنتمي لعائلة بسيطة في مملكة الأرواح",
            "عالم الأموات يُسمى سينكاي في الأنمي",
            "كل قاطع أرواح يمتلك سيفاً مادياً عادياً بلا روح",
            "السيف الروحاني لا يمتلك روحاً ولا يمكن التحاور معه",
            "إيشيغو يمتلك قوة عادية مساوية لمعظم قاطعي الأرواح",
            "الشرير الرئيسي في قصة أرانكار هو بيريلي غرانبيسير",
            "أيزن كان وفياً لمملكة الأرواح حتى اللحظة الأخيرة",
            "المانغا انتهت عام 2010 بعد 40 مجلداً",
            "الأنمي عاد بفصل جديد عام 2019",
            "صدرت المانغا في مجلة Monthly Shonen Magazine",
            "شيرو إيشيغو هو روح خارجية تسكن جسداً آخر",
            "إيشيغو يمتلك قوة قاطع أرواح فقط بدون قوى أخرى",
            "رنجيكو ماتسوموتو هي كابتن فيلق مستقل",
            "الكابتن توشيرو هيتسوغايا يُعدّ الكابتن الأكبر سناً",
            "البانكاي هي المرحلة الأولى في تحرير السيف وليس الثانية",
            "القصة تحتوي على قصة رئيسية واحدة فقط",
            "أوريهيمي تمتلك قوة الهجوم والتدمير الخارق",
            "إيشيغو يتدرب مع والده اليشيرو مباشرة منذ البداية",
            "أيزن ابتكر السيوف الروحانية أساساً في بداية القصة",
            "المانغا صدرت عام 2005",
            "الكابتن الجنرال هو مستشار ملك مملكة الأرواح فقط",
            "إيشيغو يصبح قاطع أرواح بعد لقائه بأيزن سوسوكي",
            "أولكويورا من الأرانكار المخلصين لشيرو إيشيغو",
            "قاطعو الأرواح في مملكة الأرواح ينقسمون لعشرة فيالق",
            "ييتشيغو يواجه في البداية أيزن لإنقاذ عائلته",
            "الكابتن شينسوي كيوراكو كان أضعف الكابتنات تاريخياً",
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
            "المانغا من تأليف كوهي هوريكوشي",
            "البطل يرث قوة ون فور أول من البطل الأعظم أول ماي",
            "مدرسة يو إيه هي أشهر مدرسة لتدريب الأبطال",
            "الشرير الرئيسي هو شيغاراكي توموورا الذي يمتلك قوة التحلل",
            "باكوغو كاتسوكي هو منافس ديكو من طفولتهما",
            "قوة ون فور أول تُكسر جسم ديكو بسبب قوتها الهائلة",
            "شوتو تودوروكي ابن البطل الأعظم إينديفور يمتلك قوتي الجليد والنار",
            "ديكو يطوّر تدريجياً أسلوب استخدام قوة ون فور أول بدون تدمير جسده",
            "أول ماي يُعدّ الرمز الأعظم للسلام في هذا العالم",
            "صدر الأنمي لأول مرة عام 2016",
            "المانغا صدرت في مجلة Weekly Shonen Jump",
            "المجرمون الخارقون يُسمون الأشرار أو فيلانز",
            "أول ماي يمنح ديكو قوته بعد تدريب مضنٍ لعشرة أشهر",
            "إيراسرهيد هو المعلم الرئيسي للصف أ1 في مدرسة يو إيه",
            "الأبطال يحتاجون تراخيص رسمية لممارسة نشاطهم",
            "قوة تودوروكي مزيج من قوة والده وأمه الموروثتين",
            "الليغ أو عصبة الأشرار تهدد سلام المجتمع الخارق",
            "ديكو وباكوغو كانا صديقين في صغرهما قبل أن ينقلب الوضع",
            "صدرت المانغا عام 2014 في مجلة Jump",
            "البطل مينيتا مينورو عضو في الصف أ1 معروف بصغر حجمه",
            "توگا هيمي من أعضاء عصبة الأشرار تمتلك قوة التحوّل لأشكال أخرى",
            "قوة ون فور أول تحتوي على قوى عدة ورثها أصحابها السابقون",
            "المانغا انتهت عام 2024",
            "أول ماي بعد تحويل قوته لديكو يبقى بدون قدرات خارقة",
            "ديكو يُصنّف قدراته الجديدة وفق أساليب مختلفة كالطفرة الكاملة",
        ],
        "false_facts": [
            "وُلد البطل بأقوى قوة خارقة موجودة في العالم",
            "بطل القصة الرئيسي هو شوتو تودوروكي",
            "المانغا من تأليف ماساشي كيشيموتو",
            "الشرير الرئيسي هو أول فور ذا أول الذي سرق قوة الجميع",
            "باكوغو كاتسوكي هو صديق المقرب لديكو طوال القصة بلا خلافات",
            "قوة ون فور أول تجعل ديكو يقاتل بلا أي جهد",
            "شوتو تودوروكي يمتلك فقط قوة الجليد وليس النار",
            "ديكو يستخدم قوة ون فور أول كاملة منذ البداية",
            "أول ماي يُعدّ الرمز الأعظم للحرب في العالم",
            "صدر الأنمي لأول مرة عام 2012",
            "المانغا صدرت في مجلة Monthly Shonen Magazine",
            "المجرمون الخارقون يُسمون الشياطين",
            "أول ماي يمنح ديكو قوته فور اللقاء الأول بدون تدريب",
            "إيراسرهيد هو المدير الرئيسي لمدرسة يو إيه",
            "الأبطال لا يحتاجون أي ترخيص لممارسة نشاطهم",
            "قوة تودوروكي موروثة من جده وليس والديه",
            "ديكو وباكوغو لم يلتقيا أبداً قبل دخول مدرسة يو إيه",
            "البطل مينيتا مينورو عضو في صف الأشرار",
            "توگا هيمي من أعضاء عصبة الأبطال",
            "قوة ون فور أول قوة واحدة فقط ولا تحتوي على قوى سابقة",
            "المانغا انتهت عام 2019",
            "أول ماي بعد تحويل قوته لديكو يحتفظ بقدراته كاملة",
            "المانغا صدرت عام 2010",
            "صدر الأنمي لأول مرة عام 2014",
            "تودوروكي ابن إينديفور يكره والده ويحبه في نفس الوقت منذ البداية خطأ يبدأ في حبه",
            "إيراسرهيد يمتلك قوة الطيران التي يستخدمها في دروسه",
            "شيغاراكي يمتلك قوة تحويل الأشياء لذهب",
            "ديكو يُصنّف قدراته وفق أساليب اليابانية التقليدية",
            "الأبطال في مدرسة يو إيه يتدربون بدون أي دروس نظرية",
            "باكوغو يمتلك قوة إطلاق النيران وليس الانفجارات",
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
            "الهاوية تسبب آثاراً جانبية خطيرة عند الصعود منها",
            "المانغا من تأليف أكيتسوغو ماكوشي",
            "والدة ريكو ليسيريغانيما مستكشفة أسطورية اختفت في الهاوية",
            "الهاوية مقسّمة إلى طبقات تزداد خطورة كلما نزلت أعمق",
            "المستكشفون يُصنَّفون بألوان ورتب تبعاً لمستواهم",
            "الرتبة البيضاء هي أعلى الرتب وحاملوها لا يعودون من الأعماق",
            "ريكو تحلم بأن تصبح مستكشفة من الرتبة البيضاء مثل والدتها",
            "صدر الأنمي لأول مرة عام 2017",
            "المانغا صدرت في مجلة Web Comic Gamma",
            "أثر الصعود من الهاوية يُسمى لعنة الهاوية",
            "شخصية نانانشي هي أحد سكان الهاوية الذين يلتقيهم ريغ وريكو",
            "الأنمي يتميز بتناقض مظهره الكرتوني الجميل ومحتواه القاسي",
            "حاكم يوسو وجودة عقدة من أغرب شخصيات الأنمي وأكثرها إثارة للجدل",
            "الطبقة الثالثة من الهاوية تُسمى منحدر الإنسانية",
            "ريغ يمتلك سلاحاً قابلاً للتمدد يُسمى الإنكورد",
            "الأنمي يطرح أسئلة فلسفية عميقة حول القيمة والتضحية",
            "الأفلام الثلاثة المبنية على الأنمي حظيت باستحسان كبير",
            "موسيقى الأنمي من تأليف كيفن بينكرتون وتحظى بتقدير عالٍ",
            "الطبقة السادسة من الهاوية تُسمى الممنوعة وتختفي فيها الذكريات",
            "ريكو تمتلك بندقية خاصة ورثتها من والدتها",
            "نانانشي كان إنساناً قبل أن يتحوّل بسبب لعنة الهاوية",
            "الهاوية مليئة بالتحف والآثار العتيقة من حضارات مجهولة",
            "ميتي أحد أصحاب ريغ وريكو تحولت لمخلوق بسبب تجربة قسرية",
            "صدرت المانغا عام 2012 وما زالت جارية",
            "آثار الصعود تتصاعد خطورتها كلما صعدت من طبقة أعمق",
            "يوسو وجودة عقدة يقوم بتجارب مثيرة للجدل على سكان الهاوية",
        ],
        "false_facts": [
            "يصنف الأنمي ضمن فئة الشونين",
            "رفيق ريكو إنسان عادي يدعى ريو",
            "الهاوية لا تسبب أي أثر سلبي عند الصعود منها",
            "المانغا من تأليف ماساشي كيشيموتو",
            "والدة ريكو مستكشفة عادية لا تزال على قيد الحياة بالقرب منها",
            "الهاوية مكان آمن وهادئ بدون أي مخاطر حقيقية",
            "المستكشفون يُصنَّفون بأرقام من واحد إلى عشرة",
            "الرتبة البيضاء هي أدنى الرتب وتُمنح للمبتدئين",
            "صدر الأنمي لأول مرة عام 2020",
            "المانغا صدرت في مجلة Weekly Shonen Jump",
            "أثر الصعود من الهاوية يسمى نعمة الهاوية",
            "نانانشي شخصية خيالية لا تظهر في الأنمي الأصلي",
            "الأنمي يتميز بأسلوب رسم واقعي حاد وداكن",
            "الطبقة الثالثة من الهاوية تُسمى جنة المستكشفين",
            "ريغ يمتلك سلاحاً حرارياً يُسمى البركان",
            "الأنمي يركز على الرومانسية بين شخصياته الرئيسية",
            "موسيقى الأنمي لا تحظى بأي اهتمام يذكر",
            "الطبقة السادسة تُسمى طبقة النور وتزيد فيها الذكريات وضوحاً",
            "ريكو تمتلك سيفاً ورثته من والدتها",
            "نانانشي وُلد مخلوقاً في الهاوية ولم يكن إنساناً قط",
            "الهاوية خالية تماماً من أي تحف أو آثار",
            "ميتي هي شخصية إنسانية طبيعية لم تتغير طوال القصة",
            "صدرت المانغا عام 2018",
            "آثار الصعود تتناقص كلما صعدت من طبقة أعمق",
            "يوسو وجودة عقدة يحمي سكان الهاوية ويرعاهم برعاية كاملة",
            "الأنمي الكامل لا يطرح أي موضوعات فلسفية",
            "الرتبة الحمراء هي أعلى الرتب في الأنمي",
            "ريكو تسعى للهاوية بحثاً عن كنز ذهبي وليس عن والدتها",
            "الأفلام الثلاثة المبنية على الأنمي كانت فاشلة تجارياً",
            "حاكم يوسو وجودة عقدة يتسم بالأخلاق الرفيعة والنوايا الحسنة",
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
            "أليوكارد مصاص دماء يعمل تحت إمرة منظمة هيلسينغ",
            "شخصية سيراس فيكتوريا شرطية تحوّلت لمصاص دماء على يد أليوكارد",
            "المنظمة المعادية الرئيسية في أحداث أولتيميت هي ميلينيوم",
            "قائد ميلينيوم يُسمى الرئيس المَجّو",
            "أليوكارد يمتلك قدرات مبهمة هائلة منها إطلاق أرواح من جسده",
            "الأنمي أولتيميت هو الإصدار الأكثر أمانة لأحداث المانغا",
            "الأنمي الأصلي يختلف كثيراً عن أحداث المانغا",
            "الأحداث تدور في إنجلترا في العصر الحديث",
            "أليوكارد يمتلك مسدسين ضخمين كسلاحين رئيسيين",
            "شخصية أندرسون هي قاتل مقدس من الفاتيكان يواجه أليوكارد",
            "إنتيغرال هي الزعيمة الرسمية لمنظمة هيلسينغ",
            "أليوكارد يُكشف في النهاية أنه دراكولا الأصلي",
            "المانغا صدرت عام 1997 في مجلة يابانية",
            "المنظمة تحارب مصاصي دماء مصطنعين يُسمون الغوال",
            "ميلينيوم تحاول إشعال حرب لإعادة أمجاد النازية",
            "شخصية بيرتي أو الغريب الشقراء من الأشرار الرئيسيين",
            "أليوكارد يمنح قوة مصاص الدماء لسيراس فيكتوريا",
            "الأنمي من إنتاج شركة مادهاوس للإصدار الأصلي",
            "أولتيميت صدرت كسلسلة OVA وليس كمسلسل تلفزيوني",
            "الأنمي يتميز بمشاهد عنف صريح لا تصلح للأطفال",
            "فالتر هو خادم مخضرم لعائلة هيلسينغ يملك أسلاكاً كسلاح",
            "منظمة هيلسينغ تعمل تحت إشراف ملكي بريطاني سري",
            "سيراس فيكتوريا تتطور بشكل كبير خلال أحداث أولتيميت",
            "أليوكارد يمكنه الاختفاء والظهور في أماكن مختلفة في أي وقت",
            "أندرسون يمتلك قدرة التجديد السريع ويحمل حرباء مقدسة",
        ],
        "false_facts": [
            "يصنف الأنمي ضمن فئة الشونين",
            "أليوكارد إنسان عادي لا يمتلك قوى خارقة",
            "المانغا من تأليف ماساشي كيشيموتو",
            "تدور الأحداث في اليابان وليس إنجلترا",
            "سيراس فيكتوريا تحوّلت لمصاص دماء على يدها الخاصة",
            "المنظمة المعادية الرئيسية في أولتيميت هي مافيا روسية",
            "قائد ميلينيوم يُسمى الكابتن الأحمر",
            "أليوكارد يمتلك سيفاً ذهبياً كسلاحه الوحيد",
            "أندرسون هو قاتل مقدس من الكنيسة اليابانية",
            "إنتيغرال هيلسينغ هي مساعدة أليوكارد وليست زعيمته",
            "أليوكارد في النهاية مجرد مصاص دماء عادي بلا أصل أسطوري",
            "ميلينيوم تحاول إشعال حرب لإعادة الإمبراطورية اليابانية",
            "أليوكارد يمنح قوة مصاص الدماء لإنتيغرال",
            "أولتيميت صدرت كمسلسل تلفزيوني من 24 حلقة",
            "الأنمي مناسب لجميع الأعمار بما فيها الأطفال",
            "فالتر يستخدم ترسانة أسلحة نارية تقليدية في قتاله",
            "منظمة هيلسينغ منظمة تجارية لا صلة لها بالدولة",
            "الأنمي الأصلي أكثر أمانة للمانغا من أولتيميت",
            "سيراس فيكتوريا لا تتطور طوال القصة",
            "أليوكارد يعمل مستقلاً بدون أي منظمة تتبعها",
            "المانغا صدرت عام 2005",
            "شخصية بيرتي من أبطال قصة هيلسينغ",
            "المنظمة تحارب أشباح وليس مصاصي دماء",
            "أليوكارد لا يمكنه التنقل أو الاختفاء",
            "أندرسون وأليوكارد يتعاونان منذ بداية القصة بلا مواجهة",
            "الأنمي من إنتاج شركة Sunrise",
            "المانغا صدرت في مجلة Weekly Shonen Jump",
            "إنتيغرال هيلسينغ رجل وليست امرأة",
            "الغوال في الأنمي هم مصاصو الدماء القدامى الأصليون",
            "أليوكارد يفضل تجنب القتال ويسعى للسلام دائماً",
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
            "ليلوش يخفي هويته تحت اسم زيرو قائد مقاومة الأوردر الأسود",
            "سوزاكو كوروروغي هو صديق ليلوش منذ الطفولة ويعمل في الجانب المعارض",
            "أخت ليلوش نونالي فقدت بصرها وقدرتها على المشي",
            "الأنمي يتميز بآليات قتالية ضخمة تُسمى نايتمير فريمز",
            "قوة الجيس مقيدة بشروط: لا تعمل على نفس الشخص مرتين",
            "ليلوش ابن الإمبراطور البريطاني وأمير مطرود من الأسرة الحاكمة",
            "C.C هي فتاة خالدة تمنح ليلوش قوة الجيس وترافقه",
            "المانغا من تأليف إيتشيرو أوكوتشي",
            "ليلوش يستخدم الشطرنج استعارةً لبراعته الاستراتيجية الفائقة",
            "نهاية الأنمي تُعدّ من أكثر النهايات تأثيراً ومناقشة بين المشاهدين",
            "صدر الأنمي لأول مرة عام 2006",
            "الأنمي مكوّن من موسمين رئيسيين هما R1 وR2",
            "ليلوش يُخطط لإسقاط النظام البريطاني من الداخل",
            "شخصية كالين ستادتفيلد من أبرز مقاتلي الأوردر الأسود",
            "الإمبراطور شارل زي بريطانيا هو والد ليلوش",
            "قوة الجيس تتفعّل عبر التواصل البصري المباشر",
            "ليلوش يتخلى عن كل شيء من أجل خطته النهائية",
            "الأنمي يُناقش موضوعات السياسة والسلطة والتضحية",
            "أورنوش الشرير الرئيسي في موسم R2 هو شنزو هسو",
            "الأنمي حظي بشعبية كبيرة في اليابان والعالم العربي",
            "سوزاكو يصبح في النهاية الفارس الإمبراطوري الأقوى",
            "صدر فيلم انتعاش ليلوش بعد نهاية الأنمي مباشرة",
            "خطة ليلوش النهائية تُسمى خطة R2 أو خطة صفر ريكوينم",
            "نونالي ليلوش أخته تُعتبر من أهم دوافعه",
            "رسم الأنمي يعتمد على أسلوب CLAMP الفريد",
        ],
        "false_facts": [
            "بطل القصة الرئيسي هو سوزاكو كوروروغي",
            "يمتلك البطل قوة تتحكم في العقول تُسمى الشيرينغان",
            "تدور أحداث الأنمي في أمريكا التي تحتل اليابان",
            "ليلوش يخفي هويته تحت اسم سامورا الغامض",
            "أخت ليلوش نونالي فقدت ذاكرتها فقط",
            "الأنمي لا يحتوي على أي آليات قتالية ضخمة",
            "قوة الجيس تعمل على نفس الشخص مرات لا محدودة",
            "ليلوش ابن رئيس الوزراء البريطاني العادي",
            "C.C فتاة عادية بدون أي قدرات خاصة",
            "المانغا من تأليف ماساشي كيشيموتو",
            "ليلوش لا يستخدم الشطرنج ولا يملك أي براعة استراتيجية",
            "نهاية الأنمي إيجابية جداً وتُرضي الجميع",
            "صدر الأنمي لأول مرة عام 2010",
            "الأنمي مكوّن من ثلاثة مواسم رئيسية",
            "ليلوش يُخطط لإسقاط النظام بالقوة العسكرية المباشرة",
            "قوة الجيس تتفعّل عبر اللمس المباشر باليد",
            "ليلوش يحتفظ بكل شيء ولا يضحي بأي شيء في خطته",
            "الإمبراطور شارل هو عم ليلوش وليس والده",
            "شخصية كالين ستادتفيلد من أبرز مقاتلي الجيش البريطاني",
            "الأنمي لا يتناول أي موضوعات سياسية",
            "سوزاكو يصبح في النهاية قائد الأوردر الأسود",
            "صدر فيلم انتعاش ليلوش قبل نهاية الأنمي بعدة سنوات",
            "خطة ليلوش النهائية تُسمى خطة المستقبل الذهبي",
            "نونالي وُلدت بدون حاسة البصر ولم تفقدها في الأحداث",
            "رسم الأنمي يعتمد على الأسلوب الواقعي المشابه للفوتوغرافيا",
            "الأنمي مقتبس من مانغا طويلة تتجاوز 40 مجلداً",
            "C.C تُعطي الجيس لسوزاكو وليس لليلوش",
            "قوة الجيس تتفعّل عبر التواصل الصوتي فقط",
            "يصنف الأنمي ضمن فئة الأطفال",
            "ليلوش يكشف هويته كزيرو للجميع في أول حلقة",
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
            "المنظمة الرئيسية في الأنمي تُسمى نيرف",
            "والد شينجي غيندو إيكاري هو مدير منظمة نيرف",
            "ريي أياناما فتاة غامضة تقود Eva-00",
            "أسوكا لانغلي سوريو فتاة ألمانية يابانية تقود Eva-02",
            "الأعداء التي تقاتلهم آليات Eva تُسمى الملائكة",
            "الأنمي يتعمق في تحليل نفسية الشخصيات بشكل غير معتاد",
            "نهاية الأنمي التلفزيوني تُعدّ من أكثر النهايات إثارة للجدل",
            "صدر فيلم نهاية إيفانجليون عام 1997 كبديل للنهاية التلفزيونية",
            "الأنمي تأثر بنظريات فلسفية ودينية متعددة",
            "مشروع التكامل البشري هو المخطط السري الرئيسي في القصة",
            "ميساتو كاتسوراغي هي المشرفة على العمليات في نيرف وحارسة شينجي",
            "العلماء ريتسوكو أكاغي تعمل في نيرف وتعرف أسراراً خطيرة",
            "الأنمي يُصنَّف من أعظم الأنميات في التاريخ ولا يزال مؤثراً",
            "سلسلة ريبيلد لإيفانجليون صدرت بين 2007 و2021 كأفلام",
            "Eva-01 هي الآلية الخاصة بشينجي وتتميز بلون أرجواني",
            "شينجي يعاني من مشاكل نفسية حادة ويتردد كثيراً في قراراته",
            "غيندو إيكاري يستغل ابنه شينجي لتحقيق مآربه الشخصية",
            "الملاك الثالث عشر يُعدّ من أصعب الملائكة في القصة",
            "الأنمي يستخدم رمزية دينية مسيحية ويهودية بشكل واسع",
            "نيرف توجد في قاعدة سرية تحت مدينة طوكيو 3",
            "صدرت المانغا المقتبسة من الأنمي من رسم يوشيوكي سادامو",
            "قصة Rebuild تختلف جوهرياً عن النسخة التلفزيونية الأصلية",
            "شخصية كاوورو ناغيسا تظهر في المراحل الأخيرة وتترك أثراً عميقاً",
            "Lilith وAdam هما كيانان ضخمان في قاعدة نيرف لهما أهمية محورية",
            "الأنمي أثّر بشكل كبير في صناعة الأنمي العالمية بعد صدوره",
        ],
        "false_facts": [
            "صدر الأنمي عام 2001",
            "البطل الرئيسي هو ريي أياناما",
            "الأنمي من إخراج ماكوتو شينكاي",
            "المنظمة الرئيسية في الأنمي تُسمى سيكتيون",
            "والد شينجي غائب عن الأحداث تماماً بلا أي تأثير عليه",
            "ريي أياناما تقود Eva-02 وليس Eva-00",
            "أسوكا فتاة يابانية بحتة بدون أي جذور أوروبية",
            "الأعداء في الأنمي تُسمى الشياطين",
            "الأنمي يركز على الأكشن فقط بدون أي تعمق نفسي",
            "نهاية الأنمي التلفزيوني من أكثر النهايات وضوحاً ورضا",
            "فيلم نهاية إيفانجليون صدر عام 2005",
            "الأنمي مستوحى فقط من الخيال العلمي بدون أي فلسفة",
            "مشروع التكامل البشري هدفه إنقاذ البشرية من الملائكة",
            "ميساتو كاتسوراغي هي والدة شينجي في القصة",
            "سلسلة ريبيلد صدرت بين 2000 و2010",
            "Eva-01 لون أخضر وليس أرجوانياً",
            "شينجي شخصية واثقة من نفسها ولا تعاني من أي مشاكل نفسية",
            "غيندو إيكاري يُعدّ من أفضل الآباء في عالم الأنمي",
            "الأنمي لا يستخدم أي رمزية دينية أو فلسفية",
            "نيرف توجد في قاعدة فوق الأرض في مدينة مفتوحة",
            "قصة Rebuild مطابقة تماماً للنسخة التلفزيونية الأصلية",
            "شخصية كاوورو ناغيسا تظهر منذ الحلقة الأولى",
            "الأنمي لم يؤثر في صناعة الأنمي بشكل يُذكر",
            "الأنمي من إنتاج شركة Bones",
            "صدرت المانغا من رسم هيديياكي آنو نفسه",
            "Eva-00 لون أحمر وتقودها أسوكا",
            "الملائكة في الأنمي تشبه ملائكة الأديان تماماً بأجنحة بيضاء",
            "غيندو إيكاري يكشف أسراره لشينجي منذ البداية",
            "Lilith وAdam لا يلعبان أي دور في الأحداث الرئيسية",
            "ميساتو كاتسوراغي شخصية ثانوية لا تظهر إلا في حلقات قليلة",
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
            "شريك سبايك الرئيسي هو جت بلاك الشرطي السابق",
            "فاي فالنتاين امرأة غامضة لا تتذكر ماضيها تنضم للطاقم",
            "إيد شخصية صبية عبقرية في اختراق الشبكات الإلكترونية",
            "الأنمي مكوّن من 26 حلقة فقط بجودة عالية جداً",
            "الشرير الرئيسي الذي يطارد سبايك هو فيشيز فولي",
            "سبايك يمتلك ماضياً غامضاً مرتبطاً بتنظيم إجرامي يُسمى الرنة الحمراء",
            "الطاقم يعمل كصيادي مكافآت في أرجاء المجموعة الشمسية",
            "مقدمة الأنمي Tank تُعدّ من أشهر مقدمات الأنمي في التاريخ",
            "الأنمي يدمج أنواعاً موسيقية متعددة كالجاز والبلوز والروك",
            "سبايك يتقن رياضة جيت كون دو للقتال",
            "سفينة الطاقم تُسمى بيبوب وهي اسم الأنمي",
            "الأنمي حصل على العديد من الجوائز المرموقة",
            "نهاية الأنمي تُعدّ من أكثر النهايات مثيرة للجدل والنقاش",
            "جت بلاك كان شرطياً في الماضي قبل أن يصبح صياد مكافآت",
            "كل حلقة في الأنمي تُسمى نوبة مستوحاة من موسيقى الجاز",
            "إيد تمتلك ربوتاً صغيراً اسمه Ai",
            "الأنمي يستلهم روحه من الأفلام الغربية وثقافة الجاز الأمريكية",
            "فيشيز فولي كان شريكاً لسبايك في تنظيم الرنة الحمراء",
            "ذكريات سبايك تظهر عبر خطوط قصصية جانبية تكشف ماضيه",
            "الأنمي ذو حلقات شبه مستقلة تجمعها شخصيات الطاقم الرئيسية",
            "مدينة المريخ تظهر في أحداث الأنمي كمكان رئيسي",
            "صدور الأنمي كان مصحوباً بفيلم سينمائي بعنوان Knockin on Heaven's Door",
            "جت بلاك فقد ذراعه وعوّضها بذراع اصطناعية",
            "فاي فالنتاين تُكشف لاحقاً أنها من مرحلة تجميد مستقبلية",
        ],
        "false_facts": [
            "يصنف الأنمي ضمن فئة الشونين",
            "صدر الأنمي عام 2005",
            "الموسيقى التصويرية للأنمي من تأليف هيروياكي هيدا",
            "شريك سبايك الرئيسي هو فاي فالنتاين",
            "إيد شخصية فتاة مراهقة تقاتل بالسيف",
            "الأنمي مكوّن من 50 حلقة",
            "الشرير الرئيسي الذي يطارد سبايك هو جت بلاك",
            "سبايك ماضيه مرتبط بتنظيم حكومي يُسمى الفرقة الزرقاء",
            "الطاقم يعمل كجنود في الجيش الفضائي",
            "مقدمة الأنمي Tank مجهولة ولا تُعدّ من المشهورات",
            "الأنمي يركز فقط على موسيقى الكلاسيك والأوبرا",
            "سبايك يتقن الكاراتيه التقليدي كأسلوب قتاله",
            "سفينة الطاقم تُسمى الرنة الحمراء",
            "الأنمي لم يحصل على أي جوائز",
            "نهاية الأنمي سعيدة ومُرضية لجميع الشخصيات",
            "جت بلاك كان طاهياً في الماضي قبل أن يصبح صياد مكافآت",
            "كل حلقة في الأنمي تُسمى جولة مستوحاة من الرياضة",
            "إيد تمتلك كلباً صغيراً اسمه Ai",
            "الأنمي يستلهم روحه من الأفلام اليابانية التقليدية",
            "فيشيز فولي كان شقيق سبايك في الماضي",
            "الأنمي ذو خط قصصي واحد مستمر بلا حلقات مستقلة",
            "تدور أحداث الأنمي على سطح الأرض في المدن الكبرى",
            "الأنمي لا يحتوي على أي فيلم سينمائي",
            "فاي فالنتاين تتذكر ماضيها بوضوح تام منذ البداية",
            "جت بلاك يمتلك ذراعين طبيعيتين كاملتين",
            "ذكريات سبايك تظهر في الحلقة الأخيرة فقط",
            "الأنمي من إنتاج شركة مادهاوس",
            "الطاقم يعمل في قاعدة أرضية ثابتة ولا يتنقل",
            "صدر الأنمي عام 2000",
            "مدينة المريخ ليست جزءاً من عالم الأنمي",
        ],
    },
    {
        "title_ar": "ون بانش مان",
        "title_en": "One Punch Man",
        "true_facts": [
            "بطل القصة هو سايتاما الذي يهزم أي خصم بضربة واحدة",
            "الموسم الأول من الأنمي من إنتاج شركة مادهاوس",
            "يصنف الأنمي ضمن فئة السينين",
            "المانغا الأصلية من تأليف ONE",
            "تلميذ سايتاما هو الرجل الآلي جينوس",
            "الأنمي من إخراج شينغو ناتسومي في موسمه الأول",
            "الموسم الثاني من الأنمي من إنتاج شركة J.C.Staff",
            "سايتاما يعاني من الملل وانعدام التحدي بسبب قوته المطلقة",
            "جينوس سايبورغ يعمل بكل جدية ويريد أن يصبح قوياً",
            "رابطة الأبطال تُصنّف الأبطال من C حتى S",
            "سايتاما في رابطة الأبطال يُصنَّف في البداية كبطل الفئة C",
            "المانغا الأصلية رُسمت بأسلوب بسيط من قِبل ONE",
            "الأنمي يسخر من ثيمات أنميات البطولة التقليدية",
            "سايتاما يمارس التدريب اليومي المستمر الذي أدى لفقدان شعره",
            "بطل الفئة S تتامو رينكوتسو يُعدّ من أقوى أبطال الرابطة",
            "الأخطبوط الملك بانغ من أبطال الفئة S ذوي القيمة الأعلى",
            "صدر الأنمي لأول مرة عام 2015",
            "المانغا الرسمية رسمها يوسوكي مورات بناءً على قصة ONE",
            "سايتاما يُصنَّف كبطل الفئة S في الرابطة لاحقاً في القصة",
            "الشرير الرئيسي بور في الموسم الأول آتٍ من الفضاء",
            "جينوس يُصنَّف كبطل الفئة S منذ بداية انضمامه للرابطة",
            "سايتاما يعيش في شقة متواضعة ويهتم بالتخفيضات في السوبرماركت",
            "الأنمي مقتبس من مانغا ويب بدأت عام 2009",
            "تاتسومأكي أو العاصفة هي ساحرة فئة S ذات قوة نفسية هائلة",
            "فلوسوف هو الشرير الأشد خطورة في قصة الوحش الكوني",
            "سايتاما حصل على قوته عبر تدريب مكثف لثلاث سنوات",
            "المدينة Z هي المدينة التي يقطنها سايتاما",
            "جينوس يُحدَّث باستمرار بأجزاء آلية جديدة بعد كل معركة",
            "الأنمي يتناول موضوع البحث عن معنى في حياة بلا تحدٍّ",
            "بانغ أو الصخرة الساكنة يُعلّم سايتاما مبادئ القتال البدوية",
        ],
        "false_facts": [
            "الأنمي من إنتاج شركة Ufotable في جميع مواسمه",
            "يصنف الأنمي ضمن فئة الشونين",
            "تلميذ سايتاما هو الرجل الآلي كيلوا",
            "المانغا من تأليف أكيرا تورياما",
            "سايتاما يحتاج عادةً عشر ضربات لهزيمة خصومه",
            "الموسم الثاني من الأنمي من إنتاج شركة مادهاوس أيضاً",
            "سايتاما يشعور بالإثارة والتحدي في كل معركة",
            "جينوس شخصية إنسانية عادية بدون أي زرعات آلية",
            "رابطة الأبطال تُصنّف الأبطال من 1 حتى 10",
            "سايتاما يُصنَّف في رابطة الأبطال كبطل فئة S منذ البداية",
            "المانغا الأصلية رُسمت بأسلوب احترافي عالي الجودة",
            "الأنمي يُعجب بثيمات البطولة التقليدية ويأخذها بجدية",
            "سايتاما ولد بقوته المطلقة بدون أي تدريب",
            "الموسم الأول صدر عام 2012",
            "المانغا الرسمية رسمها ماساشي كيشيموتو",
            "سايتاما يُصنَّف كبطل فئة A في نهاية القصة",
            "الشرير الرئيسي بور في الموسم الأول آتٍ من تحت الأرض",
            "جينوس يُصنَّف كبطل الفئة C منذ بداية انضمامه",
            "سايتاما يعيش في قصر فاخر ولا يهتم بالمال",
            "الأنمي مقتبس من رواية أدبية يابانية",
            "تاتسومأكي هي بطلة فئة A ذات قوة بدنية",
            "سايتاما حصل على قوته عبر تجربة علمية سرية",
            "المدينة A هي المدينة التي يقطنها سايتاما",
            "جينوس يُصنَّف كبطل فئة C ولا يرتقي طوال القصة",
            "الأنمي يتناول موضوع الرومانسية والعلاقات الاجتماعية",
            "المانغا الأصلية بدأت عام 2015",
            "بانغ يُعلّم سايتاما مبادئ السحر والقوى الخفية",
            "فلوسوف شخصية ثانوية بلا تأثير على القصة",
            "رابطة الأبطال تُصنّف الأبطال من Z حتى A",
            "سايتاما يحمل قلقاً دائماً من الهزيمة في كل معركة",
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

# ── !stop l command ───────────────────────────────────────────────────────────

@bot.command(name="stop")
async def stop_game(ctx, game: str = ""):
    """Stop the currently running !l fact game (admin or game starter only)."""
    if game.lower() != "l":
        return

    if ctx.channel.id not in active_fact_games:
        await ctx.send("⚠️ لا توجد لعبة شغالة الحين.", delete_after=5)
        return

    is_admin   = ctx.author.guild_permissions.administrator
    starter_id = fact_game_starters.get(ctx.channel.id)
    is_starter = ctx.author.id == starter_id

    if not (is_admin or is_starter):
        await ctx.message.add_reaction("<a:Warn3:1474145918423924858>")
        return

    if is_starter and not is_admin:
        stop_msg = (
            "- ** تم ايقاف اللعبة ** <a:fr9_upred7:1474448514464485577>\n"
            f"-# بواسطه {ctx.author.mention} <a:fr9_upred8:1474448436010029186>\n"
            "-# لأنه منشئ اللعبة <a:fr9_upred9:1474149181953151157>"
        )
    else:
        stop_msg = (
            "- ** تم ايقاف اللعبة ** <a:fr9_upred7:1474448514464485577>\n"
            f"-# بواسطه {ctx.author.mention} <a:fr9_upred8:1474448436010029186>\n"
            "-# لأنه ادمنستريتر <a:fr9_upred9:1474149181953151157>"
        )

    await ctx.send(stop_msg)

    task = fact_game_tasks.get(ctx.channel.id)
    if task and not task.done():
        task.cancel()


@bot.command(name="l")
async def fact_game(ctx):
    """Fact-guess party game: spot the one false statement about a popular anime."""
    if ctx.channel.id != 1515816969738387626:
        return
    if ctx.channel.id in active_fact_games:
        await ctx.send("⚠️ في لعبة شغالة الحين. انتظر!", delete_after=5)
        return

    active_fact_games.add(ctx.channel.id)
    fact_game_starters[ctx.channel.id] = ctx.author.id

    async def _game_body():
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
                         "أرسل 1 أو 2 أو 3 أو 4 خلال 20 ثانية!"
                )
                await ctx.send(embed=round_embed)

                # ── Collect answers for 20 seconds ────────────────────────────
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
                await asyncio.sleep(20.0)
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

                # ── Round result embed ─────────────────────────────────────────
                result_embed = discord.Embed(
                    title=f"✅ انتهت الجولة {round_num}!",
                    description=(
                        f"**الإجابة الصحيحة:** رقم {false_pos}\n"
                        f"> _{ordered[false_pos - 1]}_\n\n"
                        f"✅ **جابوا صح:** {correct_names}"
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
                buf   = build_fact_game_stats_image(rows, f"Round Stats {round_num}/{ROUNDS}")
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

        except asyncio.CancelledError:
            pass   # game was stopped via !stop l — stop message already sent
        finally:
            active_fact_games.discard(ctx.channel.id)
            fact_game_starters.pop(ctx.channel.id, None)
            fact_game_tasks.pop(ctx.channel.id, None)

    task = asyncio.create_task(_game_body())
    fact_game_tasks[ctx.channel.id] = task
    try:
        await task
    except (asyncio.CancelledError, Exception):
        pass


# --- Start ---
keep_alive()

import time as _time

_RETRY_DELAYS = [30, 60, 120, 300]  # seconds between retries
_attempt = 0
while True:
    try:
        bot.run(TOKEN)
        break  # clean exit
    except discord.errors.HTTPException as e:
        if e.status == 429:
            delay = _RETRY_DELAYS[min(_attempt, len(_RETRY_DELAYS) - 1)]
            print(f"[Rate limited by Discord] Retrying in {delay}s... (attempt {_attempt + 1})")
            _time.sleep(delay)
            _attempt += 1
        else:
            raise
