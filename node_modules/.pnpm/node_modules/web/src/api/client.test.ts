import { afterEach, describe, expect, it } from 'vitest'
import { normalizeApiError, requestContextMiddleware } from './client'

describe('normalizeApiError', () => {
  it('extracts code/message/requestId/details from a real M1.17 envelope', () => {
    const result = normalizeApiError({
      error: {
        code: 'AUTH_INVALID_CREDENTIALS',
        message: 'Invalid credentials',
        request_id: 'req-123',
        details: { field: 'password' },
      },
    })
    expect(result).toEqual({
      code: 'AUTH_INVALID_CREDENTIALS',
      message: 'Invalid credentials',
      requestId: 'req-123',
      details: { field: 'password' },
    })
  })

  it('defaults missing fields rather than throwing', () => {
    const result = normalizeApiError({ error: {} })
    expect(result.code).toBe('UNKNOWN')
    expect(result.message).toBe('An unexpected error occurred.')
    expect(result.requestId).toBeNull()
    expect(result.details).toBeNull()
  })

  it('defaults entirely for a non-envelope-shaped input', () => {
    const result = normalizeApiError('not an envelope at all')
    expect(result.code).toBe('UNKNOWN')
    expect(result.requestId).toBeNull()
  })

  it('defaults for null/undefined input', () => {
    expect(normalizeApiError(null).code).toBe('UNKNOWN')
    expect(normalizeApiError(undefined).code).toBe('UNKNOWN')
  })
})

describe('requestContextMiddleware', () => {
  afterEach(() => {
    // jsdom doesn't clear cookies between tests automatically.
    document.cookie = 'trading_csrf=; expires=Thu, 01 Jan 1970 00:00:00 GMT'
  })

  it('adds a generated X-Request-ID when the request has none', async () => {
    const request = new Request('http://localhost/api/v1/health', {
      method: 'GET',
    })
    const result = await requestContextMiddleware.onRequest?.({
      request,
      schemaPath: '/health',
      params: {},
      options: {} as never,
      id: '1',
    })
    const outgoing = (result ?? request) as Request
    expect(outgoing.headers.get('X-Request-ID')).toMatch(
      /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/,
    )
  })

  it('never overwrites an already-present X-Request-ID', async () => {
    const request = new Request('http://localhost/api/v1/health', {
      method: 'GET',
      headers: { 'X-Request-ID': 'caller-supplied-id' },
    })
    const result = await requestContextMiddleware.onRequest?.({
      request,
      schemaPath: '/health',
      params: {},
      options: {} as never,
      id: '1',
    })
    const outgoing = (result ?? request) as Request
    expect(outgoing.headers.get('X-Request-ID')).toBe('caller-supplied-id')
  })

  it('adds X-CSRF-Token on a state-changing method when the cookie is present', async () => {
    document.cookie = 'trading_csrf=real-csrf-value'
    const request = new Request('http://localhost/api/v1/auth/logout', {
      method: 'POST',
    })
    const result = await requestContextMiddleware.onRequest?.({
      request,
      schemaPath: '/auth/logout',
      params: {},
      options: {} as never,
      id: '1',
    })
    const outgoing = (result ?? request) as Request
    expect(outgoing.headers.get('X-CSRF-Token')).toBe('real-csrf-value')
  })

  it('never adds X-CSRF-Token on a GET request, even with the cookie present', async () => {
    document.cookie = 'trading_csrf=real-csrf-value'
    const request = new Request('http://localhost/api/v1/system/info', {
      method: 'GET',
    })
    const result = await requestContextMiddleware.onRequest?.({
      request,
      schemaPath: '/system/info',
      params: {},
      options: {} as never,
      id: '1',
    })
    const outgoing = (result ?? request) as Request
    expect(outgoing.headers.has('X-CSRF-Token')).toBe(false)
  })

  it('adds no X-CSRF-Token on a state-changing method when the cookie is absent', async () => {
    const request = new Request('http://localhost/api/v1/auth/logout', {
      method: 'POST',
    })
    const result = await requestContextMiddleware.onRequest?.({
      request,
      schemaPath: '/auth/logout',
      params: {},
      options: {} as never,
      id: '1',
    })
    const outgoing = (result ?? request) as Request
    expect(outgoing.headers.has('X-CSRF-Token')).toBe(false)
  })
})
