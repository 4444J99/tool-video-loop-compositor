'use strict';
const assert = require('node:assert/strict');
const {samplingUnavailable, otherFailedChecks} = require('./verify_webkit_sustained.js');

const short = {checks: {enoughSamples: false}};
const stalled = {checks: {enoughSamples: true, decodedProgress: false}};
const phases = Array(5).fill(short);
assert.equal(samplingUnavailable(phases), true);
assert.equal(samplingUnavailable(phases.slice(1)), false);
for (const other of [stalled, undefined, {}]) {
  assert.equal(samplingUnavailable([...phases.slice(1), other]), false);
}

// Mixed: a starved phase that also failed playback still asks for a second capture, and is named.
const mixed = {name: 'seeded', checks: {completed: true, enoughSamples: false, decodedProgress: false, noErrors: false}};
assert.equal(samplingUnavailable([mixed, ...phases.slice(1)]), true);
assert.deepEqual(otherFailedChecks([mixed, ...phases.slice(1)]), ['seeded decodedProgress', 'seeded noErrors']);
assert.deepEqual(otherFailedChecks(phases), []);
