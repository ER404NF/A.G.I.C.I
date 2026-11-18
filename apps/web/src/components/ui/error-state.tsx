import type { JSX, ReactNode } from 'react'

// M2.58: an error state names what failed and offers a way forward. Never a
// raw stack trace or a secret.
export interface ErrorStateProps {
  title: string
  description?: string | undefined
  action?: ReactNode
}

export function ErrorState({ title, description, action }: ErrorStateProps): JSX.Element {
  return (
    <div
      role="alert"
      className="mx-auto flex max-w-md flex-col items-center gap-3 rounded-tp-lg border border-tp-line bg-tp-panel p-6 text-center"
    >
      <h2 className="text-xl font-semibold text-tp-text">{title}</h2>
      {description && <p className="text-tp-text-2">{description}</p>}
      {action}
    </div>
  )
}
