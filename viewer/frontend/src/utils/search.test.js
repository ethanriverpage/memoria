import assert from 'node:assert/strict';
import { test } from 'node:test';
import { getDayBoundary, getSnippet, pageByCursor, parseHighlight } from './search.js';

test('highlights become plain text', () => {
  assert.deepEqual(parseHighlight('a &lt;b&gt;<mark>noon</mark> &amp;lt; it&#x27;s'), [
    { text: 'a <b>', match: false },
    { text: 'noon', match: true },
    { text: " &lt; it's", match: false },
  ]);
  // A message about tags, not a match
  assert.deepEqual(parseHighlight('&lt;mark&gt;'), [{ text: '<mark>', match: false }]);
});

test('snippets start near the first match', () => {
  assert.deepEqual(getSnippet('see <mark>noon</mark>')[0].text, 'see ');
  const [before, match] = getSnippet(`${'word '.repeat(20)}<mark>noon</mark> after`);
  assert.equal(before.text, '…word word word word ');
  assert.deepEqual(match, { text: 'noon', match: true });
  assert.equal(getSnippet(`${'x'.repeat(50)}<mark>noon</mark>`)[0].text, `…${'x'.repeat(24)}`);
  // Found, but not marked
  assert.equal(getSnippet('x'.repeat(50))[0].text.length, 50);
  assert.deepEqual(getSnippet(''), []);
});

test('days are in the local time zone', () => {
  assert.equal(getDayBoundary('2024-02-01'), new Date(2024, 1, 1).toISOString());
  assert.equal(
    getDayBoundary('2024-02-01', true), new Date(2024, 1, 1, 23, 59, 59, 999).toISOString());
  for (const day of ['', null, 'soon', '2024-13-01']) assert.equal(getDayBoundary(day), null);
});

test('pages by cursor', async () => {
  const pages = { start: ['a', 'b'], next: ['c'] };
  const fetchPage = pageByCursor(async ({ cursor }) => ({
    items: pages[cursor || 'start'], total: 4, next_cursor: cursor ? null : 'next',
  }));
  assert.deepEqual((await fetchPage({ limit: 2, offset: 0 })).items, ['a', 'b']);
  assert.deepEqual((await fetchPage({ limit: 2, offset: 2 })).items, ['c']);
  // A message was deleted meanwhile, so there are fewer than expected
  assert.deepEqual(await fetchPage({ limit: 2, offset: 3 }), { items: [], total: 3 });
  assert.deepEqual((await fetchPage({ limit: 2, offset: 0 })).items, ['a', 'b']);
});
