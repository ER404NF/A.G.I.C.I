import { cleanup, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { isNewerVersion, LATEST_RELEASE_URL } from '../../api/github-releases'
import { json } from '../../test/mock-api'
import { renderPage } from '../../test/render-page'
import { fetchMock } from '../../test/setup'
import { AboutPage } from './about-page'

const INFO = { app: 'x', version: '0.1.0', environment: 'production', api_version: 'v1' }

function open(github: () => Promise<Response>, setupItems: object[] = []) {
  const asked: { url: string; init: RequestInit | undefined }[] = []
  fetchMock.mockImplementation((input: Request | string, init?: RequestInit) => {
    const url = typeof input === 'string' ? input : input.url
    if (new URL(url, 'http://localhost').pathname === '/api/v1/system/info') {
      return Promise.resolve(json(200, INFO))
    }
    if (new URL(url, 'http://localhost').pathname === '/api/v1/setup') {
      return Promise.resolve(json(200, { needs_action: 0, items: setupItems }))
    }
    asked.push({ url, init })
    return github()
  })
  renderPage(<AboutPage />)
  return asked
}

describe('About', () => {
  it('credits Bitstamp only when the server uses it', async () => {
    const fail = () => Promise.reject(new Error('not expected'))
    const item = { id: 'crypto', title: 'Crypto (Bitstamp public data)', state: 'READY' }
    open(fail, [item])
    expect(await screen.findByRole('link', { name: 'Bitstamp' })).toBeTruthy()
    cleanup()
    open(fail, [{ ...item, title: 'Crypto prices', state: 'NOT_BUILT' }])
    expect(await screen.findByText('0.1.0 (beta)')).toBeTruthy()
    expect(document.body.textContent).not.toMatch(/bitstamp|crypto/i)
  })

  it('shows version, licence, privacy, the disclaimer and the links', async () => {
    const asked = open(() => Promise.reject(new Error('not expected')))
    expect(await screen.findByText('0.1.0 (beta)')).toBeTruthy()
    const text = document.body.textContent
    expect(text).toContain('Apache License 2.0')
    expect(text).toContain('no telemetry')
    expect(text).toContain('Nothing here is financial advice')
    expect(text).toContain('The AI can be wrong')
    expect(screen.getByRole('link', { name: 'Website and source code' }).getAttribute('href')).toBe(
      'https://github.com/ER404NF/A.G.I.C.I',
    )
    expect(screen.getByRole('link', { name: 'Report a problem' }).getAttribute('href')).toBe(
      'https://github.com/ER404NF/A.G.I.C.I/issues',
    )
    expect(asked).toEqual([]) // nothing leaves the computer by opening the page
  })

  it.each([
    ['a newer release', () => json(200, { tag_name: 'v0.2.0' }), /Version 0\.2\.0 is available/],
    ['the same release', () => json(200, { tag_name: 'v0.1.0' }), /newest version/],
    ['no release yet', () => json(404, {}), /No finished release is listed yet/],
    ['a refusal', () => json(403, {}), /check did not work/],
    ['an unreadable answer', () => json(200, { tag_name: 'nightly' }), /check did not work/],
  ])('asks GitHub once, on a click: %s', async (_name, answer, text) => {
    const asked = open(() => Promise.resolve(answer()))
    const button = await screen.findByRole('button', { name: 'Check for updates' })
    await screen.findByText('0.1.0 (beta)')
    await userEvent.setup().click(button)
    expect(await screen.findByText(text)).toBeTruthy()
    expect(asked.map((a) => a.url)).toEqual([LATEST_RELEASE_URL])
    expect(asked[0]?.init?.credentials).toBe('omit')
    expect(asked[0]?.init?.referrerPolicy).toBe('no-referrer')
  })

  it('says when GitHub cannot be reached', async () => {
    open(() => Promise.reject(new TypeError('offline')))
    await screen.findByText('0.1.0 (beta)')
    await userEvent.setup().click(screen.getByRole('button', { name: 'Check for updates' }))
    expect(await screen.findByText(/check did not work/)).toBeTruthy()
  })

  it('compares versions as numbers', () => {
    expect(isNewerVersion('v0.10.0', '0.9.9')).toBe(true)
    expect(isNewerVersion('0.1.0', '0.1.0')).toBe(false)
    expect(isNewerVersion('0.0.9', '0.1.0')).toBe(false)
    expect(isNewerVersion('latest', '0.1.0')).toBeNull()
  })
})
