import { Download, Upload } from 'lucide-react'
import { useState, type ChangeEvent, type JSX } from 'react'
import { Button } from '../../components/ui/button'
import { useToast } from '../../components/ui/toast'
import {
  fetchExport,
  mutationMessage,
  runImport,
  type ImportListReport,
  type ImportReport,
} from '../../services/watchlists.service'
import { useQueryClient } from '@tanstack/react-query'
import { queryKeys } from '../../api/query-keys'

export const MAX_IMPORT_BYTES = 5 * 1024 * 1024

function downloadBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename
  document.body.append(anchor)
  anchor.click()
  anchor.remove()
  URL.revokeObjectURL(url)
}

// Export + import (M3.12.9). The import is always CHECKED first: nothing is written until
// the person has seen which rows would be added, which are already there, and which could
// not be matched. Unmatched and ambiguous rows are listed, never silently dropped.
export function ImportExport(): JSX.Element {
  const toast = useToast()
  const queryClient = useQueryClient()
  const [message, setMessage] = useState<string | null>(null)
  const [file, setFile] = useState<{ name: string; content: string; kind: 'json' | 'csv' } | null>(
    null,
  )
  const [report, setReport] = useState<ImportReport | null>(null)
  const [busy, setBusy] = useState(false)

  async function exportAs(format: 'json' | 'csv'): Promise<void> {
    setMessage(null)
    try {
      downloadBlob(await fetchExport(format), `watchlists.${format}`)
    } catch (error) {
      setMessage(mutationMessage(error))
    }
  }

  async function choose(event: ChangeEvent<HTMLInputElement>): Promise<void> {
    setMessage(null)
    setReport(null)
    setFile(null)
    const picked = event.target.files?.[0]
    if (!picked) return
    if (picked.size > MAX_IMPORT_BYTES) {
      setMessage('That file is larger than 5 MB.')
      return
    }
    const isCsv = picked.name.toLowerCase().endsWith('.csv') || picked.type === 'text/csv'
    setFile({ name: picked.name, content: await picked.text(), kind: isCsv ? 'csv' : 'json' })
  }

  async function check(): Promise<void> {
    if (!file) return
    setBusy(true)
    setMessage(null)
    try {
      setReport(await runImport(file.content, file.kind, true))
    } catch (error) {
      setReport(null)
      setMessage(mutationMessage(error))
    } finally {
      setBusy(false)
    }
  }

  async function apply(): Promise<void> {
    if (!file) return
    setBusy(true)
    setMessage(null)
    try {
      const applied = await runImport(file.content, file.kind, false)
      setReport(applied)
      await queryClient.invalidateQueries({ queryKey: queryKeys.watchlists })
      await queryClient.invalidateQueries({ queryKey: queryKeys.homeSavedSummary })
      toast.notify(`Imported ${applied.totals.would_add} instruments`)
      setFile(null)
    } catch (error) {
      setMessage(mutationMessage(error))
    } finally {
      setBusy(false)
    }
  }

  return (
    <section
      aria-labelledby="import-export-heading"
      className="rounded-tp-lg border border-tp-line bg-tp-panel p-4"
    >
      <h2 id="import-export-heading" className="text-lg font-semibold text-tp-text">
        Import and export
      </h2>
      <p className="mt-1 text-sm text-tp-text-2">
        Export keeps each instrument&rsquo;s identity (not just its ticker) so a list can be
        restored later. Imports are checked first; nothing changes until you confirm.
      </p>

      <div className="mt-3 flex flex-wrap gap-2">
        <Button onClick={() => void exportAs('json')}>
          <Download aria-hidden="true" className="h-4 w-4" /> Export JSON
        </Button>
        <Button onClick={() => void exportAs('csv')}>
          <Download aria-hidden="true" className="h-4 w-4" /> Export CSV
        </Button>
      </div>

      <div className="mt-4 flex flex-col gap-2">
        <label htmlFor="watchlist-import-file" className="text-sm font-semibold text-tp-text">
          Import a watchlist file (.json or .csv)
        </label>
        <input
          id="watchlist-import-file"
          type="file"
          accept=".json,.csv,application/json,text/csv"
          onChange={(event) => void choose(event)}
          className="text-sm text-tp-text-2"
        />
        <div className="flex flex-wrap gap-2">
          <Button disabled={!file || busy} onClick={() => void check()}>
            <Upload aria-hidden="true" className="h-4 w-4" /> Check file
          </Button>
          <Button
            variant="primary"
            disabled={!file || busy || !report || !report.dry_run || report.totals.would_add === 0}
            onClick={() => void apply()}
          >
            {report?.dry_run ? `Import ${report.totals.would_add} instruments` : 'Import'}
          </Button>
        </div>
      </div>

      {message && (
        <p role="alert" className="mt-3 text-sm text-tp-danger">
          {message}
        </p>
      )}
      {report && <ReportView report={report} />}
    </section>
  )
}

function Rows({
  title,
  rows,
}: {
  title: string
  rows: { row: number; symbol: string | null; reason?: string | null }[]
}): JSX.Element | null {
  if (rows.length === 0) return null
  return (
    <details className="mt-1">
      <summary className="cursor-pointer text-sm text-tp-text">
        {title} ({rows.length})
      </summary>
      <ul className="ml-4 mt-1 list-disc text-sm text-tp-text-2">
        {rows.map((row) => (
          <li key={row.row}>
            row {row.row}: <span className="tp-data">{row.symbol ?? 'unknown'}</span>
            {row.reason ? ` — ${row.reason}` : ''}
          </li>
        ))}
      </ul>
    </details>
  )
}

function ReportView({ report }: { report: ImportReport }): JSX.Element {
  const t = report.totals
  return (
    <div role="status" className="mt-4 rounded-tp-md border border-tp-line p-3">
      <h3 className="text-base font-semibold text-tp-text">
        {report.dry_run ? 'Check result (nothing has been changed)' : 'Import finished'}
      </h3>
      <p className="mt-1 text-sm text-tp-text-2">
        {t.would_create} new {t.would_create === 1 ? 'list' : 'lists'} · {t.would_add}{' '}
        {report.dry_run ? 'to add' : 'added'} · {t.already_present} already present · {t.ambiguous}{' '}
        ambiguous · {t.unresolved} not found
      </p>
      {report.watchlists.map((list) => (
        <ListReport key={list.name} list={list} />
      ))}
      {(t.ambiguous > 0 || t.unresolved > 0) && (
        <p className="mt-2 text-xs text-tp-muted">
          Rows that could not be matched are never guessed from a company name. Add a market code or
          an identifier to the file and check again.
        </p>
      )}
    </div>
  )
}

function ListReport({ list }: { list: ImportListReport }): JSX.Element {
  return (
    <div className="mt-2">
      <p className="tp-wrap text-sm font-semibold text-tp-text">
        {list.name}
        {list.would_create ? ' (new list)' : ''}
      </p>
      {list.error && <p className="text-sm text-tp-danger">{list.error}</p>}
      <Rows title="Will be added" rows={list.would_add} />
      <Rows title="Already present" rows={list.already_present} />
      <Rows title="Ambiguous" rows={list.ambiguous} />
      <Rows title="Not found" rows={list.unresolved} />
    </div>
  )
}
