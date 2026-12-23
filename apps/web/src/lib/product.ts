// M2.17: the product name can be replaced at build time. `VITE_*` values are client-exposed: never
// put a secret in one (M2.98).
export const PRODUCT_NAME: string = import.meta.env.VITE_PRODUCT_NAME ?? 'A.G.I.C.I.'

// The public repository: source, issues, releases and licence texts.
export const REPOSITORY_URL = 'https://github.com/ER404NF/A.G.I.C.I'
export const ISSUES_URL = `${REPOSITORY_URL}/issues`
export const RELEASES_URL = `${REPOSITORY_URL}/releases`
