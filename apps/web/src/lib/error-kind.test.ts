import { describe, expect, it } from 'vitest'
import { classifyHttpStatus, ERROR_COPY, type ErrorKind } from './error-kind'

describe('error taxonomy (M2.58)', () => {
  it.each([
    [null, 'NETWORK_UNAVAILABLE'],
    [401, 'AUTHENTICATION_REQUIRED'],
    [403, 'PERMISSION_DENIED'],
    [404, 'NOT_FOUND'],
    [501, 'NOT_IMPLEMENTED'],
    [502, 'SERVICE_UNAVAILABLE'],
    [503, 'SERVICE_UNAVAILABLE'],
    [504, 'SERVICE_UNAVAILABLE'],
    [418, 'UNKNOWN'],
    [500, 'UNKNOWN'],
  ] as const)('classifies %s as %s', (status, kind) => {
    expect(classifyHttpStatus(status)).toBe(kind)
  })

  it('every kind has plain-language copy that is not just a status code or a stack', () => {
    for (const kind of Object.keys(ERROR_COPY) as ErrorKind[]) {
      const { title, description } = ERROR_COPY[kind]
      expect(title.length).toBeGreaterThan(5)
      expect(description.length).toBeGreaterThan(10)
      expect(`${title} ${description}`).not.toMatch(/\b[45]\d\d\b|stack|traceback|exception/i)
    }
  })
})
