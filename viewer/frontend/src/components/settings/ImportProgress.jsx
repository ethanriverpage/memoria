import { useEffect, useRef, useState } from 'react';
import { formatElapsed } from '../../utils/format';
import { getPlatformName } from '../../utils/platformTheme';
import { Button } from '../ui/Button';
import Notice from '../ui/Notice';
import ProgressCard from '../ui/ProgressCard';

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
    <ProgressCard
      title={title}
      announce
      done={progress?.current}
      total={progress?.total}
      timeLeft={timeLeft && `About ${formatElapsed(timeLeft)} left`}
      detail={platforms.join(', ')}
      elapsed={startedAt && formatElapsed((now - new Date(startedAt)) / 1000)}
      action={<Button onClick={handleCancel} busy={cancelling}>Cancel</Button>}
    >
      {connectionLost && (
        <Notice tone="error">The server isn&apos;t responding. Trying again.</Notice>
      )}
      {error && <Notice tone="error">Couldn&apos;t cancel the import. {error}</Notice>}
    </ProgressCard>
  );
}

export default ImportProgress;
