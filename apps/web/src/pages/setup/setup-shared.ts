import type { PasswordProblem } from './password-pair'

export const MIN_PASSWORD_LENGTH = 8
export const PASSWORD_HINT = `At least ${MIN_PASSWORD_LENGTH} characters.`

export const CARD = 'w-full max-w-lg rounded-tp-lg border border-tp-line bg-tp-panel p-6 shadow-lg'

export function checkPasswords(password: string, repeat: string): PasswordProblem | null {
  if (password.length < MIN_PASSWORD_LENGTH) {
    return {
      field: 'password',
      text: `Use at least ${MIN_PASSWORD_LENGTH} characters for the password.`,
    }
  }
  if (password !== repeat) return { field: 'repeat', text: 'The two passwords are not the same.' }
  return null
}

// The Start menu shortcut that opens /setup#reset=<token> in the installed app
export const RESET_SHORTCUT = 'Reset A.G.I.C.I. password'

/** What the launcher put behind the # of the address. A fragment is never sent to a server. */
export function addressSecret(name: 'token' | 'reset'): string | null {
  return new URLSearchParams(window.location.hash.replace(/^#/, '')).get(name)
}
