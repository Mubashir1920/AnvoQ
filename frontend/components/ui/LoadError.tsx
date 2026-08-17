import { Button } from "./Button";
import { Card } from "./Card";

export function LoadError({ message, onRetry }: { message: string; onRetry: () => void }) {
  return (
    <Card className="flex items-center justify-between gap-4 p-6">
      <p className="text-sm text-wine">{message}</p>
      <Button variant="secondary" onClick={onRetry}>
        Retry
      </Button>
    </Card>
  );
}

/** Compact variant for narrow spaces (sidebars, inline rows). */
export function LoadErrorInline({ message, onRetry }: { message: string; onRetry: () => void }) {
  return (
    <div className="flex items-center justify-between gap-2 px-2 py-2">
      <p className="truncate text-xs text-wine">{message}</p>
      <button
        type="button"
        onClick={onRetry}
        className="shrink-0 text-xs text-text-muted underline underline-offset-2 hover:text-wine"
      >
        Retry
      </button>
    </div>
  );
}
