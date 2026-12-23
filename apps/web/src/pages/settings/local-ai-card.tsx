import type { JSX } from 'react'
import { Button } from '../../components/ui/button'
import { Skeleton } from '../../components/ui/skeleton'
import {
  useDownloadModel,
  useLocalAi,
  type LocalAi,
  type LocalAiModel,
} from '../../services/local-ai.service'

const FIT: Record<LocalAiModel['fit'], string> = {
  fast: 'Fits well',
  slow: 'Fits, but slow',
  too_big: 'Too big',
  no_disk: 'Not enough disk space',
}

function gb(value: number | null | undefined): string {
  return value == null ? 'Not found' : `${value} GB`
}

function graphics(hardware: LocalAi['hardware']): string {
  if (hardware.unified_memory) return 'Shared with the processor'
  if (hardware.vram_gb == null) return 'No supported graphics card found'
  return `${gb(hardware.vram_gb)} · ${hardware.gpu_name ?? 'graphics card'}`
}

function Fact({ label, value }: { label: string; value: string }): JSX.Element {
  return (
    <div className="rounded-tp-md border border-tp-line p-3">
      <dt className="text-xs text-tp-muted">{label}</dt>
      <dd className="text-sm font-semibold text-tp-text">{value}</dd>
    </div>
  )
}

function Download({ model, data }: { model: LocalAiModel; data: LocalAi }): JSX.Element {
  const download = useDownloadModel()
  const pull = data.pulls.find((p) => p.tag === model.tag)
  const busy = data.pulls.some((p) => !p.done)
  if (model.installed)
    return <span className="text-sm font-semibold text-tp-accent">Installed</span>
  if (pull && !pull.done) {
    return (
      <div className="flex min-w-40 flex-col gap-1">
        <progress
          aria-label={`Downloading ${model.name}`}
          max={100}
          value={pull.percent ?? undefined}
          className="w-full"
        />
        <span className="text-xs text-tp-muted">
          {pull.percent == null ? pull.status : `${pull.percent}%`}
        </span>
      </div>
    )
  }
  return (
    <div className="flex flex-col items-end gap-1">
      <Button
        variant={model.recommended ? 'primary' : 'secondary'}
        disabled={
          !data.ollama_running || busy || model.fit === 'too_big' || model.fit === 'no_disk'
        }
        onClick={() => download.mutate(model.tag)}
      >
        Download
      </Button>
      {pull?.error && <span className="text-xs text-tp-text-2">{pull.error}</span>}
      {download.isError && <span className="text-xs text-tp-text-2">{download.error.message}</span>}
    </div>
  )
}

function Model({ model, data }: { model: LocalAiModel; data: LocalAi }): JSX.Element {
  return (
    <li className="flex flex-wrap items-center justify-between gap-3 rounded-tp-md border border-tp-line p-3">
      <div className="min-w-0 flex-1">
        <p className="text-sm font-semibold text-tp-text">
          {model.name} <span className="font-normal text-tp-muted">· {model.download_gb} GB</span>
        </p>
        <p className="text-sm text-tp-text-2">{model.summary}</p>
        <p className="text-xs text-tp-muted">
          {FIT[model.fit]}. {model.reason}
        </p>
      </div>
      <Download model={model} data={data} />
    </li>
  )
}

export function LocalAiCard(): JSX.Element {
  const local = useLocalAi()
  if (local.isPending) return <Skeleton className="h-32" />
  if (local.isError) {
    return (
      <p className="rounded-tp-lg border border-tp-line p-4 text-sm text-tp-text-2">
        Could not read this computer.{' '}
        <Button onClick={() => void local.refetch()}>Try again</Button>
      </p>
    )
  }
  const data = local.data
  const { hardware, capacity } = data
  const recommended = data.models.find((m) => m.recommended)
  const others = data.models.filter((m) => !m.recommended)
  return (
    <section
      aria-labelledby="local-ai-heading"
      className="flex flex-col gap-3 rounded-tp-lg border border-tp-line bg-tp-panel p-4"
    >
      <h2 id="local-ai-heading" className="font-semibold text-tp-text">
        Your computer
      </h2>
      <dl className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
        <Fact label="Memory (RAM)" value={gb(hardware.ram_gb)} />
        <Fact label="Graphics memory" value={graphics(hardware)} />
        <Fact
          label="Processor"
          value={`${hardware.cpu_cores ?? '?'} cores · ${hardware.cpu_name ?? 'unknown'}`}
        />
        <Fact label="Free disk space" value={gb(hardware.disk_free_gb)} />
      </dl>
      <p className="text-sm text-tp-text-2">
        The app recommends a local AI model for this computer and can download it. Nothing in this
        version uses the model yet: the research assistant works through NVIDIA with your own key.
        You can prepare up to {capacity.traders} AI trader{capacity.traders === 1 ? '' : 's'} (based
        on its {capacity.basis}).
      </p>
      {!data.ollama_running && (
        <p className="rounded-tp-md border border-tp-line p-3 text-sm text-tp-text">
          Ollama is not running. Install it from{' '}
          <a
            href="https://ollama.com/download"
            target="_blank"
            rel="noopener noreferrer"
            className="text-tp-accent underline"
          >
            ollama.com/download
          </a>{' '}
          and start it, then check again. Downloads stay off until then.
        </p>
      )}
      <h3 className="text-sm font-semibold text-tp-text">Recommended AI model</h3>
      {recommended ? (
        <ul className="flex flex-col gap-2">
          <Model model={recommended} data={data} />
        </ul>
      ) : (
        <p className="text-sm text-tp-text-2">
          No model on the list fits this computer well. The smallest ones may still run slowly.
        </p>
      )}
      <details>
        <summary className="tp-target cursor-pointer text-sm font-semibold text-tp-text">
          Other models
        </summary>
        <ul className="mt-2 flex flex-col gap-2">
          {others.map((model) => (
            <Model key={model.tag} model={model} data={data} />
          ))}
        </ul>
      </details>
    </section>
  )
}
