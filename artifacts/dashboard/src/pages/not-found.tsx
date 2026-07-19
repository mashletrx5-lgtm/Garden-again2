import { Link } from "wouter";
import { Button } from "@/components/ui/button";
import { FileQuestion } from "lucide-react";

export default function NotFound() {
  return (
    <div className="flex flex-col items-center justify-center min-h-[60vh] text-center px-4 animate-in fade-in zoom-in duration-500">
      <div className="w-24 h-24 rounded-full bg-destructive/10 border border-destructive/30 flex items-center justify-center mb-6 shadow-[0_0_30px_rgba(255,59,48,0.2)]">
        <FileQuestion className="w-12 h-12 text-destructive" />
      </div>
      <h1 className="text-4xl md:text-5xl font-display font-bold text-white mb-4 tracking-widest">
        SYSTEM ERROR 404
      </h1>
      <p className="text-muted-foreground font-display tracking-widest mb-8 max-w-md">
        THE REQUESTED SECTOR COULD NOT BE LOCATED IN THE GARDEN DATABASE.
      </p>
      <Button asChild variant="secondary" size="lg">
        <Link href="/">RETURN TO BASE</Link>
      </Button>
    </div>
  );
}
