import { useCallback, useEffect, useRef, useState } from 'react';
import { cancelImport, getImportStatus, startImport } from '../services/api';

const POLL_INTERVAL = 2000;

/**
 * The status of the current or last import, up to date while it runs.
 *
 * @param {function} onFinished - Called when an import ends, however it does
 * @returns {{status: Object, running: boolean, connectionLost: boolean, start: function,
 *   cancel: function}} `start` and `cancel` throw if they fail
 */
export function useImport(onFinished) {
  const [status, setStatus] = useState(null);
  const [connectionLost, setConnectionLost] = useState(false);
  const wasRunningRef = useRef(false);

  const refresh = useCallback(async () => {
    let next;
    try {
      next = await getImportStatus();
    } catch (err) {
      console.error('Failed to load import status:', err);
      setConnectionLost(true);
      return;
    }
    setConnectionLost(false);
    setStatus(next);
    const isRunning = next.status === 'running';
    const hasFinished = wasRunningRef.current && !isRunning;
    wasRunningRef.current = isRunning;
    if (hasFinished) onFinished();
  }, [onFinished]);

  useEffect(() => {
    refresh();
  }, [refresh]);

  const running = status?.status === 'running';
  useEffect(() => {
    if (!running) return;
    const timer = setInterval(refresh, POLL_INTERVAL);
    return () => clearInterval(timer);
  }, [running, refresh]);

  const start = useCallback(async (paths, replaceExisting) => {
    await startImport(false, replaceExisting, paths);
    // It may already be done by the time we ask
    wasRunningRef.current = true;
    await refresh();
  }, [refresh]);

  const cancel = useCallback(async () => {
    await cancelImport();
    await refresh();
  }, [refresh]);

  return { status, running, connectionLost, start, cancel };
}

export default useImport;
