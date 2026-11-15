import { useEffect } from 'react'
import { PRODUCT_NAME } from '../lib/product'

// M2.73: "<Page> — <Product>".
export function pageTitle(page: string): string {
  return `${page} — ${PRODUCT_NAME}`
}

export function usePageTitle(page: string): void {
  useEffect(() => {
    document.title = pageTitle(page)
  }, [page])
}
