import { useCallback, useEffect, useState } from 'react';
import { getIssues } from '../services/api';

const READING_SECONDS = 5;

/**
 * How many issues aren't reviewed yet, for the tab.
 *
 * @returns {{count: number, refresh: function}} 0 if it isn't known
 */
export function useIssueCount() {
  const [data, setData] = useState(null);
  const [version, setVersion] = useState(0);

  useEffect(() => {
    let current = true;
    getIssues({ reviewed: false })
      .then((found) => current && setData(found))
      // Such as a site without exports. The tab itself says what is wrong
      .catch(() => current && setData(null));
    return () => {
      current = false;
    };
  }, [version]);

  const refresh = useCallback(() => setVersion((count) => count + 1), []);
  useEffect(() => {
    if (!data?.is_reading) return;
    const timer = setTimeout(refresh, READING_SECONDS * 1000);
    return () => clearTimeout(timer);
  }, [data, refresh]);
  return { count: data?.left || 0, refresh };
}

export default useIssueCount;
