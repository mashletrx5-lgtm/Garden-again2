import { Link, useLocation } from "wouter";
import { useGetAuthMe, usePostAuthLogout, getGetAuthMeQueryKey } from "@workspace/api-client-react";
import { Button, buttonVariants } from "@/components/ui/button";
import { useQueryClient } from "@tanstack/react-query";
import { Gamepad2, LogOut, User as UserIcon, LogIn } from "lucide-react";
import { cn } from "@/lib/utils";

export function Shell({ children }: { children: React.ReactNode }) {
  const [location] = useLocation();
  const { data: user, isLoading } = useGetAuthMe({ query: { retry: false } });
  const logout = usePostAuthLogout();
  const queryClient = useQueryClient();

  const handleLogout = () => {
    logout.mutate(undefined, {
      onSuccess: () => {
        queryClient.invalidateQueries({ queryKey: getGetAuthMeQueryKey() });
      },
    });
  };

  return (
    <div className="min-h-screen bg-background text-foreground selection:bg-primary/30 flex flex-col">
      <header className="sticky top-0 z-50 w-full border-b border-border/50 bg-background/80 backdrop-blur supports-[backdrop-filter]:bg-background/60">
        <div className="container mx-auto px-4 h-16 flex items-center justify-between">
          <Link href="/" className="flex items-center gap-2 group">
            <div className="w-8 h-8 rounded bg-primary/10 border border-primary/30 flex items-center justify-center group-hover:shadow-[0_0_15px_rgba(200,60,240,0.5)] transition-shadow">
              <Gamepad2 className="w-5 h-5 text-primary" />
            </div>
            <span className="font-display font-bold text-xl tracking-widest text-transparent bg-clip-text bg-gradient-to-r from-primary to-secondary">
              GARDEN
            </span>
          </Link>

          <div className="flex items-center gap-4">
            {!isLoading && (
              user ? (
                <div className="flex items-center gap-4">
                  <Link
                    href="/me"
                    className={cn(buttonVariants({ variant: location === "/me" ? "secondary" : "ghost", size: "sm" }), "gap-2")}
                  >
                    <UserIcon className="w-4 h-4" />
                    <span className="hidden sm:inline font-bold font-display tracking-widest">
                      {user.globalName || user.username}
                    </span>
                  </Link>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={handleLogout}
                    className="border-border hover:bg-destructive/10 hover:text-destructive hover:border-destructive/30"
                  >
                    <LogOut className="w-4 h-4" />
                  </Button>
                </div>
              ) : (
                <Button asChild className="gap-2">
                  <a href="/api/auth/discord">
                    <LogIn className="w-4 h-4" />
                    LOGIN VIA DISCORD
                  </a>
                </Button>
              )
            )}
          </div>
        </div>
      </header>

      <main className="flex-1 container mx-auto px-4 py-8">
        {children}
      </main>

      <footer className="border-t border-border/50 py-6 mt-auto">
        <div className="container mx-auto px-4 text-center text-muted-foreground text-sm font-display tracking-widest">
          GARDEN DISCORD BOT &copy; {new Date().getFullYear()} // ARABIC ANIME COMMUNITY
        </div>
      </footer>
    </div>
  );
}
