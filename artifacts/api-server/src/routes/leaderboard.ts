import { Router } from "express";
import Database from "better-sqlite3";
import path from "path";
import { fileURLToPath } from "url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const DB_PATH = path.resolve(__dirname, "../../../discord-bot/watchlists.db");

function getDb() {
  return new Database(DB_PATH, { readonly: true });
}

const router = Router();

router.get("/leaderboard/anime", (req, res) => {
  const limit = Math.min(Number(req.query["limit"] ?? 10), 50);
  let db: InstanceType<typeof Database> | null = null;
  try {
    db = getDb();
    const rows = db
      .prepare(
        `SELECT user_id, user_wins, bot_wins FROM game_scores
         WHERE user_wins > 0 OR bot_wins > 0
         ORDER BY user_wins DESC LIMIT ?`
      )
      .all(limit) as { user_id: number; user_wins: number; bot_wins: number }[];

    const entries = rows.map((r, i) => {
      const total = r.user_wins + r.bot_wins;
      const winRate = total > 0 ? r.user_wins / total : 0;
      return {
        userId: String(r.user_id),
        rank: i + 1,
        wins: r.user_wins,
        losses: r.bot_wins,
        total,
        winRate: Math.round(winRate * 1000) / 1000,
      };
    });

    res.json(entries);
  } catch (err) {
    req.log.error({ err }, "Failed to query anime leaderboard");
    res.json([]);
  } finally {
    db?.close();
  }
});

router.get("/leaderboard/number", (req, res) => {
  const limit = Math.min(Number(req.query["limit"] ?? 10), 50);
  let db: InstanceType<typeof Database> | null = null;
  try {
    db = getDb();
    const rows = db
      .prepare(
        `SELECT user_id, user_wins, bot_wins FROM num_game_scores
         WHERE user_wins > 0 OR bot_wins > 0
         ORDER BY user_wins DESC LIMIT ?`
      )
      .all(limit) as { user_id: number; user_wins: number; bot_wins: number }[];

    const entries = rows.map((r, i) => {
      const total = r.user_wins + r.bot_wins;
      const winRate = total > 0 ? r.user_wins / total : 0;
      return {
        userId: String(r.user_id),
        rank: i + 1,
        wins: r.user_wins,
        losses: r.bot_wins,
        total,
        winRate: Math.round(winRate * 1000) / 1000,
      };
    });

    res.json(entries);
  } catch (err) {
    req.log.error({ err }, "Failed to query number leaderboard");
    res.json([]);
  } finally {
    db?.close();
  }
});

router.get("/stats/summary", (req, res) => {
  let db: InstanceType<typeof Database> | null = null;
  try {
    db = getDb();

    const animeStats = db
      .prepare("SELECT COUNT(*) as players, SUM(user_wins + bot_wins) as games FROM game_scores WHERE user_wins > 0 OR bot_wins > 0")
      .get() as { players: number; games: number };

    const numStats = db
      .prepare("SELECT COUNT(*) as players, SUM(user_wins + bot_wins) as games FROM num_game_scores WHERE user_wins > 0 OR bot_wins > 0")
      .get() as { players: number; games: number };

    const topAnime = db
      .prepare("SELECT user_id FROM game_scores ORDER BY user_wins DESC LIMIT 1")
      .get() as { user_id: number } | undefined;

    const topNumber = db
      .prepare("SELECT user_id FROM num_game_scores ORDER BY user_wins DESC LIMIT 1")
      .get() as { user_id: number } | undefined;

    res.json({
      totalAnimePlayers: animeStats?.players ?? 0,
      totalNumberPlayers: numStats?.players ?? 0,
      totalAnimeGames: animeStats?.games ?? 0,
      totalNumberGames: numStats?.games ?? 0,
      topAnimePlayer: topAnime ? String(topAnime.user_id) : null,
      topNumberPlayer: topNumber ? String(topNumber.user_id) : null,
    });
  } catch (err) {
    req.log.error({ err }, "Failed to query stats summary");
    res.json({
      totalAnimePlayers: 0,
      totalNumberPlayers: 0,
      totalAnimeGames: 0,
      totalNumberGames: 0,
      topAnimePlayer: null,
      topNumberPlayer: null,
    });
  } finally {
    db?.close();
  }
});

export default router;
