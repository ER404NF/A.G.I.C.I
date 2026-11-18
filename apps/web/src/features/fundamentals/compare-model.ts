import type { FilingSummary } from '../../services/fundamentals.service'

function baseForm(form: string): string {
  return form.endsWith('/A') ? form.slice(0, -2) : form
}

// The pair the Compare tab starts with: the newest filing against the next older one of the same
// form (an amendment counts as its base form), or against the next older of any form when there is
// none. Filings arrive newest first.
export function defaultPair(filings: FilingSummary[]): [string | null, string | null] {
  const [newest] = filings
  if (!newest) return [null, null]
  const older = filings.slice(1)
  const sameForm = older.find((f) => baseForm(f.form_type) === baseForm(newest.form_type))
  return [newest.filing_id, (sameForm ?? older[0])?.filing_id ?? null]
}
