import { useState, useRef, useCallback, useEffect } from 'react';

const PAGE_SIZE = 50;
// The most items the API returns at once
const MAX_PAGE_SIZE = 100;

const EMPTY = {
  items: [], total: 0, loaded: 0, loading: true, loadingMore: false, error: null, moreError: null,
};

/** Add a page to a list, leaving out items that moved onto it from an earlier page. */
function appendItems(items, page) {
  const known = new Set(items.map((item) => item.id));
  return [...items, ...page.filter((item) => !known.has(item.id))];
}

/**
 * Load a list page by page.
 *
 * Only the latest request changes the list, so a slow answer for earlier
 * filters can't replace the current ones.
 *
 * An error of the first page or a refresh is in `error`, of a later page in `moreError`.
 *
 * @param {function} fetchPage - Fetches {items, total} for {limit, offset}. The
 *   list starts over when this function changes, so wrap it in useCallback.
 * @param {number} refreshKey - Change this to reload the loaded items in place
 */
export function usePagedList(fetchPage, refreshKey) {
  const [list, setList] = useState(EMPTY);
  const listRef = useRef(list);
  const requestRef = useRef(null);

  const run = useCallback(async (before, fetchChanges, onError) => {
    const request = {};
    requestRef.current = request;
    const update = (changes) => {
      if (requestRef.current !== request) return;
      listRef.current = { ...listRef.current, ...changes };
      setList(listRef.current);
    };

    update({ error: null, moreError: null, loading: false, loadingMore: false, ...before });
    let changes;
    try {
      changes = await fetchChanges();
    } catch (err) {
      changes = onError(err);
    }
    update({ loading: false, loadingMore: false, ...changes });
    if (requestRef.current === request) requestRef.current = null;
  }, []);

  useEffect(() => {
    run(
      EMPTY,
      async () => {
        const data = await fetchPage({ limit: PAGE_SIZE, offset: 0 });
        return { items: data.items, total: data.total, loaded: data.items.length };
      },
      (err) => ({ error: err.message })
    );
    return () => {
      requestRef.current = null;
    };
  }, [fetchPage, run]);

  const loadMore = useCallback(() => {
    const { items, loaded, total } = listRef.current;
    if (requestRef.current || loaded >= total) return;
    run(
      { loadingMore: true },
      async () => {
        const data = await fetchPage({ limit: PAGE_SIZE, offset: loaded });
        return {
          items: appendItems(items, data.items),
          // An empty page means the list got shorter: stop there
          total: data.items.length ? data.total : loaded,
          loaded: loaded + data.items.length,
        };
      },
      (err) => {
        console.error('Failed to load more items:', err);
        return { moreError: err.message };
      }
    );
  }, [fetchPage, run]);

  // Reload what is loaded, keeping it on screen (and the scroll position) meanwhile
  const refresh = useCallback(() => {
    const wanted = Math.max(listRef.current.loaded, PAGE_SIZE);
    return run(
      { loading: listRef.current.items.length === 0 },
      async () => {
        let items = [];
        let loaded = 0;
        let total = 0;
        do {
          const limit = Math.min(wanted - loaded, MAX_PAGE_SIZE);
          const data = await fetchPage({ limit, offset: loaded });
          if (!data.items.length) break;
          items = appendItems(items, data.items);
          loaded += data.items.length;
          total = data.total;
        } while (loaded < Math.min(wanted, total));
        return { items, loaded, total };
      },
      (err) => ({ error: err.message })
    );
  }, [fetchPage, run]);

  const refreshKeyRef = useRef(refreshKey);
  useEffect(() => {
    if (refreshKeyRef.current !== refreshKey) {
      refreshKeyRef.current = refreshKey;
      refresh();
    }
  }, [refreshKey, refresh]);

  return { ...list, hasMore: list.loaded < list.total, loadMore, refresh };
}

export default usePagedList;
