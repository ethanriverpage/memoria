import { useCallback, useEffect, useRef, useState } from 'react';
import { getRunsStatus } from '../services/api';
import { useWatching } from './useWatching';

const POLL_INTERVAL = 2000;
// Imports can also start on the command line, or in another window
const IDLE_INTERVAL = 30000;

/**
 * Notice when a run added messages, whichever tab is open.
 *
 * @param {function} onChange - Called when there may be new messages. Must be stable.
 * @returns {function} Looks right away, such as after a run was started
 */
export function useNewMessages(onChange) {
  const { watching } = useWatching(true);
  const [attempt, setAttempt] = useState(0);
  // Undefined until it is known
  const versionRef = useRef(undefined);

  useEffect(() => {
    if (!watching) return;
    let timer;
    let stopped = false;
    const poll = async () => {
      let isActive = false;
      try {
        const { messages } = await getRunsStatus();
        if (stopped) return;
        isActive = messages.active;
        const isNew = versionRef.current !== undefined && versionRef.current !== messages.version;
        versionRef.current = messages.version;
        if (isNew) onChange();
      } catch (err) {
        console.error('Failed to look for new messages:', err);
      }
      if (!stopped) timer = setTimeout(poll, isActive ? POLL_INTERVAL : IDLE_INTERVAL);
    };
    poll();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [watching, attempt, onChange]);

  return useCallback(() => setAttempt((count) => count + 1), []);
}

export default useNewMessages;
