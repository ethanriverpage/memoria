import { forwardRef } from 'react';
import Icon from './Icon';
import styles from '../../styles/Button.module.css';

/** A small turning circle for work in progress. */
export function Spinner() {
  return <span className={styles.spinner} aria-hidden="true" />;
}

/**
 * A button with a label.
 *
 * @param {'primary'|'secondary'|'plain'|'danger'|'dangerPlain'} variant
 * @param {string} icon - Optional icon before the label
 * @param {boolean} busy - Shows a spinner and blocks clicks while an action runs
 */
export const Button = forwardRef(function Button(
  { variant = 'secondary', icon, busy = false, disabled, className = '', children, ...props }, ref
) {
  return (
    <button
      ref={ref}
      type="button"
      className={`${styles.button} ${styles[variant]} ${className}`}
      disabled={disabled || busy}
      aria-busy={busy || undefined}
      {...props}
    >
      {busy ? <Spinner /> : icon && <Icon name={icon} size={16} />}
      {children}
    </button>
  );
});

/**
 * A button with only an icon. The label is read out and shown as a tooltip.
 *
 * @param {number} badge - How many things are active, if any
 * @param {boolean} onStage - For the dark background of media in full size
 * @param {string} href - Makes it a link
 */
export const IconButton = forwardRef(function IconButton(
  {
    icon, label, badge = 0, busy = false, disabled, size = 18, onStage = false, href,
    className = '', ...props
  }, ref
) {
  const Element = href ? 'a' : 'button';
  return (
    <Element
      ref={ref}
      className={`${styles.iconButton} ${onStage ? styles.onStage : ''} ${className}`}
      aria-label={badge ? `${label} (${badge} active)` : label}
      title={label}
      {...(href ? { href } : { type: 'button', disabled: disabled || busy })}
      {...props}
    >
      {busy ? <Spinner /> : <Icon name={icon} size={size} />}
      {badge > 0 && <span className={styles.badge}>{badge}</span>}
    </Element>
  );
});

export default Button;
