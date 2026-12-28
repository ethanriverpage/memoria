import { useEffect, useRef } from 'react';
import { Button, Spinner } from './Button';
import Icon from './Icon';
import styles from '../../styles/StateView.module.css';

/** What to show when there is nothing to show, and what to do about it. */
export function EmptyState({ icon, title, action, children }) {
  return (
    <div className={styles.state}>
      {icon && <Icon name={icon} size={36} className={styles.icon} />}
      <p className={styles.title}>{title}</p>
      {children && <p className={styles.text}>{children}</p>}
      {action && (
        <Button className={styles.action} onClick={action.onClick}>{action.label}</Button>
      )}
    </div>
  );
}

/** Something failed to load. */
export function ErrorState({ title, error, onRetry }) {
  return (
    <div className={styles.state} role="alert">
      <Icon name="alert" size={36} className={styles.icon} />
      <p className={styles.title}>{title}</p>
      <p className={styles.text}>{error}</p>
      {onRetry && <Button className={styles.action} onClick={onRetry}>Try again</Button>}
    </div>
  );
}

function Skeleton({ label, className = '', children }) {
  return (
    <div role="status">
      <span className={styles.srOnly}>{label}</span>
      <div className={`${styles.skeleton} ${className}`} aria-hidden="true">{children}</div>
    </div>
  );
}

/** Placeholder for a list of conversations or contacts. */
export function ListSkeleton({ rows = 8 }) {
  return (
    <Skeleton label="Loading">
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className={styles.row}>
          <div className={styles.circle} />
          <div className={styles.lines}>
            <div className={styles.line} />
            <div className={styles.line} />
          </div>
        </div>
      ))}
    </Skeleton>
  );
}

// Received bubbles have a positive width in percent, sent ones a negative one
const BUBBLES = [38, 52, -30, -46, 26, -58, 44, 34, -24];

/** Placeholder for messages. */
export function MessagesSkeleton() {
  return (
    <Skeleton label="Loading messages">
      {BUBBLES.map((width, i) => (
        <div
          key={i}
          className={`${styles.line} ${styles.bubble} ${width < 0 ? styles.mine : ''}`}
          style={{ width: `${Math.abs(width)}%` }}
        />
      ))}
    </Skeleton>
  );
}

/** Placeholder for a grid of media. */
export function GridSkeleton({ className, tiles = 24 }) {
  return (
    <Skeleton label="Loading media" className={className}>
      {Array.from({ length: tiles }, (_, i) => <div key={i} className={styles.tile} />)}
    </Skeleton>
  );
}

/**
 * The end of a list from usePagedList: loads the next page when it comes near.
 * Put it in the element that scrolls, marked with data-scroller.
 */
export function LoadMore({ list }) {
  const ref = useRef(null);
  const { items, hasMore, loadingMore, moreError, loadMore } = list;

  useEffect(() => {
    if (!hasMore || loadingMore || moreError) return;
    const observer = new IntersectionObserver(
      ([entry]) => entry.isIntersecting && loadMore(),
      { root: ref.current.closest('[data-scroller]'), rootMargin: '400px' }
    );
    observer.observe(ref.current);
    return () => observer.disconnect();
  }, [items.length, hasMore, loadingMore, moreError, loadMore]);

  return (
    <div ref={ref} className={styles.more} role="status">
      {loadingMore && <><Spinner /> Loading more</>}
      {moreError && (
        <>
          Couldn&apos;t load more.
          <Button variant="plain" onClick={loadMore}>Try again</Button>
        </>
      )}
    </div>
  );
}
