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
 */
export function Menu({ icon, label, badge, busy, children }) {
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
    document.addEventListener('pointerdown', handlePointerDown);
    return () => document.removeEventListener('pointerdown', handlePointerDown);
  }, [open]);

  const close = () => {
    setOpen(false);
    triggerRef.current.focus();
  };

  const handleKeyDown = (e) => {
    if (!open) return;
    if (e.key === 'Escape') {
      // Don't also close a dialog around the menu
      e.preventDefault();
      e.stopPropagation();
      close();
    } else if (e.key === 'Tab') {
      setOpen(false);
    } else if (MOVES[e.key]) {
      e.preventDefault();
      const items = [...menuRef.current.querySelectorAll('button:not(:disabled)')];
      items[MOVES[e.key](items.indexOf(document.activeElement), items.length)]?.focus();
    }
  };

  return (
    <div className={styles.anchor} ref={anchorRef} onKeyDown={handleKeyDown}>
      <IconButton
        ref={triggerRef}
        icon={icon}
        label={label}
        badge={badge}
        busy={busy}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        onClick={() => setOpen(!open)}
      />
      {open && (
        <div id={menuId} ref={menuRef} className={styles.menu} role="menu" aria-label={label}>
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
 */
export function FilterMenu({ sections }) {
  const active = sections.reduce((sum, section) => sum + section.selected.length, 0);
  return (
    <Menu icon="filter" label="Filter" badge={active}>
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
      {active > 0 && (
        <MenuSection>
          <MenuItem onSelect={() => sections.forEach(({ onChange }) => onChange([]))}>
            Clear filters
          </MenuItem>
        </MenuSection>
      )}
    </Menu>
  );
}

export default Menu;
