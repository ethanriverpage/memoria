import { useEffect, useRef, useState } from 'react';
import { formatElapsed } from '../../utils/format';
import { getPlatformName } from '../../utils/platformTheme';
import { Button, Spinner } from '../ui/Button';
import Notice from '../ui/Notice';
import styles from '../../styles/Settings.module.css';

const PHASES = {
  scanning: 'Looking through the exports',
  clearing: 'Deleting old messages',
  loading_cache: 'Preparing',
  importing: 'Importing messages',
  finalizing: 'Finishing up',
  matching_contacts: 'Matching contacts',
  importing_contacts: 'Importing contacts',
  complete: 'Finishing up',
};

// Seconds to watch before guessing how long the rest takes
const MIN_OBSERVATION = 5;

/** Seconds left in the current phase, or null if that is not clear yet. */
function useTimeLeft(phase, progress, now) {
  const startRef = useRef(null);
  if (!progress) return null;
  if (startRef.current?.phase !== phase) {
    startRef.current = { phase, current: progress.current, time: now };
  }
  const elapsed = (now - startRef.current.time) / 1000;
  const done = progress.current - startRef.current.current;
  if (elapsed < MIN_OBSERVATION || done <= 0 || progress.current >= progress.total) return null;
  return ((progress.total - progress.current) * elapsed) / done;
}

/**
 * The import that is running.
 *
 * @param {Object} status - From useImport
 * @param {boolean} connectionLost - Whether the status is out of date
 * @param {function} onCancel - Returns a promise
 */
function ImportProgress({ status, connectionLost, onCancel }) {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);

  const [cancelling, setCancelling] = useState(false);
  const [error, setError] = useState(null);
  const handleCancel = async () => {
    setCancelling(true);
    setError(null);
    try {
      await onCancel();
    } catch (err) {
      setError(err.message);
      setCancelling(false);
    }
  };

  const { phase, progress, started_at: startedAt } = status;
  const timeLeft = useTimeLeft(phase, progress, now);
  const title = PHASES[phase] || 'Importing';
  const platforms = [...new Set(
    (status.exports_processing || []).map((item) => getPlatformName(item.platform))
  )];

  return (
    <div className={styles.progress}>
      <div className={styles.progressHeader}>
        <Spinner />
        <span className={styles.progressTitle} role="status">{title}</span>
        <Button onClick={handleCancel} busy={cancelling}>Cancel</Button>
      </div>
      {progress && (
        <>
          <div
            className={styles.bar}
            role="progressbar"
            aria-label={title}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={Math.round(progress.percent)}
          >
            <div
              className={styles.barFill}
              style={{ transform: `scaleX(${Math.min(progress.percent, 100) / 100})` }}
            />
          </div>
          <div className={styles.progressText}>
            <span>{progress.current.toLocaleString()} of {progress.total.toLocaleString()}</span>
            <span>{timeLeft && `About ${formatElapsed(timeLeft)} left`}</span>
          </div>
        </>
      )}
      <div className={styles.progressText}>
        <span>{platforms.join(', ')}</span>
        <span>{startedAt && formatElapsed((now - new Date(startedAt)) / 1000)}</span>
      </div>
      {connectionLost && (
        <Notice tone="error">The server isn&apos;t responding. Trying again.</Notice>
      )}
      {error && <Notice tone="error">Couldn&apos;t cancel the import. {error}</Notice>}
    </div>
  );
}

export default ImportProgress;
