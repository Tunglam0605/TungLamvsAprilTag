import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';

// Import as an ES module independent of the host package.json mode.
const path = new URL('../../src/tunglam_apriltag/web_assets/ptz-motion.js', import.meta.url);
const source = await readFile(path, 'utf8');
const {PtzMotion} = await import(`data:text/javascript;base64,${Buffer.from(source).toString('base64')}`);

test('release waits for the in-flight move then stops, with no renewal', async () => {
  const calls = [];
  let finishMove;
  const motion = new PtzMotion(async (action, vector) => {
    calls.push({action, vector});
    if (action === 'move') await new Promise(resolve => { finishMove = resolve; });
  });
  motion.start({pan: 0.4, tilt: 0});
  await new Promise(resolve => setImmediate(resolve));
  const stopped = motion.stop();
  assert.deepEqual(calls.map(c => c.action), ['move']);
  finishMove();
  await stopped;
  assert.deepEqual(calls.map(c => c.action), ['move', 'stop']);
  assert.equal(motion.active, false);
});

test('movement failure clears intent, reports error and attempts stop', async () => {
  const calls = [];
  const errors = [];
  const motion = new PtzMotion(async action => {
    calls.push(action);
    if (action === 'move') throw new Error('camera unreachable');
  }, error => errors.push(error.message));
  motion.start({pan: -0.4, tilt: 0});
  await new Promise(resolve => setTimeout(resolve, 30));
  assert.equal(motion.active, false);
  assert.deepEqual(calls, ['move', 'stop']);
  assert.deepEqual(errors, ['camera unreachable']);
});

test('renewal follows acknowledgement and stops after release', async () => {
  const calls = [];
  const motion = new PtzMotion(async action => { calls.push(action); }, () => {}, 10);
  motion.start({pan: 0, tilt: 0.4});
  await new Promise(resolve => setTimeout(resolve, 35));
  await motion.stop();
  const count = calls.length;
  await new Promise(resolve => setTimeout(resolve, 30));
  assert.ok(calls.filter(a => a === 'move').length >= 2);
  assert.equal(calls.at(-1), 'stop');
  assert.equal(calls.length, count);
});

test('a second direction is queued behind the previous stop', async () => {
  const calls = [];
  const motion = new PtzMotion(async (action, vector) => { calls.push([action, vector?.pan]); });
  motion.start({pan: -0.4, tilt: 0});
  await new Promise(resolve => setImmediate(resolve));
  const stopped = motion.stop();
  motion.start({pan: 0.4, tilt: 0});
  await stopped;
  await new Promise(resolve => setImmediate(resolve));
  await motion.stop();
  assert.deepEqual(calls, [['move', -0.4], ['stop', undefined], ['move', 0.4], ['stop', undefined]]);
});
