// ISO dates ("2026-03-31") are calendar dates, not instants: they are shown as written and are
// never passed through `new Date`, which would shift them by the viewer's time zone.
export function formatDate(iso: string | null): string {
  return iso ?? '—'
}

// An instant, in UTC, to the second: the exact moment matters for point-in-time work.
export function formatInstant(iso: string | null): string {
  if (!iso) return '—'
  const moment = new Date(iso)
  if (Number.isNaN(moment.getTime())) return iso
  return `${moment.toISOString().slice(0, 19).replace('T', ' ')} UTC`
}

// A span of seconds in the unit a reader thinks in: "42 s", "3.1 min", "2.4 h", "3.2 days".
export function formatSeconds(seconds: number): string {
  if (seconds < 0.95) return `${seconds.toFixed(1)} s`
  if (seconds < 90) return `${Math.round(seconds)} s`
  if (seconds < 90 * 60) return `${(seconds / 60).toFixed(1)} min`
  if (seconds < 48 * 3600) return `${(seconds / 3600).toFixed(1)} h`
  return `${(seconds / 86400).toFixed(1)} days`
}
