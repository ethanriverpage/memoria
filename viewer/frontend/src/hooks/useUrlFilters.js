import { useCallback, useEffect, useRef, useState } from 'react';

const SEARCH_DELAY = 300;

/**
 * Filters of a list, kept in sync with the URL. Text is searched for once typing pauses.
 *
 * @param {Object} urlFilters - Filters from the URL, with a `search` text
 * @param {function} onFiltersChange - Called with new filters to put in the URL
 * @returns {{filters: Object, setFilters: function, search: string, setSearch: function}}
 *   `setFilters` takes only what changes. `search` is the text as typed.
 */
export function useUrlFilters(urlFilters, onFiltersChange) {
  const [filters, setAllFilters] = useState(urlFilters);
  const [search, setSearch] = useState(urlFilters.search);
  // Filters that the URL has or had. Our own changes come back from the parent, maybe
  // after newer ones, and must not undo those.
  const knownRef = useRef(new WeakSet([urlFilters]));
  const filtersRef = useRef(filters);

  const setFilters = useCallback(
    (changes) => setAllFilters((prev) => ({ ...prev, ...changes })), []);

  useEffect(() => {
    if (search === filters.search) return;
    const timer = setTimeout(() => setFilters({ search }), SEARCH_DELAY);
    return () => clearTimeout(timer);
  }, [search, filters.search, setFilters]);

  useEffect(() => {
    filtersRef.current = filters;
    if (knownRef.current.has(filters)) return;
    knownRef.current.add(filters);
    onFiltersChange(filters);
  }, [filters, onFiltersChange]);

  // Follow links and the browser's back and forward buttons
  useEffect(() => {
    if (knownRef.current.has(urlFilters)) return;
    knownRef.current.add(urlFilters);
    const next = { ...filtersRef.current, ...urlFilters };
    if (JSON.stringify(next) === JSON.stringify(filtersRef.current)) return;
    knownRef.current.add(next);
    setAllFilters(next);
    setSearch(next.search);
  }, [urlFilters]);

  return { filters, setFilters, search, setSearch };
}

export default useUrlFilters;
