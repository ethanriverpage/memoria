/**
 * Helpers for searching all messages.
 */

const ENTITIES = { '&lt;': '<', '&gt;': '>', '&quot;': '"', '&#x27;': "'", '&amp;': '&' };

// Text to show before the first match, so that the match is in view
const CONTEXT_LENGTH = 24;

/**
 * Split a result's HTML from the API into plain text parts, to show without using HTML.
 * @param {string} highlight - Escaped text with <mark> tags
 * @returns {Array<{text: string, match: boolean}>}
 */
export function parseHighlight(highlight) {
  // Every second part is a match
  return highlight.split(/<\/?mark>/).map((part, index) => ({
    text: part.replace(/&(?:lt|gt|quot|#x27|amp);/g, (entity) => ENTITIES[entity]),
    match: index % 2 === 1,
  })).filter(({ text }) => text);
}

/** Like parseHighlight, but starts shortly before the first match. */
export function getSnippet(highlight) {
  const [first, ...rest] = parseHighlight(highlight);
  if (!first || first.match || !rest.length) return first ? [first, ...rest] : [];
  const characters = [...first.text];
  if (characters.length <= CONTEXT_LENGTH) return [first, ...rest];
  // Leave out a word that would be cut off, unless it is all there is
  const end = characters.slice(-CONTEXT_LENGTH).join('');
  const text = end.replace(/^\S*\s+(?=\S)/, '');
  return [{ text: `…${text}`, match: false }, ...rest];
}

/**
 * The first or last moment of a day in the local time zone, as the API uses UTC.
 * @param {string} day - YYYY-MM-DD
 * @returns {string|null} ISO 8601 time, or null if there is no valid day
 */
export function getDayBoundary(day, end = false) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(day || '')) return null;
  const date = new Date(`${day}T${end ? '23:59:59.999' : '00:00:00'}`);
  return Number.isNaN(date.getTime()) ? null : date.toISOString();
}

/**
 * Make a fetchPage for usePagedList from an API that has cursors instead of offsets.
 * @param {function} fetchWithCursor - Fetches {items, total, next_cursor} for {limit, cursor}
 */
export function pageByCursor(fetchWithCursor) {
  const cursors = new Map([[0, null]]);
  return async ({ limit, offset }) => {
    const cursor = cursors.get(offset);
    // The last page has no cursor for another one
    if (offset > 0 && !cursor) return { items: [], total: offset };
    const data = await fetchWithCursor({ limit, cursor });
    cursors.set(offset + data.items.length, data.next_cursor);
    return data;
  };
}
