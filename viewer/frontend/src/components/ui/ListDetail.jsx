import { PlatformBadge } from '../common/PlatformIcon';
import { IconButton } from './Button';
import { EmptyState, ErrorState, ListSkeleton, LoadMore } from './StateView';
import styles from '../../styles/ListDetail.module.css';

/**
 * A list next to the selected item. On a phone, only one of them is visible.
 *
 * @param {boolean} showDetail - Whether an item is selected
 */
export function ListDetail({ sidebar, showDetail, children }) {
  return (
    <div className={`${styles.layout} ${showDetail ? styles.showDetail : ''}`}>
      <div className={styles.sidebar}>{sidebar}</div>
      <div className={styles.detail}>{children}</div>
    </div>
  );
}

/** Title, count, menus and search above a list. */
export function ListHeader({ title, count, back, actions, children }) {
  return (
    <header className={styles.header}>
      <div className={styles.titleRow}>
        {back}
        <h2 className={styles.title}>{title}</h2>
        <span className={styles.count}>{count > 0 && count.toLocaleString()}</span>
        {actions}
      </div>
      {children}
    </header>
  );
}

/**
 * The rows of a list from usePagedList, with its loading, error and empty states.
 *
 * @param {string} noun - What the list has, such as "conversations"
 * @param {Object} empty - Props of the EmptyState
 * @param {React.ReactNode} before - Scrolls with the rows
 */
export function PagedRows({ list, noun, empty, before, renderRow }) {
  let content;
  if (list.loading) {
    content = <ListSkeleton />;
  } else if (list.error) {
    content = (
      <ErrorState title={`Couldn't load ${noun}`} error={list.error} onRetry={list.refresh} />
    );
  } else if (list.items.length === 0) {
    content = <EmptyState {...empty} />;
  } else {
    content = (
      <>
        <ul aria-label={noun}>
          {list.items.map((item) => <li key={item.id}>{renderRow(item)}</li>)}
        </ul>
        <LoadMore list={list} />
      </>
    );
  }
  return <div className={styles.scroller} data-scroller>{before}{content}</div>;
}

/**
 * A row with an avatar, a name and a subtitle.
 *
 * @param {boolean} wrap - Let the subtitle have two lines instead of one
 */
export function ListRow({
  avatar, name, time, subtitle, platforms, selected, onClick, wrap = false,
}) {
  return (
    <button
      type="button"
      className={styles.row}
      aria-current={selected ? 'true' : undefined}
      onClick={onClick}
    >
      {avatar}
      <span className={styles.content}>
        <span className={styles.line}>
          <span className={styles.name} dir="auto">{name}</span>
          {time && <span className={styles.time}>{time}</span>}
        </span>
        <span className={styles.line}>
          <span className={`${styles.subtitle} ${wrap ? styles.wrap : ''}`}>
            {subtitle}
          </span>
          <PlatformBadge platforms={platforms} />
        </span>
      </span>
    </button>
  );
}

/** Goes back to the list, on a phone. */
export function BackButton({ onClick, label }) {
  return (
    <span className={styles.back}>
      <IconButton icon="chevronLeft" size={22} label={label} onClick={onClick} />
    </span>
  );
}
