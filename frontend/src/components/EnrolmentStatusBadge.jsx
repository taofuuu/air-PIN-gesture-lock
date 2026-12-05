import { CheckCircle2, Clock, ShieldOff } from "lucide-react";

/**
 * Displays a user's secret gesture enrolment and lock-rebuild sync status
 * (replaces the legacy "Saved (not yet synced to lock)" badges from #49).
 */
export default function EnrolmentStatusBadge({ enrolled, lockRebuilt, compact = false }) {
  if (!enrolled) {
    return (
      <span
        className="inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-medium"
        style={{
          backgroundColor: "var(--surface-2)",
          color: "var(--text-muted)",
          border: "1px solid var(--border)",
        }}
      >
        <ShieldOff className="h-3.5 w-3.5 shrink-0" />
        Not enrolled
      </span>
    );
  }

  if (lockRebuilt) {
    return (
      <span
        className="inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-medium"
        style={{
          backgroundColor: "var(--success-soft)",
          color: "var(--success)",
        }}
      >
        <CheckCircle2 className="h-3.5 w-3.5 shrink-0" />
        {compact ? "Synced to lock" : "Enrolled · Synced to lock"}
      </span>
    );
  }

  return (
    <span
      className="inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-medium"
      style={{
        backgroundColor: "var(--warn-soft)",
        color: "var(--warn)",
      }}
    >
      <Clock className="h-3.5 w-3.5 shrink-0" />
      {compact ? "Awaiting rebuild" : "Enrolled · Awaiting lock rebuild"}
    </span>
  );
}
