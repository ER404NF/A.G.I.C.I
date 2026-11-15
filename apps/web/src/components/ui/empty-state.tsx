import type { JSX, ReactNode } from 'react'

// M2.57 empty-state contract.
export interface EmptyStateProps {
  icon?: ReactNode
  title: string
  description?: string
  primaryAction?: ReactNode
  secondaryAction?: ReactNode
}

export function EmptyState({
  icon,
  title,
  description,
  primaryAction,
  secondaryAction,
}: EmptyStateProps): JSX.Element {
  return (
    <div className="mx-auto flex max-w-lg flex-col items-center gap-3 py-12 text-center">
      {icon && <div className="text-tp-muted">{icon}</div>}
      <h2 className="text-xl font-semibold text-tp-text">{title}</h2>
      {description && <p className="text-tp-text-2">{description}</p>}
      {(primaryAction || secondaryAction) && (
        <div className="mt-2 flex flex-wrap justify-center gap-3">
          {primaryAction}
          {secondaryAction}
        </div>
      )}
    </div>
  )
}
