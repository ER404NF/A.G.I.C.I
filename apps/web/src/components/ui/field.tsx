import type { JSX, ReactNode } from 'react'

// A labelled form field: visible <label> (never placeholder-only), optional
// description/error wired with aria-describedby by the caller via `describedBy`.
export interface FieldProps {
  id: string
  label: string
  children: ReactNode
  hint?: string | undefined
  error?: string | undefined
}

export function Field({ id, label, children, hint, error }: FieldProps): JSX.Element {
  return (
    <div className="flex flex-col gap-1.5">
      <label htmlFor={id} className="text-sm font-semibold text-tp-text">
        {label}
      </label>
      {children}
      {hint && (
        <p id={`${id}-hint`} className="text-xs text-tp-muted">
          {hint}
        </p>
      )}
      {error && (
        <p id={`${id}-error`} className="text-sm text-tp-danger">
          {error}
        </p>
      )}
    </div>
  )
}
