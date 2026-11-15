import type { InputHTMLAttributes, JSX, Ref } from 'react'

// M2.88: one shared Input. It never intercepts paste or composition events
// (M2.11, M2.102) — it is a plain native input with consistent styling.
export interface InputProps extends InputHTMLAttributes<HTMLInputElement> {
  invalid?: boolean
  ref?: Ref<HTMLInputElement>
}

export function Input({ invalid = false, className = '', ...rest }: InputProps): JSX.Element {
  return (
    <input
      aria-invalid={invalid ? true : undefined}
      className={`min-h-[var(--control-height-lg)] w-full rounded-tp-md border bg-tp-panel px-3 text-base text-tp-text placeholder:text-tp-muted ${
        invalid ? 'border-tp-danger' : 'border-tp-line-strong'
      } ${className}`}
      {...rest}
    />
  )
}
