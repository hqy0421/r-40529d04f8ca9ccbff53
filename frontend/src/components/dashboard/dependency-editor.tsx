"use client";

import { useState } from "react";
import { Info, Workflow } from "lucide-react";
import { api } from "@/lib/api";
import { useAsync } from "@/hooks/use-async";
import type { Monitor } from "@/lib/types";
import { ErrorNote, Spinner } from "@/components/ui";

/**
 * Necessary upstream monitors. While any selected upstream is DOWN this
 * monitor's correlated failures are shown as "affected" and do not page on
 * their own. The server rejects unknown / cross-account ids and cycles; the
 * checkbox state is derived from the saved monitor so a rejected edit simply
 * snaps back after the parent reloads.
 */
export function DependencyEditor({
  monitor,
  onSaved,
}: {
  monitor: Monitor;
  onSaved: () => void;
}) {
  const candidates = useAsync(() => api.monitors(), `dependency-candidates`);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const selected = new Set<number>(monitor.upstream_ids ?? monitor.dependency_ids ?? []);
  const options = (candidates.data ?? []).filter((item) => item.id !== monitor.id);
  const downUpstreams = monitor.upstream_detail?.filter((item) => item.status === "down") ?? [];

  const toggle = async (upstreamId: number, nextChecked: boolean) => {
    const next = nextChecked
      ? [...selected, upstreamId]
      : [...selected].filter((id) => id !== upstreamId);
    setSaving(true);
    setError(null);
    try {
      await api.updateMonitor(monitor.id, { upstream_ids: next });
      onSaved();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      // Re-fetch the truth: a rejected cycle/unknown target kept the old set.
      onSaved();
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="space-y-3">
      <p className="flex items-start gap-2 text-xs leading-relaxed text-[var(--color-ink-muted)]">
        <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[var(--color-ink-subtle)]" aria-hidden />
        Choose monitors whose outage explains this service&apos;s failures. Dependencies stay
        inside this account and may not form a loop.
      </p>

      {downUpstreams.length > 0 ? (
        <p
          className="flex items-center gap-2 rounded-lg border px-3 py-2 text-xs font-medium"
          style={{
            color: "var(--color-affected)",
            borderColor: "color-mix(in srgb, var(--color-affected) 35%, transparent)",
            backgroundColor: "color-mix(in srgb, var(--color-affected) 10%, transparent)",
          }}
        >
          <Workflow className="h-4 w-4 shrink-0" aria-hidden />
          Down now: {downUpstreams.map((u) => u.name).join(", ")} — new failures are marked
          affected and won&apos;t page independently.
        </p>
      ) : null}

      {error ? <ErrorNote message={error} /> : null}

      {candidates.loading && !candidates.data ? (
        <Spinner />
      ) : options.length === 0 ? (
        <p className="text-xs text-[var(--color-ink-subtle)]">
          No other monitors in this account yet.
        </p>
      ) : (
        <ul className="grid gap-1.5 sm:grid-cols-2">
          {options.map((item) => {
            const checked = selected.has(item.id);
            const isDown = item.status === "down";
            return (
              <li key={item.id}>
                <label
                  className="flex cursor-pointer items-center gap-2.5 rounded-lg border border-[var(--color-border)] bg-[var(--color-canvas)] px-3 py-2 text-xs transition-colors hover:border-[var(--color-border-strong)] has-[:disabled]:cursor-wait has-[:disabled]:opacity-60"
                >
                  <input
                    type="checkbox"
                    className="h-3.5 w-3.5 accent-[var(--color-accent)]"
                    checked={checked}
                    disabled={saving}
                    onChange={(event) => void toggle(item.id, event.target.checked)}
                  />
                  <span className="min-w-0 flex-1 truncate font-medium">{item.name}</span>
                  <span
                    className="h-2 w-2 shrink-0 rounded-full"
                    style={{
                      backgroundColor: isDown
                        ? "var(--color-down)"
                        : item.status === "affected"
                          ? "var(--color-affected)"
                          : item.status === "operational"
                            ? "var(--color-up)"
                            : "var(--color-paused)",
                    }}
                    title={item.status}
                    aria-hidden
                  />
                </label>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
