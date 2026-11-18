import type { ButtonHTMLAttributes, JSX, Ref } from 'react'

// M2.88: one shared Button so hit targets, focus treatment and disabled state
// are consistent. Minimum 40px tall (M2.46); `lg` is 48px for primary touch
// controls.
export type ButtonVariant = 'primary' | 'secondary' | 'ghost'
export type ButtonSize = 'md' | 'lg'

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant
  size?: ButtonSize
  ref?: Ref<HTMLButtonElement>
}

const VARIANTS: Record<ButtonVariant, string> = {
  primary:
    'bg-tp-accent text-tp-on-accent hover:bg-tp-accent-hover disabled:opacity-60 disabled:hover:bg-tp-accent',
  secondary:
    'bg-tp-surface text-tp-text border border-tp-line-strong hover:bg-tp-elevated disabled:opacity-60',
  ghost: 'bg-transparent text-tp-text hover:bg-tp-surface disabled:opacity-60',
}

const SIZES: Record<ButtonSize, string> = {
  md: 'min-h-[var(--control-height-md)] px-4',
  lg: 'min-h-[var(--control-height-lg)] px-5 text-base',
}

export function Button({
  variant = 'secondary',
  size = 'md',
  className = '',
  type = 'button',
  ...rest
}: ButtonProps): JSX.Element {
  return (
    <button
      type={type}
      className={`inline-flex items-center justify-center gap-2 rounded-tp-md font-semibold transition-colors duration-[var(--motion-fast)] disabled:cursor-not-allowed ${VARIANTS[variant]} ${SIZES[size]} ${className}`}
      {...rest}
    />
  )
}
