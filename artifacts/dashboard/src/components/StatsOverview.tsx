import { useGetStatsSummary } from "@workspace/api-client-react";
import { Users, Gamepad2, Trophy } from "lucide-react";

export function StatsOverview() {
  const { data: stats, isLoading } = useGetStatsSummary({ query: { refetchInterval: 30000 } });

  if (isLoading || !stats) {
    return (
      <div className="grid grid-cols-1 md:grid-cols-3 gap-4 mb-8">
        {[1, 2, 3].map(i => (
          <div key={i} className="h-28 rounded-lg bg-card border border-border/50 animate-pulse" />
        ))}
      </div>
    );
  }

  return (
    <div className="grid grid-cols-1 md:grid-cols-3 gap-4 mb-8">
      <div className="bg-card/50 backdrop-blur-sm border border-border/50 rounded-lg p-6 relative overflow-hidden group hover:border-primary/50 transition-colors">
        <div className="absolute top-0 right-0 w-32 h-32 bg-primary/5 rounded-full blur-3xl -mr-16 -mt-16 group-hover:bg-primary/10 transition-colors" />
        <div className="flex items-center justify-between relative z-10">
          <div>
            <p className="text-muted-foreground font-display tracking-wider text-sm mb-1">TOTAL PLAYERS</p>
            <p className="text-4xl font-bold font-display text-white">
              {(stats.totalAnimePlayers + stats.totalNumberPlayers).toLocaleString()}
            </p>
          </div>
          <div className="w-12 h-12 rounded-full bg-primary/10 flex items-center justify-center border border-primary/20">
            <Users className="w-6 h-6 text-primary" />
          </div>
        </div>
      </div>

      <div className="bg-card/50 backdrop-blur-sm border border-border/50 rounded-lg p-6 relative overflow-hidden group hover:border-secondary/50 transition-colors">
        <div className="absolute top-0 right-0 w-32 h-32 bg-secondary/5 rounded-full blur-3xl -mr-16 -mt-16 group-hover:bg-secondary/10 transition-colors" />
        <div className="flex items-center justify-between relative z-10">
          <div>
            <p className="text-muted-foreground font-display tracking-wider text-sm mb-1">GAMES PLAYED</p>
            <p className="text-4xl font-bold font-display text-white">
              {(stats.totalAnimeGames + stats.totalNumberGames).toLocaleString()}
            </p>
          </div>
          <div className="w-12 h-12 rounded-full bg-secondary/10 flex items-center justify-center border border-secondary/20">
            <Gamepad2 className="w-6 h-6 text-secondary" />
          </div>
        </div>
      </div>

      <div className="bg-card/50 backdrop-blur-sm border border-border/50 rounded-lg p-6 relative overflow-hidden group hover:border-amber-500/50 transition-colors">
        <div className="absolute top-0 right-0 w-32 h-32 bg-amber-500/5 rounded-full blur-3xl -mr-16 -mt-16 group-hover:bg-amber-500/10 transition-colors" />
        <div className="flex items-center justify-between relative z-10">
          <div>
            <p className="text-muted-foreground font-display tracking-wider text-sm mb-1">TOP KINGS</p>
            <div className="flex flex-col gap-1 mt-1">
              <div className="flex items-center gap-2">
                <span className="text-xs px-1.5 py-0.5 rounded bg-primary/20 text-primary font-bold">ANIME</span>
                <span className="text-sm font-bold text-white truncate max-w-[100px]">
                  #{stats.topAnimePlayer?.slice(-4) || '---'}
                </span>
              </div>
              <div className="flex items-center gap-2">
                <span className="text-xs px-1.5 py-0.5 rounded bg-secondary/20 text-secondary font-bold">NUMBER</span>
                <span className="text-sm font-bold text-white truncate max-w-[100px]">
                  #{stats.topNumberPlayer?.slice(-4) || '---'}
                </span>
              </div>
            </div>
          </div>
          <div className="w-12 h-12 rounded-full bg-amber-500/10 flex items-center justify-center border border-amber-500/20">
            <Trophy className="w-6 h-6 text-amber-500" />
          </div>
        </div>
      </div>
    </div>
  );
}
