import { Component, type ErrorInfo, type ReactNode } from 'react'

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
        <div role="alert">
          <h1>Something went wrong</h1>
          <p>An unexpected error occurred. Please reload the page.</p>
        </div>
      )
    }
    return this.props.children
  }
}
