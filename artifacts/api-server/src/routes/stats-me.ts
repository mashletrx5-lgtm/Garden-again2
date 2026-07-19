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

router.get("/stats/me", (req, res) => {
  if (!req.session.user) {
    res.status(401).json({ error: "Not authenticated" });
    return;
  }

  const userId = BigInt(req.session.user.id);
  let db: InstanceType<typeof Database> | null = null;

  try {
    db = getDb();

    function getGameStats(table: string) {
      const row = db!
        .prepare(`SELECT user_wins, bot_wins FROM ${table} WHERE user_id = ?`)
        .get(userId) as { user_wins: number; bot_wins: number } | undefined;

      const wins = row?.user_wins ?? 0;
      const losses = row?.bot_wins ?? 0;
      const total = wins + losses;
      const winRate = total > 0 ? Math.round((wins / total) * 1000) / 1000 : 0;

      const rankRow = row
        ? (db!
            .prepare(
              `SELECT COUNT(*) as r FROM ${table}
               WHERE user_wins > ? OR (user_wins = ? AND user_id < ?)`,
            )
            .get(wins, wins, userId) as { r: number })
        : null;

      const rank = rankRow ? rankRow.r + 1 : null;

      return { wins, losses, total, winRate, rank, hasPlayed: total > 0 };
    }

    res.json({
      anime: getGameStats("game_scores"),
      number: getGameStats("num_game_scores"),
    });
  } catch (err) {
    req.log.error({ err }, "Failed to query personal stats");
    res.status(500).json({ error: "Failed to load stats" });
  } finally {
    db?.close();
  }
});

export default router;
