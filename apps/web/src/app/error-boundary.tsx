import { Component, type ErrorInfo, type ReactNode } from 'react'
import { Button } from '../components/ui/button'

interface Props {
  children: ReactNode
}

interface State {
  error: Error | null
}

// M1.12.7's `AppErrorBoundary`. A plain class-based boundary — React
// has no hook-based error boundary API, and M1.12.3 forbids adding a
// library for something this small ("do not add ... unless required
// by M1 UI").
export class AppErrorBoundary extends Component<Props, State> {
  state: State = { error: null }

  static getDerivedStateFromError(error: Error): State {
    return { error }
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    // M1.17: never a raw stack trace shown to the user (below); still
    // fine to log one for developers.
    console.error('AppErrorBoundary caught an error:', error, info.componentStack)
  }

  render(): ReactNode {
    if (this.state.error) {
      return (
        <div
          role="alert"
          className="flex min-h-full flex-col items-center justify-center gap-4 px-4 py-10 text-center"
        >
          <h1 className="text-2xl font-semibold text-tp-text">Something went wrong</h1>
          <p className="text-tp-text-2">
            An unexpected error occurred. Please reload the page. Your saved data is not affected.
          </p>
          <Button variant="primary" onClick={() => window.location.reload()}>
            Reload
          </Button>
        </div>
      )
    }
    return this.props.children
  }
}
