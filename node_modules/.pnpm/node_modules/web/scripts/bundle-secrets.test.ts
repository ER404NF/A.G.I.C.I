import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, describe, expect, it } from 'vitest'
import { PATTERNS, listFiles, scanDirectory, scanText } from './bundle-secrets.ts'

// Every secret-like string here is made up for the test; none of them is a real credential.
const SHOULD_MATCH: [string, string][] = [
  ['secret setting name ALPACA_API_SECRET_KEY', 'const k = "ALPACA_API_SECRET_KEY"'],
  ['secret setting name FRED_API_KEY', 'process.env.FRED_API_KEY'],
  ['secret setting name NVIDIA_API_KEY', 'x=NVIDIA_API_KEY;'],
  ['secret setting name POSTGRES_PASSWORD', 'POSTGRES_PASSWORD_FILE'],
  ['secret setting name SESSION_PEPPER', '{SESSION_PEPPER:1}'],
  ['Alpaca key header', 'headers:{"APCA-API-KEY-ID":a}'],
  ['bearer token', 'Authorization: `Bearer abcdefghijklmnop1234`'],
  ['api key in a query string', 'fetch("https://x.example/q?apikey=abcd1234efgh")'],
  ['private key block', '-----BEGIN RSA PRIVATE KEY-----'],
  ['JSON web token', 'eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdefghijklmnop'],
  ['AWS access key id', 'AKIAABCDEFGHIJKLMNOP'],
  ['secret-key style token', 'sk-abcdefghijklmnopqrstuvwx'],
  ['Alpaca key id shape', 'PKABCDEFGHIJ1234567A'],
  ['literal password assignment', 'password: "hunter2hunter2"'],
]

const HARMLESS = [
  'mask-type:luminance',
  'Authorization',
  'the word Bearer alone',
  'const apiKeyField = "api_key"',
  'password: string',
  'type="password"',
  'sk-short',
  '/api/v1/auth/login',
  'process.env.NODE_ENV',
  'VITE_PRODUCT_NAME',
]

describe('credential patterns (05-B16)', () => {
  it.each(SHOULD_MATCH)('finds %s', (name, text) => {
    expect(scanText(text).map((hit) => hit.pattern)).toContain(name)
  })

  it('has a case for every pattern it carries', () => {
    const covered = new Set(SHOULD_MATCH.map(([name]) => name.replace(/ [A-Z_]+$/, '')))
    for (const pattern of PATTERNS) {
      expect(
        [...covered].some((name) => pattern.name.startsWith(name)),
        pattern.name,
      ).toBe(true)
    }
  })

  it.each(HARMLESS)('leaves %s alone', (text) => {
    expect(scanText(text)).toEqual([])
  })

  it('never repeats a whole secret in what it reports', () => {
    const [hit] = scanText('token=abcdefghijklmnopqrstuvwxyz0123456789'.replace('token', '?token'))
    expect(hit?.excerpt.length).toBeLessThanOrEqual(9)
  })

  it('reports every pattern that matches, once each', () => {
    const hits = scanText('FRED_API_KEY FRED_API_KEY AKIAABCDEFGHIJKLMNOP')
    expect(hits.map((h) => h.pattern)).toEqual([
      'secret setting name FRED_API_KEY',
      'AWS access key id',
      'Alpaca key id shape', // an AWS id also has the shape of an Alpaca id
    ])
  })
})

describe('scanning a folder', () => {
  const made: string[] = []
  afterEach(() => {
    for (const dir of made.splice(0)) rmSync(dir, { recursive: true, force: true })
  })
  const folder = (files: Record<string, string>): string => {
    const dir = mkdtempSync(join(tmpdir(), 'bundle-'))
    made.push(dir)
    for (const [name, content] of Object.entries(files)) {
      const path = join(dir, name)
      mkdirSync(join(path, '..'), { recursive: true })
      writeFileSync(path, content)
    }
    return dir
  }

  it('reads nested text files and skips binaries', () => {
    const dir = folder({
      'index.html': '<html></html>',
      'assets/app.js': 'console.log(1)',
      'assets/deep/chunk.js.map': '{}',
      'assets/logo.png': 'not text',
    })
    expect(
      listFiles(dir)
        .map((f) => f.slice(dir.length + 1).replace(/\\/g, '/'))
        .sort(),
    ).toEqual(['assets/app.js', 'assets/deep/chunk.js.map', 'index.html'])
  })

  it('a clean bundle has no hits', () => {
    const dir = folder({ 'assets/app.js': 'fetch("/api/v1/meta")' })
    expect(scanDirectory(dir)).toEqual({ files: 1, hits: [] })
  })

  it('names the file and the pattern when a bundle leaks one', () => {
    const dir = folder({
      'assets/ok.js': 'a()',
      'assets/bad.js': 'const key = "ALPACA_API_KEY_ID"',
    })
    const result = scanDirectory(dir)
    expect(result.files).toBe(2)
    expect(result.hits).toHaveLength(1)
    expect(result.hits[0]?.file.replace(/\\/g, '/')).toMatch(/assets\/bad\.js$/)
    expect(result.hits[0]?.pattern).toBe('secret setting name ALPACA_API_KEY_ID')
  })

  it('an empty folder scans no files, which the command line treats as a failure', () => {
    expect(scanDirectory(folder({}))).toEqual({ files: 0, hits: [] })
  })
})
