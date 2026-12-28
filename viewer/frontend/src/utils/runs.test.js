import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  announceCheck, canUploadAgain, describeActivity, describeCheck, describeCounts, describeOutcome,
  describeStatus, explainOutcome, getRunName, groupProblems, listCheckDetails,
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
  assert.equal(describeOutcome(makeRun()), 'Processed 1,200 files without uploading them.');
  assert.deepEqual(describeStatus(makeRun()), { label: 'Processed', icon: 'check', tone: 'success' });
  assert.deepEqual(explainOutcome(makeRun()), []);
});

test('a complete upload counts each album once', () => {
  const uploads = ['x', 'x', 'y'].map((album) => ({ album, files: 400, status: 'succeeded' }));
  const run = makeRun({ upload_result: 'complete' }, { uploads });
  assert.equal(describeOutcome(run), 'Processed 1,200 files and uploaded them to 2 albums.');
  assert.equal(describeStatus(run).tone, 'success');
});

test('a problem with the upload never looks like a success', () => {
  for (const [result, words] of [
    ['incomplete', 'but the upload is incomplete'],
    ['not_attempted', 'but nothing was uploaded'],
  ]) {
    const run = makeRun({ upload_result: result, upload_reason: 'immich_auth_failed' });
    assert.equal(describeOutcome(run), `Processed 1,200 files, ${words}.`);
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
  assert.equal(
    describeOutcome(run),
    'Processed 81 files and uploaded 76 of them to 1 album. 5 were left out because of problems.'
  );
  assert.deepEqual(
    describeStatus(run), { label: 'Uploaded, 5 left out', icon: 'alert' }
  );
  const local = makeRun({ files_set_aside: 1 });
  assert.equal(
    describeOutcome(local),
    'Processed 1,200 files without uploading them. 1 was set aside because of a problem.'
  );
  assert.deepEqual(describeStatus(local), { label: 'Processed, 1 set aside', icon: 'alert' });
  assert.match(explainOutcome(local)[0], /failed-processing/);
  const failed = makeRun({ upload: true, upload_result: 'incomplete', files_set_aside: 5 });
  assert.match(describeOutcome(failed), /upload is incomplete\. 5 were left out/);
  assert.equal(describeStatus(failed).tone, 'danger');
});

test('an unknown number of uploaded files is not made up', () => {
  const uploads = [{ album: 'x', files: null, status: 'succeeded' }];
  const run = makeRun({ upload_result: 'complete' }, { uploads });
  assert.equal(describeOutcome(run), 'Processed 1,200 files and uploaded them to 1 album.');
});

test('files that failed are in the sentence', () => {
  const run = makeRun({}, { files: { succeeded: 3, failed: 1, total: 4 } });
  assert.match(describeOutcome(run), /^Processed 3 of 4 files/);
});

test('no files', () => {
  const files = { succeeded: 0, failed: 0, total: 0 };
  assert.equal(describeOutcome(makeRun({}, { files })), 'Found no files to process.');
  const run = makeRun({ upload_result: 'not_attempted' }, { files });
  assert.equal(describeOutcome(run), 'Found no files to process, so nothing was uploaded.');
});

test('runs that did not finish', () => {
  const partial = { output_is_partial: true };
  assert.equal(
    describeOutcome(makeRun({ state: 'cancelled', upload_result: 'incomplete' })),
    'The run was cancelled before it finished, and the upload is incomplete.'
  );
  assert.equal(
    describeOutcome(makeRun({ state: 'interrupted', upload_result: 'not_attempted' })),
    'The run was interrupted before it finished, and nothing was uploaded.'
  );
  for (const state of ['cancelled', 'interrupted', 'failed']) {
    assert.match(explainOutcome(makeRun({ state, ...partial })).at(-1), /only partial/);
  }
  const waiting = { state: 'cancelled', started_at: null, upload_result: 'not_attempted' };
  assert.equal(describeOutcome(makeRun(waiting)), 'The run was cancelled before it started.');
  assert.deepEqual(explainOutcome(makeRun({ ...waiting, upload_reason: 'run_not_finished' })), []);
});

test('uploading again', () => {
  const failed = {
    upload: true, upload_result: 'incomplete', upload_reason: 'upload_failed',
    upload_again: { status: 'available', albums: ['x'] },
  };
  assert.ok(canUploadAgain(makeRun(failed)));
  assert.match(explainOutcome(makeRun(failed))[0], /then upload again\.$/);
  const later = (fields) => makeRun({ ...failed, later_upload: makeRun(fields) });
  assert.ok(!canUploadAgain(later({ state: 'running' })));
  assert.ok(!canUploadAgain(later({ upload_result: 'complete' })));
  assert.ok(canUploadAgain(later({ state: 'failed', upload_result: 'incomplete' })));

  const gone = makeRun({ ...failed, upload_again: { status: 'output_missing', albums: [] } });
  assert.ok(!canUploadAgain(gone));
  assert.match(explainOutcome(gone)[0], /then run this export again\.$/);
  assert.match(explainOutcome(gone)[1], /no longer in the output folder/);
  assert.ok(!canUploadAgain(makeRun({ upload_again: null })));
});

test('a run that only uploads', () => {
  const uploads = [{ album: 'x', files: 76, status: 'succeeded' }];
  const files = { succeeded: 0, failed: 0, total: 0 };
  const make = (fields) => makeRun({ upload: true, upload_of: 'run_1', ...fields }, { files, uploads });
  const done = make({ upload_result: 'complete' });
  assert.equal(describeOutcome(done), 'Uploaded 76 files to 1 album.');
  assert.deepEqual(describeStatus(done), { label: 'Uploaded', icon: 'check', tone: 'success' });
  const some = make({ upload_result: 'complete', files_set_aside: 5 });
  assert.equal(
    describeOutcome(some),
    'Uploaded 76 files to 1 album. 5 were left out because of problems.'
  );
  assert.deepEqual(describeStatus(some), { label: 'Uploaded, 5 left out', icon: 'alert' });
  const failed = make({ state: 'failed', reason: 'upload_failed', upload_result: 'incomplete' });
  assert.equal(describeOutcome(failed), 'The upload is incomplete.');
  assert.equal(describeStatus(failed).label, 'Upload incomplete');
  const refused = make({
    state: 'failed', reason: 'immich_unavailable', upload_result: 'not_attempted',
  });
  assert.equal(describeOutcome(refused), 'Nothing was uploaded.');
  assert.equal(describeStatus(refused).label, 'Not uploaded');
  assert.equal(describeStatus(make({ state: 'running' })).label, 'Uploading');
  const gone = make({ state: 'failed', reason: 'output_missing', started_at: null });
  assert.equal(describeOutcome(gone), 'The upload could not start because the output is gone.');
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
    'Processed 76 files, and the upload is complete: 0 new, 76 already in Immich.'
  );
  assert.equal(
    describeOutcome(makeRun({ ...run, upload_of: 'run_1' }, { files, uploads })),
    'The upload is complete: 0 new, 76 already in Immich.'
  );
});

test('unknown reasons still make a sentence', () => {
  assert.equal(describeOutcome(makeRun({ state: 'failed', reason: 'new' })), 'The run failed.');
});

test('a failed run says whether anything was processed', () => {
  const failed = { state: 'failed', reason: 'exports_failed' };
  assert.equal(describeOutcome(makeRun(failed)), 'Some of the data could not be processed.');
  const files = { succeeded: 0, failed: 0, total: 0 };
  assert.equal(describeOutcome(makeRun(failed, { files })), 'The data could not be processed.');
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
      { reason: 'x', count: 2, processors: ['A'] },
      { reason: 'y', count: 3, processors: ['A'] },
      { reason: 'x', count: 2, processors: ['A', 'B'] },
    ]),
    [{ reason: 'x', count: 4, processors: ['A', 'B'] }, { reason: 'y', count: 3, processors: ['A'] }]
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
  const advice = 'Upload again to send what is missing.';
  assert.equal(canUploadAgain(run), true);
  assert.ok(explainOutcome(run).includes(advice));
  const complete = { state: 'succeeded', upload_result: 'complete' };
  assert.equal(canUploadAgain({ ...run, later_upload: complete }), true);
  // Still known while the next check is under way
  const checking = { ...run, check: { state: 'running', counts: null }, earlier_check: check };
  assert.ok(explainOutcome(checking).includes(advice));
  const uploading = { ...run, later_upload: { state: 'running' } };
  assert.equal(canUploadAgain(uploading), false);
  assert.ok(!explainOutcome(uploading).includes(advice));
  // The reason of a failed upload already says what to do
  const failed = { ...run, upload_result: 'incomplete', upload_reason: 'upload_failed' };
  assert.equal(explainOutcome(failed).filter((text) => /upload again/i.test(text)).length, 1);
  const gone = { ...run, upload_again: { status: 'output_missing', missing: 3 } };
  assert.equal(explainOutcome(gone).filter((text) => /run (this|the) export again/i.test(text)).length, 1);
  // Such as exports that were processed together
  assert.ok(explainOutcome({ ...run, upload_again: null })
    .includes('Run this export again to send what is missing.'));
});

test('the headline starts with missing files', () => {
  const files = { succeeded: 81, failed: 0, total: 81 };
  const uploads = [{ album: 'x', files: 76, status: 'succeeded', new: 76, already_uploaded: 0 }];
  const make = (fields) => makeRun({
    upload: true, upload_result: 'complete', files_missing: 3, files_expected: 76, ...fields,
  }, { files, uploads });
  const run = make({ files_set_aside: 5 });
  assert.equal(describeOutcome(run), '3 of 76 files are missing in Immich.');
  assert.equal(
    explainOutcome(run)[0],
    'Processed 81 files, and the upload reported 76 new. 5 were left out because of problems.'
  );
  assert.equal(explainOutcome(make({ upload_of: 'run_1' }))[0], 'The upload reported 76 new.');
  assert.match(explainOutcome(make({ state: 'cancelled', upload_result: 'incomplete' }))[0], /was cancelled/);
  assert.equal(describeOutcome(make({ files_missing: 1 })), '1 of 76 files is missing in Immich.');
  assert.equal(describeOutcome(make({ files_missing: 76 })), 'All 76 files are missing in Immich.');
  assert.equal(
    describeOutcome(make({ files_missing: 1, files_expected: 1 })), 'The file is missing in Immich.'
  );
  assert.match(describeOutcome(make({ files_missing: 0 })), /the upload is complete/);
});

test('what else a check found', () => {
  const list = (counts) => listCheckDetails(makeCheck('', counts).counts)
    .map(({ label, count }) => `${label}: ${count}`);
  assert.deepEqual(list({ found: 5 }), []);
  assert.deepEqual(
    list({ found: 5, missing: 1, in_trash: 2, unreadable: 3, not_in_album: 4, unsupported: 6 }),
    [
      'In Immich: 5', "In Immich's trash: 2", "Couldn't be read: 3",
      'Not in the album of this export: 4', "Of a type that Immich doesn't take: 6",
    ]
  );
});

test('a check is announced without its progress', () => {
  const running = { state: 'running', current: { action: 'x', done: 1, total: 9 } };
  assert.equal(announceCheck(running), 'Checking the archive');
  assert.equal(announceCheck({ ...running, cancelling: true }), 'Stopping the check');
  assert.equal(announceCheck(makeCheck('complete', { found: 2 })), 'All 2 files are in Immich');
  assert.equal(announceCheck(null), '');
});
