import { useEffect, useRef, useState } from 'react';

/**
 * Whether the user can see a tab of the app: it is open, and so is the browser's tab.
 *
 * @param {boolean} visible - Whether the tab of the app is open
 * @returns {{watching: boolean, visits: number}} `visits` goes up each time it is seen again
 */
export function useWatching(visible) {
  const [pageVisible, setPageVisible] = useState(!document.hidden);
  useEffect(() => {
    const handleChange = () => setPageVisible(!document.hidden);
    document.addEventListener('visibilitychange', handleChange);
    return () => document.removeEventListener('visibilitychange', handleChange);
  }, []);

  const watching = visible && pageVisible;
  const ref = useRef({ watching: false, visits: 0 });
  if (ref.current.watching !== watching) {
    ref.current = { watching, visits: ref.current.visits + (watching ? 1 : 0) };
  }
  return { watching, visits: ref.current.visits };
}

export default useWatching;
