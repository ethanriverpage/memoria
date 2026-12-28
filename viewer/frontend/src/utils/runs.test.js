import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  canUploadAgain, describeActivity, describeCounts, describeOutcome, describeStatus, explainOutcome,
  getRunName, groupProblems,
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
