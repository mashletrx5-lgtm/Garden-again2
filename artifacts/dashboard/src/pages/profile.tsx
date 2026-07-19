import { useGetAuthMe, useGetMyStats } from "@workspace/api-client-react";
import { Redirect } from "wouter";
import { Progress } from "@/components/ui/progress";
import { Target, Hash, Swords } from "lucide-react";

export default function Profile() {
  const { data: user, isLoading: authLoading } = useGetAuthMe({ query: { retry: false } });

  const { data: stats, isLoading: statsLoading } = useGetMyStats({
    query: { enabled: !!user },
  });

  if (authLoading || statsLoading) {
    return (
      <div className="max-w-4xl mx-auto flex flex-col gap-6 animate-pulse">
        <div className="h-32 bg-card rounded-lg border border-border/50" />
        <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
          <div className="h-64 bg-card rounded-lg border border-border/50" />
          <div className="h-64 bg-card rounded-lg border border-border/50" />
        </div>
      </div>
    );
  }

  if (!user) {
    return <Redirect to="/" />;
  }

  return (
    <div className="max-w-4xl mx-auto animate-in fade-in duration-500">
      <div className="bg-card/30 border border-border/50 rounded-xl p-8 mb-8 relative overflow-hidden">
        <div className="absolute top-0 left-0 w-full h-1 bg-gradient-to-r from-primary to-secondary" />
        <div className="flex flex-col md:flex-row items-center gap-6">
          <div className="w-24 h-24 rounded-full border-2 border-primary/50 bg-background flex items-center justify-center overflow-hidden shadow-[0_0_30px_rgba(200,60,240,0.2)]">
            {user.avatar ? (
              <img
                src={`https://cdn.discordapp.com/avatars/${user.id}/${user.avatar}.png`}
                alt={user.username}
                className="w-full h-full object-cover"
              />
            ) : (
              <span className="text-3xl font-display font-bold text-primary">
                {user.username.charAt(0).toUpperCase()}
              </span>
            )}
          </div>
          <div className="text-center md:text-left">
            <h1 className="text-3xl font-bold font-display text-white">
              {user.globalName || user.username}
            </h1>
            <p className="text-muted-foreground font-mono text-sm mt-1">USER-#{user.id.slice(-4)}</p>
          </div>
        </div>
      </div>

      <h2 className="text-2xl font-display font-bold tracking-widest mb-6 flex items-center gap-2">
        <Target className="w-6 h-6 text-primary" />
        COMBAT RECORD
      </h2>

      <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
        {/* Anime Stats */}
        <div className="bg-card/40 border border-border/50 rounded-xl p-6 relative group hover:border-primary/50 transition-all">
          <div className="absolute inset-0 bg-gradient-to-br from-primary/5 to-transparent opacity-0 group-hover:opacity-100 transition-opacity rounded-xl pointer-events-none" />

          <div className="flex items-center justify-between mb-8">
            <h3 className="font-display text-xl font-bold tracking-widest text-primary flex items-center gap-2">
              <Swords className="w-5 h-5" />
              ANIME GUESSER
            </h3>
            {stats?.anime.rank && (
              <div className="px-3 py-1 bg-primary/10 border border-primary/30 rounded text-primary font-display font-bold text-sm tracking-widest">
                RANK #{stats.anime.rank}
              </div>
            )}
          </div>

          {!stats?.anime.hasPlayed ? (
            <div className="py-12 text-center text-muted-foreground font-display tracking-widest text-sm">
              NO MATCHES PLAYED YET
            </div>
          ) : (
            <div className="space-y-6">
              <div className="grid grid-cols-3 gap-4">
                <div className="flex flex-col items-center p-3 bg-background/50 rounded border border-border/50">
                  <span className="text-muted-foreground text-xs font-bold mb-1">WINS</span>
                  <span className="text-2xl font-display font-bold text-emerald-400">{stats.anime.wins}</span>
                </div>
                <div className="flex flex-col items-center p-3 bg-background/50 rounded border border-border/50">
                  <span className="text-muted-foreground text-xs font-bold mb-1">LOSSES</span>
                  <span className="text-2xl font-display font-bold text-destructive">{stats.anime.losses}</span>
                </div>
                <div className="flex flex-col items-center p-3 bg-background/50 rounded border border-border/50">
                  <span className="text-muted-foreground text-xs font-bold mb-1">TOTAL</span>
                  <span className="text-2xl font-display font-bold text-white">{stats.anime.total}</span>
                </div>
              </div>

              <div>
                <div className="flex justify-between text-sm font-bold mb-2">
                  <span className="text-muted-foreground">WIN RATE</span>
                  <span className="text-primary">{Math.round(stats.anime.winRate * 100)}%</span>
                </div>
                <Progress value={stats.anime.winRate * 100} className="h-2" />
              </div>
            </div>
          )}
        </div>

        {/* Number Game Stats */}
        <div className="bg-card/40 border border-border/50 rounded-xl p-6 relative group hover:border-secondary/50 transition-all">
          <div className="absolute inset-0 bg-gradient-to-br from-secondary/5 to-transparent opacity-0 group-hover:opacity-100 transition-opacity rounded-xl pointer-events-none" />

          <div className="flex items-center justify-between mb-8">
            <h3 className="font-display text-xl font-bold tracking-widest text-secondary flex items-center gap-2">
              <Hash className="w-5 h-5" />
              NUMBER GAME
            </h3>
            {stats?.number.rank && (
              <div className="px-3 py-1 bg-secondary/10 border border-secondary/30 rounded text-secondary font-display font-bold text-sm tracking-widest">
                RANK #{stats.number.rank}
              </div>
            )}
          </div>

          {!stats?.number.hasPlayed ? (
            <div className="py-12 text-center text-muted-foreground font-display tracking-widest text-sm">
              NO MATCHES PLAYED YET
            </div>
          ) : (
            <div className="space-y-6">
              <div className="grid grid-cols-3 gap-4">
                <div className="flex flex-col items-center p-3 bg-background/50 rounded border border-border/50">
                  <span className="text-muted-foreground text-xs font-bold mb-1">WINS</span>
                  <span className="text-2xl font-display font-bold text-emerald-400">{stats.number.wins}</span>
                </div>
                <div className="flex flex-col items-center p-3 bg-background/50 rounded border border-border/50">
                  <span className="text-muted-foreground text-xs font-bold mb-1">LOSSES</span>
                  <span className="text-2xl font-display font-bold text-destructive">{stats.number.losses}</span>
                </div>
                <div className="flex flex-col items-center p-3 bg-background/50 rounded border border-border/50">
                  <span className="text-muted-foreground text-xs font-bold mb-1">TOTAL</span>
                  <span className="text-2xl font-display font-bold text-white">{stats.number.total}</span>
                </div>
              </div>

              <div>
                <div className="flex justify-between text-sm font-bold mb-2">
                  <span className="text-muted-foreground">WIN RATE</span>
                  <span className="text-secondary">{Math.round(stats.number.winRate * 100)}%</span>
                </div>
                <Progress value={stats.number.winRate * 100} className="h-2" />
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
