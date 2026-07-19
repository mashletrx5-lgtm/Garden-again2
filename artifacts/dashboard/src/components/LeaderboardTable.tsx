import { useState } from "react";
import { useGetAnimeLeaderboard, useGetNumberLeaderboard } from "@workspace/api-client-react";
import { Progress } from "@/components/ui/progress";
import { Button } from "@/components/ui/button";
import { Trophy, Medal, ChevronDown } from "lucide-react";

export function LeaderboardTable({ type }: { type: 'anime' | 'number' }) {
  const [limit, setLimit] = useState(10);

  const { data: animeEntries, isLoading: animeLoading } = useGetAnimeLeaderboard(
    { limit },
    { query: { refetchInterval: 30000, enabled: type === 'anime' } }
  );

  const { data: numberEntries, isLoading: numberLoading } = useGetNumberLeaderboard(
    { limit },
    { query: { refetchInterval: 30000, enabled: type === 'number' } }
  );

  const entries = type === 'anime' ? animeEntries : numberEntries;
  const isLoading = type === 'anime' ? animeLoading : numberLoading;

  const accentColor = type === 'anime' ? 'text-primary' : 'text-secondary';
  const progressColor = type === 'anime' ? 'bg-primary' : 'bg-secondary';

  if (isLoading && !entries) {
    return (
      <div className="space-y-2 mt-4">
        {[...Array(5)].map((_, i) => (
          <div key={i} className="h-16 bg-card border border-border/50 rounded-md animate-pulse" />
        ))}
      </div>
    );
  }

  if (!entries || entries.length === 0) {
    return (
      <div className="py-12 text-center border border-border/50 rounded-lg bg-card/30 mt-4 flex flex-col items-center justify-center gap-3">
        <Trophy className="w-12 h-12 text-muted-foreground/30" />
        <p className="text-muted-foreground font-display tracking-widest">NO DATA AVAILABLE YET</p>
      </div>
    );
  }

  const getRankBadge = (rank: number) => {
    switch (rank) {
      case 1:
        return (
          <div className="w-8 h-8 rounded-full bg-amber-400/20 border border-amber-400 flex items-center justify-center shadow-[0_0_10px_rgba(251,191,36,0.3)]">
            <Trophy className="w-4 h-4 text-amber-400" />
          </div>
        );
      case 2:
        return (
          <div className="w-8 h-8 rounded-full bg-slate-300/20 border border-slate-300 flex items-center justify-center">
            <Medal className="w-4 h-4 text-slate-300" />
          </div>
        );
      case 3:
        return (
          <div className="w-8 h-8 rounded-full bg-amber-700/20 border border-amber-700 flex items-center justify-center">
            <Medal className="w-4 h-4 text-amber-700" />
          </div>
        );
      default:
        return (
          <div className="w-8 h-8 rounded-full bg-muted border border-border flex items-center justify-center font-display font-bold text-muted-foreground text-sm">
            {rank}
          </div>
        );
    }
  };

  return (
    <div className="mt-4 flex flex-col gap-2">
      <div className="grid grid-cols-12 gap-4 px-6 py-3 text-xs font-display font-bold tracking-widest text-muted-foreground uppercase bg-card/80 border border-border/50 rounded-md">
        <div className="col-span-2 md:col-span-1 text-center">RANK</div>
        <div className="col-span-4 md:col-span-4">PLAYER</div>
        <div className="col-span-6 md:col-span-7 grid grid-cols-3 gap-4 text-right md:text-left">
          <div className="text-center">WINS</div>
          <div className="text-center">LOSSES</div>
          <div className="text-center md:text-left hidden md:block">WIN RATE</div>
        </div>
      </div>

      <div className="flex flex-col gap-2">
        {entries.map((entry, idx) => (
          <div
            key={entry.userId}
            className="grid grid-cols-12 gap-4 px-6 py-4 items-center bg-card/40 border border-border/50 rounded-md hover:bg-card/80 hover:border-border transition-colors group animate-in fade-in slide-in-from-bottom-2"
            style={{ animationDelay: `${idx * 50}ms`, animationFillMode: 'both' }}
          >
            <div className="col-span-2 md:col-span-1 flex justify-center">
              {getRankBadge(entry.rank)}
            </div>

            <div className="col-span-4 md:col-span-4 flex flex-col">
              <span className={`font-display font-bold tracking-widest ${accentColor} text-sm`}>
                PLAYER
              </span>
              <span className="font-mono text-xs text-muted-foreground truncate">
                #{entry.userId.slice(-6)}
              </span>
            </div>

            <div className="col-span-6 md:col-span-7 grid grid-cols-3 gap-4 items-center">
              <div className="text-center">
                <span className="font-display font-bold text-emerald-400">{entry.wins}</span>
              </div>
              <div className="text-center">
                <span className="font-display font-bold text-destructive">{entry.losses}</span>
              </div>
              <div className="hidden md:flex flex-col gap-1">
                <div className="flex justify-between text-xs font-bold mb-1">
                  <span className={accentColor}>{Math.round(entry.winRate * 100)}%</span>
                </div>
                <Progress value={entry.winRate * 100} className={`h-1.5 [&>div]:${progressColor}`} />
              </div>
            </div>
          </div>
        ))}
      </div>

      {entries.length >= limit && (
        <Button
          variant="ghost"
          className="mt-2 w-full border border-border/50 text-muted-foreground hover:text-foreground font-display tracking-widest"
          onClick={() => setLimit(l => l + 10)}
        >
          <ChevronDown className="w-4 h-4 mr-2" />
          LOAD MORE
        </Button>
      )}
    </div>
  );
}
