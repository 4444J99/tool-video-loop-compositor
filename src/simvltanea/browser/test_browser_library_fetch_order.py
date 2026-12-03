"""Library clips are fetched on demand as panels need them, never all up front (issue 166).

The Studio's fetch queue (``createFetchQueue``) is checked in Node with scripted fetch tasks, and a real
library page is checked in headless Chromium: the panels' clips are requested first, and a clip fetched
for the next shuffle never starts while a panel is still waiting for its own.
"""
from __future__ import annotations

import unittest

from simvltanea.browser import test_browser_studio as studio_tests

QUEUE = r'''
const S = require(process.argv[1]);
let input = '';
process.stdin.on('data', chunk => { input += chunk; }).on('end', async () => {
  const out = {};
  const tick = () => new Promise(resolve => setTimeout(resolve, 0));
  function scripted(queue, log) {
    const gates = new Map();
    const run = (key, priority) => {
      let release; const gate = new Promise(resolve => { release = resolve; });
      gates.set(key, release);
      return queue.run(key, async () => { log.push(`start ${key}`); await gate; log.push(`end ${key}`); return key; }, priority);
    };
    return {run, release: key => gates.get(key)()};
  }

  // 1. Panels go first, in the order they asked, ahead of spares queued before them; spares then wait
  //    until no panel clip is loading.
  {
    const q = S.createFetchQueue(2), log = [], s = scripted(q, log);
    s.run('p0', 'panel'); s.run('p00', 'panel');
    s.run('spare-a', 'spare'); s.run('spare-b', 'spare');
    s.run('p1', 'panel'); s.run('p2', 'panel'); s.run('p3', 'panel');
    await tick();
    out.firstStarted = log.slice();
    out.firstState = q.state();
    for (const key of ['p0', 'p00', 'p1', 'p2', 'p3']) { s.release(key); await tick(); await tick(); }
    out.afterPanels = log.slice();
    s.release('spare-a'); s.release('spare-b'); await tick(); await tick();
    out.finalState = q.state();
  }

  // 2. A spare already downloading keeps its slot, but no new spare starts beside a loading panel.
  {
    const q = S.createFetchQueue(2), log = [], s = scripted(q, log);
    s.run('spare-a', 'spare'); s.run('p1', 'panel'); s.run('spare-b', 'spare');
    await tick();
    out.runningSpare = log.slice();
    s.release('spare-a'); await tick(); await tick();
    out.afterSpare = log.slice();
    s.release('p1'); await tick(); await tick();
    out.afterPanel = log.slice();
  }

  // 3. A queued spare that a panel comes to need is promoted ahead of the other spares.
  {
    const q = S.createFetchQueue(1), log = [], s = scripted(q, log);
    s.run('p0', 'panel'); s.run('spare-a', 'spare'); s.run('spare-b', 'spare');
    await tick();
    out.promoted = q.promote('spare-b');
    out.promotedAgain = q.promote('spare-b');
    out.promotedMissing = q.promote('nothing');
    s.release('p0'); await tick(); await tick();
    out.promotedOrder = log.slice();
  }

  // 4. Results and failures reach their callers; a bad priority is refused.
  {
    const q = S.createFetchQueue(2);
    out.value = await q.run('x', async () => 42, 'panel');
    out.failure = await q.run('y', async () => { throw new Error('boom'); }, 'spare').catch(error => error.message);
    try { q.run('z', async () => 0, 0); out.badPriority = 'accepted'; } catch (error) { out.badPriority = error.message; }
    out.idle = q.state();
  }
  // 5. Promoting an already-active spare blocks the next spare until it finishes.
  {
    const q = S.createFetchQueue(2), log = [], s = scripted(q, log);
    s.run('spare-a', 'spare'); s.run('spare-b', 'spare'); s.run('spare-c', 'spare');
    await tick(); out.activePromoted = q.promote('spare-a');
    s.release('spare-b'); await tick(); await tick();
    out.whilePromotedActive = log.slice();
    s.release('spare-a'); await tick(); await tick();
    out.afterPromoted = log.slice(); s.release('spare-c'); await tick(); await tick();
  }
  process.stdout.write(JSON.stringify(out));
});
'''


class FetchQueueTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = studio_tests.node(QUEUE, {})

    def test_panel_clips_start_first_in_panel_order(self):
        self.assertEqual(self.out['firstStarted'], ['start p0', 'start p00'])
        self.assertEqual([job['key'] for job in self.out['firstState']['queued']],
                         ['p1', 'p2', 'p3', 'spare-a', 'spare-b'])
        starts = [line for line in self.out['afterPanels'] if line.startswith('start')]
        self.assertEqual(starts, ['start p0', 'start p00', 'start p1', 'start p2', 'start p3',
                                  'start spare-a', 'start spare-b'])
        self.assertLess(self.out['afterPanels'].index('end p3'), self.out['afterPanels'].index('start spare-a'),
                        'a spare started while a panel clip was still loading')
        self.assertEqual(self.out['finalState'], {'active': 0, 'activePanels': 0, 'queued': []})

    def test_no_new_spare_starts_beside_a_loading_panel(self):
        self.assertEqual(self.out['runningSpare'], ['start spare-a', 'start p1'])
        self.assertNotIn('start spare-b', self.out['afterSpare'])
        self.assertEqual(self.out['afterPanel'][-1], 'start spare-b')

    def test_a_queued_spare_a_panel_needs_is_promoted(self):
        self.assertEqual((self.out['promoted'], self.out['promotedAgain'], self.out['promotedMissing']),
                         (True, False, False))
        self.assertEqual(self.out['promotedOrder'], ['start p0', 'end p0', 'start spare-b'])

    def test_results_failures_and_refusals(self):
        self.assertEqual(self.out['value'], 42)
        self.assertEqual(self.out['failure'], 'boom')
        self.assertEqual(self.out['badPriority'], 'unknown fetch priority 0')
        self.assertEqual(self.out['idle'], {'active': 0, 'activePanels': 0, 'queued': []})

    def test_an_active_spare_promoted_for_a_panel_blocks_queued_spares(self):
        self.assertTrue(self.out['activePromoted'])
        self.assertNotIn('start spare-c', self.out['whilePromotedActive'])
        self.assertEqual(self.out['afterPromoted'][-1], 'start spare-c')


class LibraryFetchOrderBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        studio_tests.StudioLibraryTests.setUpClass.__func__(cls)

    @classmethod
    def tearDownClass(cls):
        studio_tests.StudioLibraryTests.tearDownClass.__func__(cls)

    open = studio_tests.StudioLibraryTests.open
    roll = studio_tests.StudioLibraryTests.roll
    snapshot = studio_tests.StudioLibraryTests.snapshot
    showing = studio_tests.StudioLibraryTests.showing
    playing = studio_tests.StudioLibraryTests.playing
    prefetched = studio_tests.StudioLibraryTests.prefetched
    clip_requests = studio_tests.StudioLibraryTests.clip_requests
    settled = studio_tests.StudioLibraryTests.settled
    tap = studio_tests.StudioLibraryTests.tap

    def test_the_panels_clips_are_requested_first_and_the_library_is_never_fetched_whole(self):
        page = self.open(query='?seed=424242')
        expected = self.roll(424242)
        self.showing(page, expected['ids'])
        library = self.prefetched(page)
        requested = self.clip_requests(page)
        count = len(expected['ids'])
        self.assertEqual(sorted(requested[:count]), sorted(expected['ids']))
        self.assertTrue(set(requested[count:]) <= set(library['prefetch']))
        self.assertLess(len(set(requested)), studio_tests.LIBRARY_CLIPS)
        self.assertEqual(library['queue'], {'active': 0, 'activePanels': 0, 'queued': []})

    def test_a_shuffle_fetches_its_panels_ahead_of_any_spare(self):
        # A shuffle before the prefetch settles: the new roll's panel clips must not queue behind spares.
        page = self.open(query='?seed=99&evolve=0')
        first = self.roll(99)
        self.showing(page, first['ids'])
        self.prefetched(page)
        page.evaluate('''() => {
          window.fetchStarts=[];
          const fetch=window.fetch;
          window.fetch=function(url,...rest){
            const text=String(url);
            if(text.includes('/library/clips/')){
              const queue=SimvltaneaStudio.snapshot().library.queue;
              fetchStarts.push({id:text.split('/').pop().slice(0,12),panelsWaiting:queue.queued.filter(j=>j.priority==='panel').length});
            }
            return fetch.call(this,url,...rest);
          };
        }''')
        self.tap(page, '#shuffle')
        page.wait_for_function('s => SimvltaneaStudio.snapshot().seed !== s', arg=99)
        after = self.settled(page)
        self.showing(page, after['selection'])
        self.prefetched(page)
        starts = page.evaluate('fetchStarts')
        prefetch = self.snapshot(page)['library']['prefetch']
        selection = set(after['selection'])
        spare_starts = [index for index, start in enumerate(starts) if start['id'] not in selection]
        panel_starts = [index for index, start in enumerate(starts) if start['id'] in selection]
        if spare_starts and panel_starts:
            self.assertGreater(min(spare_starts), max(panel_starts),
                               f'a spare clip was fetched before a panel clip: {starts}')
        self.assertTrue({start['id'] for start in starts} <= selection | set(prefetch))


if __name__ == '__main__':
    unittest.main()
