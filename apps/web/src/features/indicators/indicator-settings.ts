// M6.173-M6.176: the settings dialog's logic. The INPUTS come from the registry; the draft is
// validated locally for fast feedback and validated AGAIN by the backend on Apply (the server is
// the authority). Nothing recomputes on every keystroke: only `Apply` submits.
import type { IndicatorDefinition, IndicatorParam } from './indicator-registry'

export type ParamValue = string | number | boolean | null
export type Draft = Record<string, ParamValue>

export function defaultDraft(definition: IndicatorDefinition): Draft {
  const draft: Draft = {}
  for (const param of definition.parameters) draft[param.name] = param.default ?? null
  if (definition.default_source !== null) draft.source = definition.default_source
  return draft
}

export interface FieldErrors {
  [field: string]: string
}

function label(name: string): string {
  return name.charAt(0).toUpperCase() + name.slice(1).replace(/_/g, ' ')
}

function numeric(raw: ParamValue): number | null {
  if (typeof raw === 'number') return Number.isFinite(raw) ? raw : null
  if (typeof raw === 'string' && raw.trim() !== '' && /^-?\d+(\.\d+)?$/.test(raw.trim())) {
    return Number(raw.trim())
  }
  return null
}

function checkParam(param: IndicatorParam, raw: ParamValue): string | null {
  if (param.kind === 'enum') {
    return typeof raw === 'string' && param.choices.includes(raw)
      ? null
      : `${label(param.name)} must be one of ${param.choices.join(', ')}.`
  }
  const value = numeric(raw)
  if (value === null) return `${label(param.name)} must be a number.`
  if (param.kind === 'int' && !Number.isInteger(value)) {
    return `${label(param.name)} must be a whole number.`
  }
  if (param.minimum !== null && value < param.minimum) {
    return `${label(param.name)} must be at least ${param.minimum}.`
  }
  if (param.maximum !== null && value > param.maximum) {
    return `${label(param.name)} must be at most ${param.maximum}.`
  }
  return null
}

// Local validation; the backend repeats it. Cross-parameter rules the registry schema cannot
// express are mirrored here for immediate inline messages and are never "fixed" by swapping values.
export function validateDraft(definition: IndicatorDefinition, draft: Draft): FieldErrors {
  const errors: FieldErrors = {}
  for (const param of definition.parameters) {
    const problem = checkParam(param, draft[param.name] ?? null)
    if (problem !== null) errors[param.name] = problem
  }
  if (
    definition.indicator_id === 'macd' &&
    errors.fast === undefined &&
    errors.slow === undefined
  ) {
    const fast = numeric(draft.fast ?? null)
    const slow = numeric(draft.slow ?? null)
    if (fast !== null && slow !== null && fast >= slow) {
      errors.fast = 'Fast length must be smaller than slow length.'
    }
  }
  if (definition.default_source === null && draft.source !== undefined && draft.source !== null) {
    errors.source = 'This indicator does not take a price source.'
  }
  return errors
}

// The values to send: numbers as numbers (a typed "14" is 14), enums as they are.
export function toParameters(definition: IndicatorDefinition, draft: Draft): Draft {
  const parameters: Draft = {}
  for (const param of definition.parameters) {
    const raw = draft[param.name] ?? null
    parameters[param.name] = param.kind === 'enum' ? raw : numeric(raw)
  }
  if (definition.default_source !== null && draft.source != null) parameters.source = draft.source
  return parameters
}

export function isDirty(definition: IndicatorDefinition, applied: Draft, draft: Draft): boolean {
  const next = toParameters(definition, draft)
  const previous = toParameters(definition, applied)
  return Object.keys(next).some((key) => next[key] !== previous[key])
}

// M6.176: an instance's calculation generation. A response is applied only if it belongs to the
// LAST request made for that instance, so RSI 14 -> 9 -> 7 can never end up showing RSI 14.
export class CalculationGuard {
  private readonly generations = new Map<string, number>()

  begin(instanceId: string): number {
    const next = (this.generations.get(instanceId) ?? 0) + 1
    this.generations.set(instanceId, next)
    return next
  }

  isCurrent(instanceId: string, generation: number): boolean {
    return this.generations.get(instanceId) === generation
  }

  // A removed instance's late response is dropped as well (no orphan series).
  forget(instanceId: string): void {
    this.generations.delete(instanceId)
  }
}
