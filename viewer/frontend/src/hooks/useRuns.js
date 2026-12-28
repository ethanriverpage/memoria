import { useCallback, useEffect, useRef, useState } from 'react';
import { getRun, listRuns } from '../services/api';
import { isActive } from '../utils/runs';

const POLL_INTERVAL = 2000;
const PAGE_SIZE = 50;
// The most runs the API returns at once
const MAX_PAGE_SIZE = 100;

/**
 * Load something when it comes into view, and again while it changes.
 *
 * @param {function} load - Returns a promise that never fails. Must be stable.
 * @param {boolean} watching - Nothing is loaded while the user can't see it
 * @param {boolean} changing - Whether to load it again and again
 */
function usePolling(load, watching, changing) {
  useEffect(() => {
    if (!watching) return;
    let timer;
    let stopped = false;
    const poll = async () => {
      await load();
      if (!stopped && changing) timer = setTimeout(poll, POLL_INTERVAL);
    };
    poll();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [load, watching, changing]);
}

/** Put the newest runs in front of those already loaded. */
function mergeRuns(prev, runs, limit) {
  const known = new Set(runs.map(({ id }) => id));
  const older = prev.items.filter(({ id }) => !known.has(id));
  const isFull = runs.length === limit;
  if (!isFull) return { items: runs, hasMore: false };
  // Without a run in both, others may be missing in between
  const overlaps = older.length < prev.items.length;
  return overlaps
    ? { items: [...runs, ...older], hasMore: prev.hasMore }
    : { items: runs, hasMore: true };
}

/**
 * All runs, newest first, up to date while one of them is active. Has the same
 * fields as usePagedList.
 */
export function useRunHistory(watching) {
  const [list, setList] = useState({
    items: [], loading: true, error: null, hasMore: false, loadingMore: false, moreError: null,
  });
  const listRef = useRef(list);
  const requestRef = useRef(null);
  const update = useCallback((changes) => {
    listRef.current = { ...listRef.current, ...changes };
    setList(listRef.current);
  }, []);

  const refresh = useCallback(async () => {
    const request = {};
    requestRef.current = request;
    const limit = Math.min(Math.max(listRef.current.items.length, PAGE_SIZE), MAX_PAGE_SIZE);
    let changes;
    try {
      const { runs } = await listRuns({ limit });
      changes = { ...mergeRuns(listRef.current, runs, limit), error: null };
    } catch (err) {
      console.error('Failed to load runs:', err);
      // Runs that are already on screen are more useful than an error
      changes = listRef.current.items.length ? {} : { error: err.message };
    }
    if (requestRef.current === request) update({ ...changes, loading: false });
  }, [update]);

  const loadMore = useCallback(async () => {
    const { items, loadingMore } = listRef.current;
    if (loadingMore || !items.length) return;
    update({ loadingMore: true, moreError: null });
    try {
      const { runs } = await listRuns({ limit: PAGE_SIZE, before: items[items.length - 1].id });
      const known = new Set(listRef.current.items.map(({ id }) => id));
      update({
        items: [...listRef.current.items, ...runs.filter(({ id }) => !known.has(id))],
        hasMore: runs.length === PAGE_SIZE,
        loadingMore: false,
      });
    } catch (err) {
      update({ loadingMore: false, moreError: err.message });
    }
  }, [update]);

  usePolling(refresh, watching, list.items.some(isActive));
  return { ...list, refresh, loadMore };
}

/**
 * A run with its progress, up to date until it and the check of its output are over.
 *
 * @returns {{run: Object, error: string, connectionLost: boolean, refresh: function}}
 *   `error` is set if it could not be loaded at all
 */
export function useRun(id, watching) {
  const [state, setState] = useState({ run: null, error: null, connectionLost: false });
  const idRef = useRef(id);
  useEffect(() => {
    idRef.current = id;
    return () => {
      idRef.current = null;
    };
  }, [id]);

  const refresh = useCallback(async () => {
    let next;
    try {
      const run = await getRun(id);
      next = () => ({ run, error: null, connectionLost: false });
    } catch (err) {
      next = ({ run }) => ({ run, error: run ? null : err.message, connectionLost: Boolean(run) });
    }
    if (idRef.current === id) setState(next);
  }, [id]);

  const { run } = state;
  const isChanging = Boolean(run && (isActive(run) || (run.check && isActive(run.check))));
  usePolling(refresh, watching, isChanging);
  return { ...state, refresh };
}
