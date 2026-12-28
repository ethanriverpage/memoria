import { useCallback, useEffect, useState } from 'react';
import { cancelCaptions, getCaptions, startCaptions } from '../services/api';
import { isCaptionJobActive } from '../utils/captions';

const POLL_INTERVAL = 2000;

/**
 * Writing contact names into captions, up to date while it is shown.
 *
 * @param {boolean} active - Whether to load it. It can also be started on the command
 *   line or another device, so it is checked all the time while it is shown.
 * @returns {{status: Object, error: string|null, running: boolean, refresh: function,
 *   start: function, cancel: function}} `start` and `cancel` throw if they fail
 */
export function useCaptions(active) {
  const [status, setStatus] = useState(null);
  const [error, setError] = useState(null);

  const refresh = useCallback(async () => {
    try {
      setStatus(await getCaptions());
      setError(null);
    } catch (err) {
      setError(err.message);
    }
  }, []);

  useEffect(() => {
    if (!active) return;
    refresh();
    const timer = setInterval(refresh, POLL_INTERVAL);
    return () => clearInterval(timer);
  }, [active, refresh]);

  const start = useCallback(async (action, matchNames) => {
    await startCaptions(action, matchNames);
    await refresh();
  }, [refresh]);

  const cancel = useCallback(async () => {
    await cancelCaptions();
    await refresh();
  }, [refresh]);

  return { status, error, running: isCaptionJobActive(status?.job), refresh, start, cancel };
}

export default useCaptions;
