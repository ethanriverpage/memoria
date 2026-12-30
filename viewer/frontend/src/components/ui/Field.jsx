import { forwardRef, useId, useImperativeHandle, useRef } from 'react';
import Icon from './Icon';
import styles from '../../styles/Field.module.css';

/** A text input. Give it an aria-label if there is no visible label. */
export const TextField = forwardRef(function TextField({ className = '', ...props }, ref) {
  return <input ref={ref} type="text" className={`${styles.input} ${className}`} {...props} />;
});

/** A search input that can be cleared. */
export const SearchField = forwardRef(function SearchField(
  { value, onChange, label, className = '', ...props }, ref
) {
  const inputRef = useRef(null);
  useImperativeHandle(ref, () => inputRef.current);
  return (
    <div className={`${styles.field} ${className}`}>
      <Icon name="search" size={16} className={styles.icon} />
      <input
        ref={inputRef}
        type="search"
        className={styles.input}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={label}
        aria-label={label}
        autoComplete="off"
        spellCheck={false}
        {...props}
      />
      {value && (
        <button
          type="button"
          className={styles.clear}
          aria-label="Clear search"
          onClick={() => {
            onChange('');
            inputRef.current.focus();
          }}
        >
          <Icon name="close" size={14} />
        </button>
      )}
    </div>
  );
});

/** A native select with options like [{value, label}]. */
export function Select({ options, value, onChange, ...props }) {
  return (
    <select
      className={styles.select}
      value={value}
      onChange={(e) => onChange(e.target.value)}
      {...props}
    >
      {options.map((option) => (
        <option key={option.value} value={option.value}>{option.label}</option>
      ))}
    </select>
  );
}

/** Choose one of a few options that are all visible. */
export function SegmentedControl({ options, value, onChange, label }) {
  const name = useId();
  return (
    <div className={styles.segments} role="radiogroup" aria-label={label}>
      {options.map((option) => (
        <label key={option.value} className={styles.segment}>
          <input
            type="radio"
            name={name}
            checked={option.value === value}
            onChange={() => onChange(option.value)}
          />
          {option.label}
        </label>
      ))}
    </div>
  );
}

/**
 * Switch between pages, looking like a segmented control. An option can have a count, with
 * a countLabel for screen readers.
 */
export function TabBar({ options, value, onChange, label }) {
  return (
    <nav className={styles.segments} aria-label={label} data-many={options.length > 4 || undefined}>
      {options.map((option) => (
        <button
          key={option.value}
          type="button"
          className={styles.segment}
          aria-current={option.value === value ? 'page' : undefined}
          onClick={() => onChange(option.value)}
        >
          <span>
            {option.label}
            {option.count > 0 && (
              <span className={styles.count} aria-label={option.countLabel}>
                {option.count > 999 ? '999+' : option.count}
              </span>
            )}
          </span>
        </button>
      ))}
    </nav>
  );
}

/** A checkbox. Wrap it in a label. */
export function Checkbox(props) {
  return <input type="checkbox" className={styles.checkbox} {...props} />;
}
