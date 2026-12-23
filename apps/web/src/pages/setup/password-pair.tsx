import type { JSX } from 'react'
import { Field } from '../../components/ui/field'
import { PasswordInput } from '../../components/ui/password-input'

export type PasswordProblem = { field: 'password' | 'repeat'; text: string }

/** A new password typed twice. The page shows the problem in the element `setup-problem`. */
export function PasswordPair({
  password,
  repeat,
  onPassword,
  onRepeat,
  problemField,
  label = 'Password',
  hint,
  autoFocus = false,
}: {
  password: string
  repeat: string
  onPassword: (value: string) => void
  onRepeat: (value: string) => void
  problemField: string | null
  label?: string
  hint: string
  autoFocus?: boolean
}): JSX.Element {
  const describe = (field: PasswordProblem['field']) =>
    problemField === field
      ? { invalid: true, 'aria-describedby': 'setup-problem' }
      : { invalid: false }
  return (
    <>
      <Field id="setup-password" label={label} hint={hint}>
        <PasswordInput
          id="setup-password"
          name="new-password"
          autoComplete="new-password"
          autoFocus={autoFocus}
          required
          value={password}
          onChange={(event) => onPassword(event.target.value)}
          {...describe('password')}
        />
      </Field>
      <Field id="setup-repeat" label={`${label} again`}>
        <PasswordInput
          id="setup-repeat"
          noun="repeated password"
          name="repeat-password"
          autoComplete="new-password"
          required
          value={repeat}
          onChange={(event) => onRepeat(event.target.value)}
          {...describe('repeat')}
        />
      </Field>
    </>
  )
}
