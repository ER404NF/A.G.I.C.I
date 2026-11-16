// M2.17: the product name is not locked by the spec — configurable at build
// time. `VITE_*` values are client-exposed: never put a secret in one (M2.98).
export const PRODUCT_NAME: string = import.meta.env.VITE_PRODUCT_NAME ?? 'Trading Research'
