import { useEffect, useState } from 'react';
import { formatElapsed } from '../../utils/format';
import { Button } from '../ui/Button';
import ProgressCard from '../ui/ProgressCard';

/** A comparison with Immich that is waiting or under way. */
function CheckProgress({ check, title, onCancel, busy }) {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);

  const isWaiting = check.state === 'queued';
  let detail = check.current?.action || 'Preparing';
  if (isWaiting) detail = check.waits_for_run ? 'Starts after the current run' : 'Starts in a moment';
  return (
    <ProgressCard
      title={title}
      waiting={isWaiting}
      done={check.current?.done}
      total={check.current?.total}
      detail={!check.cancelling && detail}
      elapsed={check.started_at && formatElapsed((now - new Date(check.started_at)) / 1000)}
      action={<Button onClick={onCancel} disabled={check.cancelling || busy}>Cancel</Button>}
    />
  );
}

export default CheckProgress;
