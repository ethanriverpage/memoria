import assert from 'node:assert/strict';
import test from 'node:test';
import {
  canApplyPreview, describeCaptionResult, describeCaptionWork, isCaptionJobActive,
} from './captions.js';

const job = (changes = {}) => ({
  action: 'preview',
  state: 'finished',
  match_names: false,
  changed: 0,
  message: null,
  ...changes,
  counts: { captions: 5, changes: 2, failed: 0, ...changes.counts },
});

test('says how a preview went', () => {
  assert.equal(describeCaptionResult(job()).title, '2 of 5 captions would change');
  assert.equal(
    describeCaptionResult(job({ counts: { changes: 0 } })).title, 'All captions are up to date');
  assert.equal(describeCaptionResult(job({ state: 'cancelled' })).title, 'Stopped');
});

test('says what was changed, also if it did not finish', () => {
  const apply = { action: 'apply', changed: 1 };
  assert.equal(describeCaptionResult(job(apply)).title, '1 caption changed');
  assert.equal(
    describeCaptionResult(job({ ...apply, state: 'cancelled' })).title,
    'Stopped, 1 caption changed');
  assert.deepEqual(
    describeCaptionResult(job({ ...apply, state: 'failed', message: 'Why.' })),
    { icon: 'alert', title: 'Failed, 1 caption changed', detail: 'Why.' });
  assert.equal(
    describeCaptionResult(job({ ...apply, counts: { failed: 3 } })).detail, '3 failed');
  assert.equal(
    describeCaptionResult(job({ ...apply, action: 'undo' })).title, '1 caption put back');
});

test('a job that never started has no action or counts', () => {
  const result = describeCaptionResult({ state: 'failed', message: 'Why.' });
  assert.equal(result.title, "Couldn't check captions");
});

test('knows what is going on', () => {
  assert.equal(describeCaptionResult(null), null);
  for (const state of ['starting', 'running', 'waiting']) {
    assert.ok(isCaptionJobActive(job({ state })));
    assert.equal(describeCaptionResult(job({ state })), null);
    assert.ok(describeCaptionWork(job({ state })));
  }
  assert.ok(!isCaptionJobActive(null));
});

test('applies only what was previewed', () => {
  assert.ok(canApplyPreview(job(), false));
  assert.ok(!canApplyPreview(job(), true));
  assert.ok(!canApplyPreview(job({ counts: { changes: 0 } }), false));
  assert.ok(!canApplyPreview(job({ action: 'apply' }), false));
  assert.ok(!canApplyPreview(job({ state: 'cancelled' }), false));
  assert.ok(!canApplyPreview(null, false));
});
