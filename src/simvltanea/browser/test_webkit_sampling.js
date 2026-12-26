'use strict';
const assert = require('node:assert/strict');
const {samplingUnavailable} = require('./verify_webkit_sustained.js');

const short = {checks: {enoughSamples: false}};
const stalled = {checks: {enoughSamples: true, decodedProgress: false}};
const phases = Array(5).fill(short);
assert.equal(samplingUnavailable(phases), true);
assert.equal(samplingUnavailable(phases.slice(1)), false);
for (const other of [stalled, undefined, {}]) {
  assert.equal(samplingUnavailable([...phases.slice(1), other]), false);
}
