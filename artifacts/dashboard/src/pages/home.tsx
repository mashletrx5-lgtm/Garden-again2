import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { StatsOverview } from "@/components/StatsOverview";
import { LeaderboardTable } from "@/components/LeaderboardTable";

export default function Home() {
  return (
    <div className="max-w-5xl mx-auto animate-in fade-in duration-500">
      <div className="mb-8">
        <h1 className="text-4xl md:text-5xl font-extrabold font-display tracking-wider mb-2 text-transparent bg-clip-text bg-gradient-to-r from-primary via-white to-secondary">
          GLOBAL LEADERBOARD
        </h1>
        <p className="text-muted-foreground font-display tracking-widest text-sm">
          TOP PLAYERS ACROSS ALL GARDEN MINIGAMES
        </p>
      </div>

      <StatsOverview />

      <Tabs defaultValue="anime" className="w-full">
        <div className="flex flex-col md:flex-row md:items-center justify-between gap-4 mb-6">
          <TabsList className="bg-card border border-border/50 h-14 p-1.5 w-full md:w-auto grid grid-cols-2">
            <TabsTrigger value="anime" className="data-[state=active]:text-primary">ANIME GUESSER</TabsTrigger>
            <TabsTrigger value="number" className="data-[state=active]:text-secondary">NUMBER GAME</TabsTrigger>
          </TabsList>

          <div className="text-xs font-display text-muted-foreground tracking-widest flex items-center gap-2 self-end md:self-auto">
            <span className="w-2 h-2 rounded-full bg-emerald-500 animate-pulse" />
            LIVE UPDATES
          </div>
        </div>

        <TabsContent value="anime">
          <LeaderboardTable type="anime" />
        </TabsContent>
        <TabsContent value="number">
          <LeaderboardTable type="number" />
        </TabsContent>
      </Tabs>
    </div>
  );
}
