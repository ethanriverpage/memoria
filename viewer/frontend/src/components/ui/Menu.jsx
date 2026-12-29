import { createContext, useContext, useEffect, useId, useRef, useState } from 'react';
import { PlatformIcon } from '../common/PlatformIcon';
import { IconButton } from './Button';
import Icon from './Icon';
import styles from '../../styles/Menu.module.css';

const MenuContext = createContext(null);

/** How the arrow keys move between items. */
const MOVES = {
  ArrowDown: (index, count) => (index + 1) % count,
  ArrowUp: (index, count) => (index - 1 + count) % count,
  Home: () => 0,
  End: (index, count) => count - 1,
};

/**
 * An icon button that opens a menu below it. Works with the arrow keys, and
 * closes on Escape, Tab, or a click outside.
 *
 * @param {'menu'|'dialog'} popup - A dialog can also have fields, which Tab goes through.
 *   Its items must be in an element with the menu role.
 */
export function Menu({ icon, label, badge, busy, popup = 'menu', children }) {
  const [open, setOpen] = useState(false);
  const anchorRef = useRef(null);
  const triggerRef = useRef(null);
  const menuRef = useRef(null);
  const menuId = useId();

  useEffect(() => {
    if (!open) return;
    menuRef.current.querySelector('button:not(:disabled)')?.focus();
    const handlePointerDown = (e) => {
      if (!anchorRef.current.contains(e.target)) setOpen(false);
    };
    // The focus is lost when the focused field is replaced, such as by its choice
    const handleLostEscape = (e) => {
      if (e.key !== 'Escape' || document.activeElement !== document.body) return;
      setOpen(false);
      triggerRef.current.focus();
    };
    document.addEventListener('pointerdown', handlePointerDown);
    document.addEventListener('keydown', handleLostEscape);
    return () => {
      document.removeEventListener('pointerdown', handlePointerDown);
      document.removeEventListener('keydown', handleLostEscape);
    };
  }, [open]);

  const close = () => {
    setOpen(false);
    triggerRef.current.focus();
  };

  const handleKeyDown = (e) => {
    if (!open || e.defaultPrevented) return;
    if (e.key === 'Escape') {
      // Don't also close a dialog around the menu
      e.preventDefault();
      e.stopPropagation();
      close();
    } else if (e.key === 'Tab') {
      if (popup === 'menu') setOpen(false);
    } else if (MOVES[e.key] && e.target.tagName !== 'INPUT') {
      e.preventDefault();
      const items = [...menuRef.current.querySelectorAll('button:not(:disabled)')];
      items[MOVES[e.key](items.indexOf(document.activeElement), items.length)]?.focus();
    }
  };

  const handleBlur = (e) => {
    if (e.relatedTarget && !anchorRef.current.contains(e.relatedTarget)) setOpen(false);
  };

  return (
    <div
      className={styles.anchor}
      ref={anchorRef}
      onKeyDown={handleKeyDown}
      onBlur={popup === 'dialog' ? handleBlur : undefined}
    >
      <IconButton
        ref={triggerRef}
        icon={icon}
        label={label}
        badge={badge}
        busy={busy}
        aria-haspopup={popup}
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        onClick={() => setOpen(!open)}
      />
      {open && (
        <div
          id={menuId}
          ref={menuRef}
          className={`${styles.menu} ${popup === 'dialog' ? styles.dialog : ''}`}
          role={popup}
          aria-label={label}
        >
          <MenuContext.Provider value={close}>{children}</MenuContext.Provider>
        </div>
      )}
    </div>
  );
}

/** A group of items, with an optional title. */
export function MenuSection({ title, children }) {
  return (
    <div className={styles.section} role="group" aria-label={title}>
      {title && <div className={styles.title} aria-hidden="true">{title}</div>}
      {children}
    </div>
  );
}

/**
 * An item of a menu.
 *
 * @param {boolean} checked - Shows a check mark if true. Leave out for plain actions.
 * @param {'menuitem'|'menuitemradio'|'menuitemcheckbox'} role
 * @param {boolean} keepOpen - Keep the menu open, to choose several items
 */
export function MenuItem({
  role = 'menuitem', checked, keepOpen = false, platform, icon, count, onSelect, disabled, children,
}) {
  const close = useContext(MenuContext);
  return (
    <button
      type="button"
      role={role}
      aria-checked={role === 'menuitem' ? undefined : checked}
      tabIndex={-1}
      className={styles.item}
      disabled={disabled}
      onClick={() => {
        if (!keepOpen) close();
        onSelect();
      }}
    >
      {platform && <PlatformIcon platform={platform} size="sm" decorative />}
      {icon && <Icon name={icon} size={16} />}
      <span className={styles.label}>{children}</span>
      {count !== undefined && <span className={styles.count}>{count.toLocaleString()}</span>}
      {role !== 'menuitem' && (
        <span className={styles.check}>{checked && <Icon name="check" size={14} />}</span>
      )}
    </button>
  );
}

/** Choose the order of a list. */
export function SortMenu({ options, value, onChange }) {
  return (
    <Menu icon="sort" label="Sort">
      <MenuSection title="Sort by">
        {options.map((option) => (
          <MenuItem
            key={option.value}
            role="menuitemradio"
            checked={option.value === value}
            onSelect={() => onChange(option.value)}
          >
            {option.label}
          </MenuItem>
        ))}
      </MenuSection>
    </Menu>
  );
}

/**
 * Choose what a list shows.
 *
 * @param {Array<{title: string, options: Array, selected: string[], onChange: function}>} sections
 * @param {React.ReactNode} children - Fields for other filters
 * @param {number} fieldCount - How many of these are active
 * @param {function} onClearFields
 */
export function FilterMenu({ sections, children, fieldCount = 0, onClearFields }) {
  const active = sections.reduce((sum, section) => sum + section.selected.length, fieldCount);
  const clear = () => {
    sections.forEach(({ onChange }) => onChange([]));
    onClearFields?.();
  };
  const choices = (
    <>
      {sections.map(({ title, options, selected, onChange }) => (
        <MenuSection key={title} title={title}>
          {options.map(({ value, label, platform, count }) => (
            <MenuItem
              key={value}
              role="menuitemcheckbox"
              keepOpen
              checked={selected.includes(value)}
              platform={platform}
              count={count}
              onSelect={() => onChange(selected.includes(value)
                ? selected.filter((other) => other !== value)
                : [...selected, value])}
            >
              {label}
            </MenuItem>
          ))}
        </MenuSection>
      ))}
    </>
  );
  const clearItem = active > 0 && (
    <MenuSection>
      <MenuItem onSelect={clear}>Clear filters</MenuItem>
    </MenuSection>
  );
  if (!children) {
    return <Menu icon="filter" label="Filter" badge={active}>{choices}{clearItem}</Menu>;
  }
  return (
    <Menu icon="filter" label="Filter" badge={active} popup="dialog">
      <div role="menu" aria-label="Choices">{choices}</div>
      <div className={styles.fields}>{children}</div>
      {clearItem && <div role="menu" aria-label="Clear" className={styles.clear}>{clearItem}</div>}
    </Menu>
  );
}

export default Menu;
