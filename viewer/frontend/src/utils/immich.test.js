import assert from 'node:assert/strict';
import test from 'node:test';
import { getConcurrencyOptions, getConnectionState } from './immich.js';

const values = (current) => getConcurrencyOptions(current).map(({ value }) => value);

test('offers the number of uploads that is set, also an unusual one', () => {
  assert.deepEqual(values(4), ['1', '2', '4', '8', '16']);
  assert.deepEqual(values(6), ['1', '2', '4', '6', '8', '16']);
});

test('a key from the environment can not be changed on the page', () => {
  const state = (configured, ...names) => (
    getConnectionState({ configured, from_environment: names }));
  assert.equal(state(false), 'form');
  assert.equal(state(false, 'url'), 'form');
  assert.equal(state(true), 'connected');
  assert.equal(state(true, 'url'), 'connected');
  assert.equal(state(true, 'url', 'key'), 'environment');
  assert.equal(state(false, 'key'), 'incomplete');
});
