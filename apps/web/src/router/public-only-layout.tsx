import type { JSX } from 'react'
import { Outlet } from 'react-router'

// M2.7: wraps /login. The public-only loader has already redirected an
// authenticated visitor to /app; this layout only supplies the page frame.
export function PublicOnlyLayout(): JSX.Element {
  return <Outlet />
}
