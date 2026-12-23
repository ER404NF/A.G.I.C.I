import { Eye, EyeOff } from 'lucide-react'
import { useState, type JSX } from 'react'
import { Input, type InputProps } from './input'

export interface PasswordInputProps extends Omit<InputProps, 'type'> {
  // what the toggle shows and hides, for its accessible name
  noun?: string
}

// A password or key field with a native show/hide toggle (M2.112): it never clears the value, the
// keyboard reaches it, and the focus stays where the user put it.
export function PasswordInput({
  noun = 'password',
  className = '',
  ...rest
}: PasswordInputProps): JSX.Element {
  const [shown, setShown] = useState(false)
  const Icon = shown ? EyeOff : Eye
  return (
    <div className="relative">
      <Input {...rest} type={shown ? 'text' : 'password'} className={`pr-12 ${className}`} />
      <button
        type="button"
        onClick={() => setShown((value) => !value)}
        aria-pressed={shown}
        aria-label={`${shown ? 'Hide' : 'Show'} ${noun}`}
        className="tp-target absolute right-0 top-0 inline-flex h-full items-center justify-center rounded-tp-md px-3 text-tp-text-2 hover:text-tp-text"
      >
        <Icon aria-hidden="true" className="h-5 w-5" />
      </button>
    </div>
  )
}
