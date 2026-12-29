import assert from 'node:assert/strict';
import { test } from 'node:test';
import { chooseOverlay, describeOrigin, getMatches } from './overlays.js';

test('an overlay belongs to one video', () => {
  const chosen = chooseOverlay([undefined, undefined], 0, 1);
  assert.deepEqual(chosen, [1, undefined]);
  assert.deepEqual(chooseOverlay(chosen, 1, 1), [undefined, 1]);
  assert.deepEqual(chooseOverlay([null, undefined], 1, null), [null, null]);
});

test('every video needs a choice while there are overlays left', () => {
  assert.equal(getMatches([undefined, undefined], 2), null);
  assert.equal(getMatches([0, undefined], 2), null);
  assert.deepEqual(getMatches([0, null], 2), [0, null]);
  assert.deepEqual(getMatches([1, 0], 2), [1, 0]);
  assert.deepEqual(getMatches([undefined, 0], 1), [null, 0]);
  assert.deepEqual(getMatches([null, null], 2), [null, null]);
});

test('where videos are from', () => {
  const dm = { sender: 'bea', is_sender: false, conversation: 'bea', is_group: false };
  const group = { sender: 'bea', is_sender: false, conversation: 'Hiking', is_group: true };
  assert.equal(describeOrigin([dm]), 'bea');
  assert.equal(describeOrigin([group]), 'bea in Hiking');
  assert.equal(describeOrigin([{ ...group, conversation: null }]), 'bea in a group chat');
  const mine = [{ ...dm, is_sender: true }, { ...group, is_sender: true }];
  assert.equal(describeOrigin(mine), 'You to bea and Hiking');
});
