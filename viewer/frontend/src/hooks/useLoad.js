import { useCallback, useEffect, useState } from 'react';

/**
 * Load something, and again whenever `load` or `refreshKey` changes. The data stays
 * while it is loaded again.
 *
 * @param {function} load - Returns a promise. Must be stable.
 * @returns {{data: *, error: string|null, loading: boolean, reload: function}}
 */
export function useLoad(load, refreshKey) {
  const [state, setState] = useState({ data: null, error: null, loading: true });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let current = true;
    setState((prev) => ({ ...prev, error: null, loading: true }));
    load()
      .then((data) => current && setState({ data, error: null, loading: false }))
      .catch((err) => current && setState({ data: null, error: err.message, loading: false }));
    return () => {
      current = false;
    };
  }, [load, refreshKey, attempt]);

  const reload = useCallback(() => setAttempt((count) => count + 1), []);
  return { ...state, reload };
}

export default useLoad;
