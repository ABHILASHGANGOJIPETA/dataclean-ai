import { forwardRef, type ComponentPropsWithoutRef } from 'react'
import { clsx } from 'clsx'
import { twMerge } from 'tailwind-merge'

export type ButtonVariant = 'primary' | 'secondary' | 'download' | 'slate' | 'preview' |
  'success' | 'warning' | 'destructive' | 'subtle' | 'text'
type ButtonSize = 'regular' | 'icon'

export function buttonClass(variant: ButtonVariant = 'secondary', size: ButtonSize = 'regular', className?: string) {
  return twMerge(clsx('button', `button--${variant}`, size === 'icon' && 'button--icon', className))
}

type ButtonProps = ComponentPropsWithoutRef<'button'> & {
  variant?: ButtonVariant
  size?: ButtonSize
  loading?: boolean
}

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  { type = 'button', variant, size, className, loading, disabled, children, ...props }, ref,
) {
  return <button {...props} ref={ref} type={type} className={buttonClass(variant, size, className)}
    disabled={disabled || loading} aria-busy={loading || props['aria-busy']}>
    {loading && <span className="button-spinner" aria-hidden="true"/>}{children}
  </button>
})
