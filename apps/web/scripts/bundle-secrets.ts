// M5.239 item 190 (05-B16): no provider credential reaches the browser. After `pnpm build`, this reads
// every file of the production bundle and fails when one contains the NAME of a server-side secret
// or the SHAPE of a credential. Run it with `pnpm check:bundle` (Node runs this file directly).
import { readdirSync, readFileSync, statSync } from 'node:fs'
import { join } from 'node:path'
import { pathToFileURL } from 'node:url'

export interface Pattern {
  name: string
  // a pattern that is allowed to match inside a longer, harmless word is listed with its exceptions
  regex: RegExp
}

// Names of the server-side settings that hold secrets (from `.env.example`): the browser must never
// know them, not even as a string in a message.
const SECRET_NAMES = [
  'ALPACA_API_KEY_ID',
  'ALPACA_API_SECRET_KEY',
  'FRED_API_KEY',
  'TWELVE_DATA_API_KEY',
  'BLS_REGISTRATION_KEY',
  'BEA_API_KEY',
  'EIA_API_KEY',
  'MKK_API_KEY',
  'NVIDIA_API_KEY',
  'POSTGRES_PASSWORD',
  'SESSION_PEPPER',
  'CSRF_SECRET',
]

export const PATTERNS: readonly Pattern[] = [
  ...SECRET_NAMES.map((name) => ({ name: `secret setting name ${name}`, regex: new RegExp(name) })),
  { name: 'Alpaca key header', regex: /APCA-API-(KEY-ID|SECRET-KEY)/i },
  { name: 'bearer token', regex: /Bearer\s+[A-Za-z0-9._~+/-]{16,}/ },
  {
    name: 'api key in a query string',
    regex: /[?&](api[_-]?key|apikey|token|secret)=[A-Za-z0-9._~-]{8,}/i,
  },
  { name: 'private key block', regex: /-----BEGIN [A-Z ]*PRIVATE KEY-----/ },
  {
    name: 'JSON web token',
    regex: /\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}/,
  },
  { name: 'AWS access key id', regex: /\bAKIA[0-9A-Z]{16}\b/ },
  { name: 'secret-key style token', regex: /\bsk-[A-Za-z0-9]{20,}/ },
  { name: 'Alpaca key id shape', regex: /\b(PK|AK)[A-Z0-9]{18}\b/ },
  { name: 'literal password assignment', regex: /\bpassword["']?\s*[:=]\s*["'][^"'\s]{8,}["']/i },
]

export interface Hit {
  pattern: string
  excerpt: string
}

export function scanText(text: string, patterns: readonly Pattern[] = PATTERNS): Hit[] {
  const hits: Hit[] = []
  for (const pattern of patterns) {
    const match = pattern.regex.exec(text)
    if (match !== null) {
      // the excerpt never repeats a whole secret-shaped value: eight characters are enough to find it
      hits.push({ pattern: pattern.name, excerpt: match[0].slice(0, 8) + '…' })
    }
  }
  return hits
}

export interface FileHit extends Hit {
  file: string
}

const TEXT_FILE = /\.(js|mjs|cjs|css|html|json|map|txt|svg|webmanifest)$/i

export function listFiles(directory: string): string[] {
  const files: string[] = []
  for (const entry of readdirSync(directory)) {
    const path = join(directory, entry)
    if (statSync(path).isDirectory()) files.push(...listFiles(path))
    else if (TEXT_FILE.test(entry)) files.push(path)
  }
  return files
}

export function scanDirectory(directory: string): { files: number; hits: FileHit[] } {
  const files = listFiles(directory)
  const hits: FileHit[] = []
  for (const file of files) {
    for (const hit of scanText(readFileSync(file, 'utf8'))) hits.push({ file, ...hit })
  }
  return { files: files.length, hits }
}

function main(): number {
  const directory = process.argv[2] ?? 'dist'
  let result: { files: number; hits: FileHit[] }
  try {
    result = scanDirectory(directory)
  } catch {
    console.error(`cannot read ${directory}: build first (pnpm build)`)
    return 2
  }
  if (result.files === 0) {
    console.error(`no files found in ${directory}: nothing was scanned`)
    return 2
  }
  for (const hit of result.hits) console.error(`${hit.file}: ${hit.pattern} (${hit.excerpt})`)
  console.log(
    `scanned ${result.files} files against ${PATTERNS.length} credential patterns: ${result.hits.length} hits`,
  )
  return result.hits.length === 0 ? 0 : 1
}

if (process.argv[1] !== undefined && import.meta.url === pathToFileURL(process.argv[1]).href) {
  process.exitCode = main()
}
