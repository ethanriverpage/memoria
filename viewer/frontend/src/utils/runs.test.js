import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  announceCheck, announceCopies, canRun, canUploadAgain, chooseDefaults, countParts, describeActivity, describeCheck,
  describeCopies, describeCounts, describeExportFiles, describeExportMessages, describeOutcome, describeStatus,
  describeTask, explainOutcome, getCheckKind, getRunName, groupFiles, groupProblems, isChanging,
  listCheckDetails, listCopiesLeft,
} from './runs.js';

const makeRun = (fields = {}, progress = {}) => ({
  state: 'succeeded',
  exports: ['a'],
  upload_result: 'not_requested',
  started_at: '2026-01-01T00:00:00Z',
  ...fields,
  progress: {
    current: null,
    uploads: [],
    files: { succeeded: 1200, failed: 0, total: 1200 },
    ...progress,
  },
});

test('a run without upload', () => {
  assert.equal(describeOutcome(makeRun()), 'Processed 1,200 files');
  assert.deepEqual(describeStatus(makeRun()), { label: 'Processed', icon: 'check', tone: 'success' });
  assert.deepEqual(explainOutcome(makeRun()), []);
});

test('a complete upload', () => {
  const run = makeRun({ upload_result: 'complete' });
  assert.equal(describeOutcome(run), 'Upload complete');
  assert.deepEqual(explainOutcome(run), []);
  assert.equal(describeStatus(run).tone, 'success');
});

test('a problem with the upload never looks like a success', () => {
  for (const [result, words] of [
    ['incomplete', 'Upload incomplete'],
    ['not_attempted', 'Nothing was uploaded'],
  ]) {
    const run = makeRun({ upload_result: result, upload_reason: 'immich_auth_failed' });
    assert.equal(describeOutcome(run), words);
    assert.equal(describeStatus(run).icon, 'alert');
    assert.equal(describeStatus(run).tone, 'danger');
    assert.match(describeStatus(run).label, /upload/);
    assert.match(explainOutcome(run)[0], /Immich refused/);
  }
});

test('files that were left out are never a full success', () => {
  const uploads = [{ album: 'x', files: 76, status: 'succeeded' }];
  const files = { succeeded: 81, failed: 0, total: 81 };
  const run = makeRun(
    { upload: true, upload_result: 'complete', files_set_aside: 5 }, { files, uploads }
  );
  assert.equal(describeOutcome(run), 'Upload complete, 5 left out');
  assert.deepEqual(
    describeStatus(run), { label: 'Uploaded, 5 left out', icon: 'alert' }
  );
  const local = makeRun({ files_set_aside: 1 });
  assert.equal(describeOutcome(local), 'Processed 1,200 files, 1 set aside');
  assert.deepEqual(describeStatus(local), { label: 'Processed, 1 set aside', icon: 'alert' });
  const failed = makeRun({ upload: true, upload_result: 'incomplete', files_set_aside: 5 });
  assert.match(describeOutcome(failed), /^Upload incomplete, 5 left out$/);
  assert.equal(describeStatus(failed).tone, 'danger');
});

test('an unknown number of uploaded files is not made up', () => {
  const uploads = [{ album: 'x', files: null, status: 'succeeded' }];
  const run = makeRun({ upload_result: 'complete' }, { uploads });
  assert.equal(describeOutcome(run), 'Upload complete');
});

test('files that failed are in the sentence', () => {
  const run = makeRun({}, { files: { succeeded: 3, failed: 1, total: 4 } });
  assert.match(describeOutcome(run), /^Processed 3 of 4 files$/);
});

test('files that failed stay in the headline after an upload', () => {
  const run = makeRun({ upload_result: 'complete' }, { files: { succeeded: 3, failed: 1, total: 4 } });
  assert.equal(describeOutcome(run), 'Upload complete, 1 failed');
});

test('no files', () => {
  const files = { succeeded: 0, failed: 0, total: 0 };
  assert.equal(describeOutcome(makeRun({}, { files })), 'No files found');
  const run = makeRun({ upload_result: 'not_attempted' }, { files });
  assert.equal(describeOutcome(run), 'No files found');
});

test('runs that did not finish', () => {
  assert.equal(
    describeOutcome(makeRun({ state: 'cancelled', upload_result: 'incomplete' })),
    'Cancelled, upload incomplete'
  );
  assert.equal(
    describeOutcome(makeRun({ state: 'interrupted', upload_result: 'not_attempted' })),
    'Interrupted, nothing uploaded'
  );
  const waiting = { state: 'cancelled', started_at: null, upload_result: 'not_attempted' };
  assert.equal(describeOutcome(makeRun(waiting)), 'Cancelled before it started');
  assert.deepEqual(explainOutcome(makeRun({ ...waiting, upload_reason: 'run_not_finished' })), []);
});

test('uploading again', () => {
  const failed = {
    upload: true, upload_result: 'incomplete', upload_reason: 'upload_failed',
    upload_again: { status: 'available', albums: ['x'] },
  };
  assert.ok(canUploadAgain(makeRun(failed)));
  assert.match(explainOutcome(makeRun(failed))[0], /Immich reported an error/);
  const later = (fields) => makeRun({ ...failed, later_upload: makeRun(fields) });
  assert.ok(!canUploadAgain(later({ state: 'running' })));
  assert.ok(!canUploadAgain(later({ upload_result: 'complete' })));
  assert.ok(canUploadAgain(later({ state: 'failed', upload_result: 'incomplete' })));

  const gone = makeRun({ ...failed, upload_again: { status: 'output_missing', albums: [] } });
  assert.ok(!canUploadAgain(gone));
  assert.equal(explainOutcome(gone).at(-1), 'The output is gone.');
  assert.ok(!canUploadAgain(makeRun({ upload_again: null })));
});

test('a run that only uploads', () => {
  const uploads = [{ album: 'x', files: 76, status: 'succeeded' }];
  const files = { succeeded: 0, failed: 0, total: 0 };
  const make = (fields) => makeRun({ upload: true, upload_of: 'run_1', ...fields }, { files, uploads });
  const done = make({ upload_result: 'complete' });
  assert.equal(describeOutcome(done), 'Upload complete');
  assert.deepEqual(describeStatus(done), { label: 'Uploaded', icon: 'check', tone: 'success' });
  const some = make({ upload_result: 'complete', files_set_aside: 5 });
  assert.equal(describeOutcome(some), 'Upload complete, 5 left out');
  assert.deepEqual(describeStatus(some), { label: 'Uploaded, 5 left out', icon: 'alert' });
  const failed = make({ state: 'failed', reason: 'upload_failed', upload_result: 'incomplete' });
  assert.equal(describeOutcome(failed), 'Upload incomplete');
  assert.equal(describeStatus(failed).label, 'Upload incomplete');
  const refused = make({
    state: 'failed', reason: 'immich_unavailable', upload_result: 'not_attempted',
  });
  assert.equal(describeOutcome(refused), 'Nothing was uploaded');
  assert.equal(describeStatus(refused).label, 'Not uploaded');
  assert.equal(describeStatus(make({ state: 'running' })).label, 'Uploading');
  const gone = make({ state: 'failed', reason: 'output_missing', started_at: null });
  assert.equal(describeOutcome(gone), "Couldn't start");
});

test('new files and files that Immich already had', () => {
  const upload = (fields) => ({ album: 'x', files: 1, status: 'succeeded', ...fields });
  assert.equal(
    describeCounts([
      upload({ new: 3000, already_uploaded: 18000, in_trash: 0, unsupported: 0 }),
      upload({ new: 32, already_uploaded: 471, in_trash: 0, unsupported: 0 }),
    ]),
    '3,032 new, 18,471 already in Immich'
  );
  assert.equal(describeCounts([upload({ new: 0, in_trash: 2 })]), "0 new, 2 in Immich's trash");
  assert.equal(
    describeCounts([upload({ files: 6, new: 3, already_uploaded: 1, status: 'failed' })]),
    '3 new, 1 already in Immich, 2 not uploaded'
  );
  // Runs from before, and albums that were stopped before anything was counted
  assert.equal(describeCounts([upload({})]), null);
  assert.equal(describeCounts([upload({ new: 1 }), upload({})]), null);
  assert.equal(describeCounts([]), null);

  const files = { succeeded: 76, failed: 0, total: 76 };
  const uploads = [upload({ new: 0, already_uploaded: 76 })];
  const run = { upload: true, upload_result: 'complete' };
  assert.equal(
    describeOutcome(makeRun(run, { files, uploads })),
    'Upload complete'
  );
  assert.equal(
    describeOutcome(makeRun({ ...run, upload_of: 'run_1' }, { files, uploads })),
    'Upload complete'
  );
});

test('unknown reasons still make a sentence', () => {
  assert.equal(describeOutcome(makeRun({ state: 'failed', reason: 'new' })), 'The run failed');
});

test('a failed run says whether anything was processed', () => {
  const failed = { state: 'failed', reason: 'exports_failed' };
  assert.equal(describeOutcome(makeRun(failed)), "Some data couldn't be processed");
  const files = { succeeded: 0, failed: 0, total: 0 };
  assert.equal(describeOutcome(makeRun(failed, { files })), "The data couldn't be processed");
});

test('activity', () => {
  const current = { processor: 'iMessage', action: 'Copying files', done: 3, total: null };
  const run = makeRun({ state: 'running' }, { current });
  assert.deepEqual(describeActivity(run), {
    title: 'iMessage: Copying files', done: 3, total: null, announcement: 'Processing iMessage',
  });
  const uploads = [{ album: 'x', status: 'running' }];
  assert.equal(describeActivity(makeRun({ state: 'running' }, { uploads })).title, 'Uploading to x');
  assert.equal(describeActivity({ ...run, cancelling: true }).title, 'Stopping');
});

test('names and problems', () => {
  assert.equal(getRunName({ exports: ['a', 'b', 'c'] }), 'a and 2 more');
  assert.deepEqual(
    groupProblems([
      { kind: 'failed_export', reason: 'x', count: 2, processors: ['A'] },
      { kind: 'failed_export', reason: 'y', count: 3, processors: ['A'] },
      { kind: 'failed_file', reason: 'x', count: 2, processors: ['A', 'B'] },
    ]),
    [
      { reason: 'x', count: 4, processors: ['A', 'B'], hasFiles: true },
      { reason: 'y', count: 3, processors: ['A'], hasFiles: false },
    ]
  );
});

const makeCheck = (status, counts, fields = {}) => ({
  state: 'finished',
  status,
  reason: null,
  counts: counts && {
    found: 0, missing: 0, in_trash: 0, unsupported: 0, unreadable: 0, not_in_album: 0, album_unknown: 0, ...counts,
  },
  ...fields,
});

test('results of a check', () => {
  const title = (...args) => describeCheck(makeCheck(...args)).title;
  assert.equal(title('complete', { found: 18471 }), 'All 18,471 files are in Immich');
  assert.equal(title('complete', { found: 1 }), 'The file is in Immich');
  assert.equal(title('missing', { found: 5, missing: 3 }), '3 files are missing in Immich');
  assert.equal(title('missing', { missing: 1 }), '1 file is missing in Immich');
  assert.equal(
    title('complete', { found: 9, in_trash: 1 }), '9 of 10 files are in Immich, 1 is in its trash'
  );
  assert.equal(
    title('complete', { unsupported: 4 }), 'There are no files of a type that Immich takes'
  );
});

test('lists say how many files are missing', () => {
  const label = (fields) => {
    const status = describeStatus(makeRun({ upload: true, files_missing: 3, ...fields }));
    assert.deepEqual([status.icon, status.tone], ['alert', 'danger']);
    return status.label;
  };
  assert.equal(label({ upload_result: 'complete' }), 'Uploaded, 3 missing');
  // More important than files that were left out
  assert.equal(label({ upload_result: 'complete', files_set_aside: 5 }), 'Uploaded, 3 missing');
  assert.equal(label({ upload_result: 'complete', files_missing: 1200 }), 'Uploaded, 1,200 missing');
  assert.equal(label({ upload_result: 'incomplete' }), 'Processed, 3 missing');
  assert.equal(label({ state: 'failed', upload_result: 'incomplete' }), 'Failed, 3 missing');
  const again = { upload_of: 'run_1' };
  assert.equal(label({ ...again, upload_result: 'complete' }), 'Uploaded, 3 missing');
  assert.equal(label({ ...again, state: 'failed', upload_result: 'incomplete' }), 'Upload incomplete, 3 missing');
  assert.equal(label({ ...again, state: 'cancelled', upload_result: 'incomplete' }), 'Cancelled, 3 missing');
  const uploading = makeRun({ ...again, state: 'running', files_missing: 3 });
  assert.equal(describeStatus(uploading).label, 'Uploading');
});

test("couldn't check never looks like missing files or a success", () => {
  for (const check of [
    makeCheck('unchecked', null, { reason: 'immich_unavailable' }),
    makeCheck('unchecked', { found: 5, unreadable: 2 }, { reason: 'files_unreadable' }),
    makeCheck(null, null, { state: 'failed', reason: 'output_missing' }),
    makeCheck(null, null, { state: 'cancelled' }),
    makeCheck(null, null, { state: 'interrupted', reason: 'site_was_stopped' }),
  ]) {
    const { title, icon, tone } = describeCheck(check);
    assert.match(title, /Couldn't check|before it finished|didn't finish/);
    assert.doesNotMatch(title, /missing/);
    assert.deepEqual([icon, tone], ['close', undefined]);
    const run = makeRun({ upload: true, upload_result: 'complete', upload_again: null, check });
    assert.deepEqual(explainOutcome(run), []);
  }
});

test('missing files can be uploaded again, also after a complete upload', () => {
  const check = makeCheck('missing', { found: 5, missing: 3 });
  const run = makeRun({
    upload: true,
    upload_result: 'complete',
    check,
    files_missing: 3,
    files_expected: 8,
    upload_again: { status: 'available', albums: ['x'], missing: 3 },
  });
  assert.equal(canUploadAgain(run), true);
  assert.deepEqual(explainOutcome(run), []);
  const complete = { state: 'succeeded', upload_result: 'complete' };
  assert.equal(canUploadAgain({ ...run, later_upload: complete }), true);
  const uploading = { ...run, later_upload: { state: 'running' } };
  assert.equal(canUploadAgain(uploading), false);
  const gone = { ...run, upload_again: { status: 'output_missing', missing: 3 } };
  assert.equal(canUploadAgain(gone), false);
  assert.deepEqual(explainOutcome(gone), ['The output is gone.']);
});

test('the headline starts with missing files', () => {
  const files = { succeeded: 81, failed: 0, total: 81 };
  const uploads = [{ album: 'x', files: 76, status: 'succeeded', new: 76, already_uploaded: 0 }];
  const make = (fields) => makeRun({
    upload: true, upload_result: 'complete', files_missing: 3, files_expected: 76, ...fields,
  }, { files, uploads });
  const run = make({ files_set_aside: 5 });
  assert.equal(describeOutcome(run), '3 of 76 files are missing in Immich');
  const cancelled = { state: 'cancelled', upload_result: 'incomplete' };
  assert.equal(describeOutcome(make(cancelled)), '3 of 76 files are missing in Immich');
  assert.equal(describeOutcome(make({ files_missing: 1 })), '1 of 76 files is missing in Immich');
  assert.equal(describeOutcome(make({ files_missing: 76 })), 'All 76 files are missing in Immich');
  assert.equal(
    describeOutcome(make({ files_missing: 1, files_expected: 1 })), 'The file is missing in Immich'
  );
  assert.equal(describeOutcome(make({ files_missing: 0 })), 'Upload complete');
});

test('what else a check found', () => {
  const list = (counts) => listCheckDetails(makeCheck('', counts).counts)
    .map(({ label, count }) => `${label}: ${count}`);
  assert.deepEqual(list({ found: 5 }), []);
  assert.deepEqual(
    list({ found: 5, missing: 1, in_trash: 2, unreadable: 3, not_in_album: 4, unsupported: 6 }),
    [
      "In Immich's trash: 2", "Couldn't be read: 3",
      'Not in the album: 4', "Of a type that Immich doesn't take: 6",
    ]
  );
});

const makeCopies = (counts, fields = {}) => ({
  state: 'finished',
  reason: null,
  expected: null,
  started_at: '2026-01-01T00:00:00Z',
  counts: counts && { files: 9, in_immich: 9, extra: 0, moved: 0, left: {}, ...counts },
  ...fields,
});

test('copies that were found or moved', () => {
  const describe = (...args) => describeCopies(makeCopies(...args));
  assert.equal(describe({ extra: 1200 }).title, '1,200 copies can be moved to the trash');
  assert.equal(describe({ extra: 1 }).title, '1 copy can be moved to the trash');
  assert.equal(describe({}).title, 'No copies to move');
  assert.deepEqual(describe({ extra: 3, moved: 3 }, { expected: 3 }), {
    title: '3 copies moved to the trash of Immich', icon: 'check', tone: 'success',
  });
  // Nothing was moved, so this is about the new number
  assert.equal(
    describe({ extra: 4 }, { expected: 3, reason: 'copies_changed' }).title,
    '4 copies can be moved to the trash'
  );
});

test('moving copies never looks like a success if it was not', () => {
  const describe = (...args) => describeCopies(makeCopies(...args));
  const partial = describe({ extra: 3, moved: 1 }, { expected: 3 });
  assert.deepEqual(
    [partial.title, partial.icon, partial.tone],
    ['1 of 3 copies moved to the trash of Immich', 'alert', undefined]
  );
  for (const state of ['cancelled', 'interrupted']) {
    const { tone, detail } = describe(null, { state, expected: 3 });
    assert.equal(tone, undefined);
    assert.match(detail, /may be in the trash/);
    assert.equal(describe(null, { state }).detail, undefined);
    // Cancelled while it was waiting
    assert.equal(describe(null, { state, expected: 3, started_at: null }).detail, undefined);
  }
  assert.equal(describe(null, { state: 'failed', expected: 3 }).title, "Couldn't move the copies");
});

test('copies that stay, by reason', () => {
  assert.deepEqual(listCopiesLeft({ left: { other_time: 2, live_photo: 0, marked: 1 } }), [
    { label: 'From another minute', count: 2 },
    { label: 'Favorite, archived, stacked, edited or rated', count: 1 },
  ]);
  assert.deepEqual(listCopiesLeft(undefined), []);
});

test('a run is followed while its copies are looked for', () => {
  assert.equal(isChanging(makeRun({ is_cleaning_up: true })), true);
  assert.equal(isChanging(makeRun({ is_cleaning_up: false })), false);
  const running = makeCopies(null, { state: 'running', current: { done: 1, total: 9 } });
  assert.equal(announceCopies(running), 'Looking for copies');
  assert.equal(announceCopies({ ...running, expected: 3 }), 'Moving copies to the trash');
  assert.equal(announceCopies(null), '');
});

test('files by folder', () => {
  assert.deepEqual(groupFiles(['a/b/1.jpg', 'a/b/2.jpg', 'x.pdf', 'x.pdf']), [
    { folder: 'a/b', files: [{ name: '1.jpg', count: 1 }, { name: '2.jpg', count: 1 }] },
    { folder: '', files: [{ name: 'x.pdf', count: 2 }] },
  ]);
});

test('the files that a check is about', () => {
  const kind = (status, counts) => getCheckKind(makeCheck(status, counts));
  assert.equal(kind('missing', { missing: 1, unreadable: 2 }), 'missing');
  assert.equal(kind('unchecked', { unreadable: 2 }), 'unreadable');
  assert.equal(kind('unchecked', null), null);
  assert.equal(kind('complete', { found: 1 }), null);
});

test('a check is announced without its progress', () => {
  const running = { state: 'running', current: { action: 'x', done: 1, total: 9 } };
  assert.equal(announceCheck(running), 'Checking the archive');
  assert.equal(announceCheck({ ...running, cancelling: true }), 'Stopping the check');
  assert.equal(announceCheck(makeCheck('complete', { found: 2 })), 'All 2 files are in Immich');
  assert.equal(announceCheck(null), '');
});

const makeMessages = (fields = {}) => ({
  state: 'succeeded', added: 1204, skipped: 0, failed: 0, contacts_added: 0, ...fields,
});

test('a run that only adds messages', () => {
  const make = (messages, fields = {}) => makeRun({
    process: false, state: messages.state || 'succeeded', messages: makeMessages(messages), ...fields,
  });
  assert.equal(describeOutcome(make({})), '1,204 added');
  assert.deepEqual(
    describeStatus(make({})), { label: '1,204 added', icon: 'check', tone: 'success' }
  );
  assert.equal(describeOutcome(make({ added: 0 })), 'Nothing new');
  assert.equal(describeOutcome(make({ added: 0, contacts_added: 1 })), '1 contact added');
  assert.equal(describeOutcome(make({ failed: 2 })), '1,204 added, 2 failed');
  assert.equal(describeStatus(make({ failed: 2 })).tone, undefined);
  assert.equal(
    describeOutcome(make({ state: 'failed' }, { reason: 'import_failed' })),
    "Couldn't add it to the viewer"
  );
  assert.equal(describeStatus(make({ state: 'failed' })).tone, 'danger');
  assert.equal(describeOutcome(make({ state: 'cancelled' })), 'Cancelled');
  assert.equal(
    describeOutcome(make({ state: 'cancelled' }, { started_at: null })),
    'Cancelled before it started'
  );
  assert.equal(describeTask(make({})), 'Add to the viewer');
  assert.equal(getRunName({ exports: [] }), 'Import');
});

test('neither part of a run hides how the other one went', () => {
  const make = (messages, fields) => makeRun({
    process: true, messages: makeMessages(messages), ...fields,
  });
  const importFailed = make({ state: 'failed' }, { upload: true, upload_result: 'complete' });
  assert.equal(describeOutcome(importFailed), 'Upload complete, not added to the viewer');
  assert.equal(describeStatus(importFailed).label, 'Processed, uploaded, not added to the viewer');
  assert.equal(describeStatus(importFailed).tone, 'danger');

  const filesFailed = make({}, { state: 'failed', reason: 'not_enough_space' });
  assert.equal(describeOutcome(filesFailed), "Couldn't process the files, added to the viewer");
  assert.equal(describeStatus(filesFailed).label, 'Processing failed, added to the viewer');
  assert.equal(describeStatus(filesFailed).tone, 'danger');

  const gone = { state: 'failed', reason: 'export_unavailable' };
  assert.equal(describeOutcome(make(gone, { ...gone, started_at: null })), "Couldn't start");
  assert.equal(describeStatus(make(gone, gone)).label, 'Failed');

  const uploadFailed = make({}, { upload: true, upload_result: 'incomplete' });
  assert.equal(describeOutcome(uploadFailed), 'Upload incomplete');
  assert.equal(describeStatus(uploadFailed).tone, 'danger');
  assert.equal(describeStatus(make({}, {})).label, 'Processed');
  assert.equal(
    describeOutcome(make({ state: 'cancelled' }, { state: 'cancelled' })), 'Cancelled'
  );
});

test('adding messages is an activity', () => {
  const current = { phase: 'importing', done: 50, total: 40 };
  const run = makeRun({ state: 'running', messages: makeMessages({ state: 'running', current }) });
  assert.deepEqual(describeActivity(run), {
    title: 'Adding to the viewer', done: 50, total: 50, announcement: 'Adding to the viewer',
  });
  run.messages.current = { phase: 'finalizing', done: 50, total: 40 };
  assert.equal(describeActivity(run).title, 'Finishing up');
  assert.equal(describeActivity(run).total, undefined);
  assert.equal(describeStatus(run).label, 'Adding to the viewer');
  run.messages.state = 'succeeded';
  assert.equal(describeActivity(run).title, 'Preparing');
});

test('the messages of an export', () => {
  const label = (added, messages, platform = 'imessage') => describeExportMessages({
    platforms: [platform], added, is_complete: added !== null, last_run: messages && { messages: makeMessages(messages) },
  }).label;
  assert.equal(label(null), 'Not added');
  assert.equal(label(1500), '1,500 added'); // Before imports were runs
  assert.equal(label(1500, { added: 0 }), '1,500 added');
  assert.equal(label(0, { added: 0 }), 'Nothing new'); // Another export had them all
  assert.equal(label(20, { state: 'cancelled' }), '20 added, cancelled');
  assert.equal(label(20, { state: 'failed' }), 'Failed');
  assert.equal(label(null, {}), 'Not added'); // All data was deleted since then
  assert.equal(label(7, null, 'contacts'), 'Not added');
  assert.equal(label(7, {}, 'contacts'), 'Added');

  // It was added before the viewer could show photos
  const older = describeExportMessages({
    platforms: ['google_chat', 'google_photos'], added: 20, is_complete: false, last_run: null,
  });
  assert.deepEqual(older, { label: '20 added, more available' });
});

test('messages that failed are never hidden', () => {
  const messages = makeMessages({ added: 400, failed: 3 });
  assert.deepEqual(
    describeExportMessages({ platforms: ['imessage'], added: 400, is_complete: true, last_run: makeRun({ messages }) }),
    { label: '400 added, 3 failed', icon: 'alert' }
  );
  const run = makeRun({ process: true, messages });
  assert.equal(describeStatus(run).label, 'Processed, 3 not added to the viewer');
  assert.equal(describeStatus(run).icon, 'alert');
  assert.match(describeOutcome(run), /, 3 not added to the viewer$/);
});

test('a run that only adds contacts', () => {
  const make = (fields) => makeRun({
    exports: ['contacts.vcf'], process: false, messages: makeMessages({ added: 0, ...fields }),
  });
  assert.equal(describeOutcome(make({ contacts_added: 2 })), '2 contacts added');
  assert.equal(describeOutcome(make({ contacts_updated: 1 })), '1 contact updated');
  assert.equal(describeOutcome(make({})), 'No new contacts');
  assert.equal(describeTask(make({})), 'Add contacts');
});

test('the files of an export wait for its messages', () => {
  const make = (state) => makeRun({ state: 'running', messages: makeMessages({ state }) });
  assert.equal(describeExportFiles(make('running')).label, 'Waiting');
  assert.equal(describeExportFiles(make('failed')).label, 'Running');
  assert.equal(describeExportFiles(null).label, 'Not processed');
});

test('what is preselected for a run', () => {
  const both = { messages: { platforms: ['imessage'], added: null, is_complete: false }, can_process: true };
  const all = { messages: true, process: true, upload: false };
  assert.deepEqual(chooseDefaults([both], undefined, true), all);
  const added = { ...both, messages: { platforms: ['imessage'], added: 5, is_complete: true } };
  assert.deepEqual(chooseDefaults([added], undefined, true), { ...all, messages: false });
  assert.deepEqual(chooseDefaults([{ ...added, last_run: { state: 'succeeded' } }], undefined, true), all);
  assert.deepEqual(
    chooseDefaults([{ messages: null, can_process: true }], undefined, true), { ...all, messages: false }
  );
  const wanted = { messages: false, process: true, upload: true };
  assert.deepEqual(chooseDefaults([both], wanted, true), wanted);
  assert.equal(chooseDefaults([both], wanted, false).upload, false);
  assert.equal(countParts(1, 3), '1 of 3 exports');
  assert.equal(countParts(3, 3), null);
});

test('an upload of videos that got their overlay on the site', () => {
  const run = makeRun({
    id: 'run_1', upload_of: 'run_1', exports: [], upload: true, upload_result: 'complete',
  });
  assert.equal(getRunName(run), 'Matched Snapchat videos');
  assert.equal(describeTask(run), 'Upload');
  assert.equal(describeTask({ ...run, id: 'run_2' }), 'Upload again');
  assert.equal(getRunName({ exports: [] }), 'Import');
});

test('files that are not accounted for are never a plain success', () => {
  const run = {
    state: 'succeeded', upload_result: 'not_requested', exports: ['a'], process: true,
    progress: { files: { succeeded: 5, failed: 0, total: 5 } }, files_unaccounted: 2,
  };
  assert.deepEqual(describeStatus(run), { label: 'Processed, 2 not accounted for', icon: 'alert' });
  assert.equal(describeOutcome(run), 'Processed 5 files, 2 not accounted for');
  const unreadable = { ...run, files_unaccounted: 0, folders_unreadable: 1 };
  assert.equal(describeStatus(unreadable).label, 'Processed, 1 folder unreadable');
});

test('exports can run once it is known what is in them', () => {
  assert.equal(canRun({ messages: null, can_process: true, is_checking: false }), true);
  assert.equal(canRun({ messages: {}, can_process: false }), true);
  assert.equal(canRun({ messages: null, can_process: false }), false);
  assert.equal(canRun({ messages: null, can_process: true, is_checking: true }), false);
});
