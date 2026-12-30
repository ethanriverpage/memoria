import { useEffect, useRef, useState } from 'react';

/**
 * Start and cancel a comparison of a run with Immich.
 *
 * @param {boolean} active - Whether it is waiting or under way
 * @param {function} refresh - Loads the run again. Returns a promise.
 * @returns {{act: function, busy: boolean, error: string|null, sectionRef: Object}}
 *   `act` takes a function that sends the request. `sectionRef` is for the section with the
 *   buttons, which needs a tabIndex.
 */
export function useCheckActions(active, refresh) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const sectionRef = useRef(null);
  const actedRef = useRef(false);

  useEffect(() => {
    // The button that was just used is gone
    if (actedRef.current && document.activeElement === document.body) {
      sectionRef.current?.focus({ preventScroll: true });
    }
  }, [active]);

  const act = async (request) => {
    actedRef.current = true;
    setBusy(true);
    setError(null);
    try {
      await request();
    } catch (err) {
      setError(err.message);
    }
    // It can have started or ended somewhere else, which the new state then says
    await refresh();
    setBusy(false);
  };
  return { act, busy, error, sectionRef };
}
