import { useId, type JSX, type ReactNode } from 'react'

export function Panel({ title, children }: { title: string; children: ReactNode }): JSX.Element {
  const id = useId()
  return (
    <section
      aria-labelledby={id}
      className="flex flex-col gap-3 rounded-tp-lg border border-tp-line bg-tp-panel p-4"
    >
      <h2 id={id} className="text-lg font-semibold text-tp-text">
        {title}
      </h2>
      {children}
    </section>
  )
}

export const SELECT =
  'min-h-[var(--control-height-md)] rounded-tp-md border border-tp-line-strong bg-tp-panel px-3 text-sm text-tp-text'

export function Problem({ text }: { text: string | null }): JSX.Element | null {
  return text ? (
    <p role="alert" className="text-sm text-tp-danger">
      {text}
    </p>
  ) : null
}
