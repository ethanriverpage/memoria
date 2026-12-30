import assert from 'node:assert/strict';
import test from 'node:test';

import { describeEmpty, describeLeftOut, isVisual, listDetails } from './issues.js';

const NOTHING = { total: 0, has_checks: true, unchecked: [], is_reading: false };

test('no issues is only said after a check of everything', () => {
  assert.equal(describeEmpty(NOTHING).title, 'No issues');
  for (const change of [{ has_checks: false }, { unchecked: ['a'] }, { is_reading: true }]) {
    assert.notEqual(describeEmpty({ ...NOTHING, ...change }).title, 'No issues');
  }
  assert.equal(describeEmpty({ ...NOTHING, has_checks: false }).title, 'Nothing processed yet');
  assert.equal(describeEmpty(NOTHING, true).title, 'No matches');
  assert.equal(describeEmpty({ ...NOTHING, total: 1 }), null);
});

test('files that were left out on purpose', () => {
  const accounts = [
    { left_out: { thumbnail: 2, hidden: 1 } }, { left_out: { thumbnail: 1 } }, { left_out: null },
  ];
  assert.deepEqual(describeLeftOut(accounts), { total: 4, detail: '3 thumbnails, 1 hidden file' });
  assert.deepEqual(describeLeftOut(undefined), { total: 0, detail: '' });
});

test('only files that are there have a picture', () => {
  assert.equal(isVisual({ has_file: true, media_type: 'video' }), true);
  assert.equal(isVisual({ has_file: false, media_type: 'image' }), false);
  assert.equal(isVisual({ has_file: true, media_type: 'audio' }), false);
});

test('unknown details are left out', () => {
  const file = { name: 'a.jpg', export: null, folder: '', file_date: null, size: null };
  assert.deepEqual(listDetails(file, String), [['Name', 'a.jpg']]);
});
