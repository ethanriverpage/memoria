import { Spinner } from './Button';
import Icon from './Icon';
import styles from '../../styles/ProgressCard.module.css';

/**
 * Work that is going on.
 *
 * @param {string} title - What is happening now
 * @param {boolean} announce - Whether to read out the title each time it changes
 * @param {boolean} waiting - It has not started yet
 * @param {number} done - How far the current step is, if known
 * @param {number} total - Without it, there is no bar
 * @param {React.ReactNode} timeLeft - Next to the count
 * @param {React.ReactNode} detail - Below, on the left
 * @param {React.ReactNode} elapsed - Below, on the right
 * @param {React.ReactNode} action - A button at the top
 */
function ProgressCard({
  title, announce = false, waiting = false, done, total, timeLeft, detail, elapsed, action, children,
}) {
  const hasCount = done !== undefined && done !== null && (total > 0 || done > 0);
  const share = total > 0 ? Math.min(done / total, 1) : null;
  return (
    <div className={styles.card}>
      <div className={styles.header}>
        {waiting ? <Icon name="clock" /> : <Spinner />}
        <span className={styles.title} role={announce ? 'status' : undefined}>{title}</span>
        {action}
      </div>
      {hasCount && (
        <>
          {share !== null && (
            <div
              className={styles.bar}
              role="progressbar"
              aria-label={title}
              aria-valuemin={0}
              aria-valuemax={total}
              aria-valuenow={Math.min(done, total)}
              aria-valuetext={`${done.toLocaleString()} of ${total.toLocaleString()}`}
            >
              <div className={styles.barFill} style={{ transform: `scaleX(${share})` }} />
            </div>
          )}
          <div className={styles.text}>
            <span>
              {share === null
                ? `${done.toLocaleString()} so far`
                : `${done.toLocaleString()} of ${total.toLocaleString()}`}
            </span>
            <span>{timeLeft}</span>
          </div>
        </>
      )}
      <div className={styles.text}>
        <span>{detail}</span>
        <span>{elapsed}</span>
      </div>
      {children}
    </div>
  );
}

export default ProgressCard;
