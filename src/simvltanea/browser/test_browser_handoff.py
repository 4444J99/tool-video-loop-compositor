"""Owned, bounded freshness/progress monitoring across one incoming handoff."""
from pathlib import Path
import subprocess
from simvltanea import subprocess_retry as retry
import unittest

RUN_JS_TIMEOUT_SECONDS = 120
LIVE = Path(__file__).with_name('browser.live.js')
FIXTURE = r'''
const assert=require('node:assert/strict');
const {Session}=require(process.argv[1]);
let wall=0,serial=0,plays=0;const jobs=new Map();
global.performance={now:()=>wall};global.document={hidden:false};
global.setTimeout=(fn,ms)=>{const id=++serial;jobs.set(id,{fn,at:wall+ms});return id};
global.clearTimeout=id=>jobs.delete(id);
const advance=ms=>{wall+=ms;for(let i=0;i<100;i++){
 const job=[...jobs].find(([,j])=>j.at<=wall);if(!job)return;
 jobs.delete(job[0]);job[1].fn();}throw Error('timer did not settle')};
const media=Object.assign(new EventTarget(),{currentSrc:'blob:incoming',currentTime:0,paused:false,seeking:false,
 readyState:4,error:null,requestVideoFrameCallback(){},play(){plays++;this.paused=false;return Promise.resolve()}});
const outgoing={url:'blob:outgoing'},incoming={url:'blob:incoming',sourceEpoch:1,media,decoded:{mediaTime:0}};
const node={id:'one',active:outgoing};const session=Object.create(Session.prototype);
Object.assign(session,{nodes:new Map([['one',node]]),disposed:false,running:true,generation:1,progressTimeoutMs:2000,
 primeTimeoutMs:1200,proofMaxGapMs:1234,fade:null,promotion:null});
const controller=new AbortController();
const state=session.watchHandoff(node,incoming,outgoing,controller.signal);
const frame=(t,ms=50)=>{wall+=ms;state.observe(wall,t)};
'''

# A short clip (duration .5) with decoded .05 and clock .45: the clock wraps to .10 (one counted
# advance, `wrap` is its wall time) and `present` is the pending decoded callback for the next frame.
SHORT_CLIP = r'''state.stop();let verified=false,feed,callback;
media.requestVideoFrameCallback=fn=>{callback=fn;return 1};media.cancelVideoFrameCallback=()=>{};
media.currentTime=0.45;media.duration=0.5;incoming.decoded={mediaTime:0.05};
session.watchStarvedProgress=(m,fn)=>{feed=fn;return()=>{}};
const result=session.playPromoted(incoming,controller.signal).then(value=>{verified=value});
await Promise.resolve();assert.equal(plays,1);
wall+=500;const wrap=wall;media.currentTime=0.10;feed(wrap,0.10);
await Promise.resolve();assert.equal(verified,false);
const present=callback;callback=null;
'''

REPLACEMENT = r'''
// Native media delivery is controlled; the production prime, freshness, fade,
// promotion and rollback methods run unchanged. This tests scheduling, not a
// claim about a native decoder's maximum latency on every machine.
state.stop();
const {FrameProgress}=require(process.argv[1]);
const flush=async()=>{for(let i=0;i<12;i++)await Promise.resolve()};
const beginReplacement=async({isRescue=true,frozen=true,duration=.2}={})=>{
  wall=850;session.clock={simTime:.85};
  const item={file:new Blob(['public clip']),sha256:'a'.repeat(64)},source='source-one';
  const residentIdentity={};
  const oldMedia=Object.assign(new EventTarget(),{currentSrc:'blob:outgoing',currentTime:0,
    paused:false,seeking:frozen,readyState:4,error:null,style:{opacity:'1'},dataset:{loopId:'one'},
    pause(){this.paused=true},removeAttribute(){this.currentSrc=''},load(){}});
  Object.assign(outgoing,{media:oldMedia,sourceEpoch:1,item,weight:1,presence:.42,
    presenceTarget:.42,spectralPriority:.7,enteredAt:0,residentIdentity,
    callbacks:10,decoded:{mediaTime:5.4},progress:new FrameProgress(true)});
  outgoing.progress.assign(outgoing.url,0);outgoing.progress.observe(0,5.4);
  outgoing.progress.setForeground(true,0,true);
  outgoing.loopSeek={id:'one',url:outgoing.url,epoch:1,attempt:{generation:1,
    decoded:5.4,progressed:!frozen,time:.63,strategy:'pause-seek-play'}};
  const callbacks=new Map();let frameId=0;
  Object.assign(media,{style:{opacity:'0'},dataset:{loopId:'one'},
    load(){this.currentSrc=this.src||''},pause(){this.paused=true},
    removeAttribute(){this.src='';this.currentSrc=''},
    requestVideoFrameCallback(fn){const id=++frameId;callbacks.set(id,fn);return id},
    cancelVideoFrameCallback(id){callbacks.delete(id)}});
  Object.assign(incoming,{progress:new FrameProgress(true),weight:0,presence:1,
    presenceTarget:null,spectralPriority:1,enteredAt:null,callbacks:0,decoded:null});
  Object.assign(node,{decks:[outgoing,incoming],media:oldMedia,item,source,
    residentIdentity,birthTime:12,audio:null,box:{style:{}},resting:false});
  let leases=0;
  Object.assign(session,{options:{nativeLoopSeekRecovery:false},audio:{context:null,enabled:false},
    sound:{enabled:false},sources:new Map(),events:[],effectsEnabled:false,
    proof:{},proofAt:Infinity,proofRetired:[],proofRetiredCount:0,proofMaxGapMs:0,
    gate:{async acquire(){assert.equal(leases++,0);return()=>{leases--}}},
    applyLayout(){},applyDeckEffects(){},notifyDeckAudio(){},notifyAudio(){},updateAudio(){},updateNodeAudio(){}});
  const rescue=isRescue?{outgoing,detail:{url:outgoing.url,sourceEpoch:1},
    assert(){assert.equal(node.active,outgoing);assert.equal(session.generation,1)},
    awaitGrace(){return Promise.resolve()}}:null;
  node.nativeRescue=rescue;
  let outcome;
  const pending=session.replacePrepared(node,item,source,controller.signal,duration,false,rescue,{urgent:isRescue})
    .then(()=>{outcome='committed'},error=>{outcome=error});
  await flush();assert.equal(node.phase,'PRIMING');
  const present=async(t,ms=0)=>{
    advance(ms);session.clock.simTime=wall/1000;media.currentTime=t;
    incoming.decoded={mediaTime:t};incoming.callbacks++;incoming.progress.observe(wall,t);
    incoming.handoff?.observe(wall,t);
    const ready=[...callbacks.values()];callbacks.clear();
    for(const callback of ready)callback(wall,{mediaTime:t});
    await flush();
  };
  const fresh=async()=>{
    // Recorded macOS overrun: last old frame -> first incoming frame1714ms,
    // fresh admission1915ms, retirement2133ms. Remove avoidable fade latency;
    // native CI must still prove the unchanged2000ms limit independently.
    advance(864);await present(0);
    assert.equal(session.fade,null);
    advance(0);await flush();await present(1/30,100);
    assert.equal(session.fade,null,'one incoming frame must not reveal a successor');
    await present(2/30,100);
    assert.ok(session.fade);assert.equal(node.active,outgoing);
  };
  const tick=async(ms)=>{advance(ms);session.clock.simTime=wall/1000;
    session.tick(session.clock.simTime,ms/1000);await flush()};
  return {fresh,present,tick,pending,rescue,item,source,get outcome(){return outcome},get leases(){return leases}};
};
'''


class HandoffMonitorTests(unittest.TestCase):
    def run_js(self, body, timeout=RUN_JS_TIMEOUT_SECONDS):
        # A failed assertion must end the process at once: promotion timers and pending play() promises
        # otherwise keep node alive and the test hangs instead of failing.
        try:
            result = retry.run(['node', '-e', FIXTURE + '\n(async()=>{' + body +
                                     "\nconsole.log('complete')})().catch(error=>{console.error(error);process.exit(1)});", str(LIVE)],
                                    capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired as error:
            self.fail(f'node script did not finish within {timeout}s: {error.stderr or ""}')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('complete', result.stdout)

    def test_run_js_fails_fast_when_an_assertion_throws_with_live_handles(self):
        # A short timeout makes a regression to a lingering process fail here as a timeout, not pass.
        with self.assertRaises(AssertionError) as raised:
            self.run_js("setInterval(()=>{},1000);new Promise(()=>{});assert.equal(1,2,'boom');", timeout=10)
        self.assertIn('boom', str(raised.exception))
        self.assertNotIn('did not finish', str(raised.exception))

    def test_run_js_reports_a_hung_script_as_a_failure(self):
        with self.assertRaises(AssertionError) as raised:
            self.run_js("setInterval(()=>{},1000);await new Promise(()=>{});", timeout=2)
        self.assertIn('did not finish', str(raised.exception))

    def test_delayed_frozen_rescue_uses_short_fade_and_still_proves_promoted_frames(self):
        self.run_js(REPLACEMENT + '''const r=await beginReplacement();await r.fresh();
await r.tick(51);
assert.ok(session.promotion,'fresh rescue must stop retaining the frozen picture for the full200ms fade');
assert.equal(node.active,outgoing);assert.equal(r.leases,1);
await r.present(.1,10);assert.equal(node.active,outgoing,'one promoted frame cannot commit');
await r.present(4/30,10);await r.pending;
assert.equal(r.outcome,'committed');assert.equal(node.active,incoming);assert.equal(r.leases,0);
assert.equal(node.item,r.item);assert.equal(node.source,r.source);assert.equal(node.birthTime,12);
assert.equal(r.rescue.committed,true);
const retired=session.proofRetired.find(row=>row.url==='blob:outgoing');
assert.ok(retired.maxGapMs<2000);assert.ok(retired.maxGapMs>=1900,'old gap must not be reset');
const receipt=session.events.find(event=>event.type==='native-loop-rescue-committed');
assert.equal(receipt.admissionChanges,2);assert.equal(receipt.promotionChanges,2);
assert.equal(receipt.admissionSeeking,false);assert.equal(receipt.promotionSeeking,false);
assert.equal(jobs.size,0);''')

    def test_short_rescue_fade_preserves_promotion_failure_rollback(self):
        self.run_js(REPLACEMENT + '''const r=await beginReplacement();await r.fresh();
media.play=()=>Promise.reject(new DOMException('Native playback refused','NotAllowedError'));
await r.tick(51);assert.ok(r.outcome,'failed promotion must settle after the shortened fade');await r.pending;
assert.equal(r.outcome.name,'NotAllowedError');assert.equal(node.active,outgoing);
assert.equal(node.media,outgoing.media);assert.equal(outgoing.url,'blob:outgoing');
assert.equal(outgoing.weight,1);assert.equal(incoming.url,null);assert.equal(r.leases,0);
assert.equal(session.events.some(event=>event.type==='native-loop-rescue-committed'),false);
assert.equal(jobs.size,0);''')

    def test_rescue_shortcut_preserves_ordinary_and_recovered_source_fades(self):
        for options, expected in (
            ('{isRescue:false,frozen:false,duration:1.2}', 1.2),
            ('{isRescue:false,frozen:true,duration:1.2}', .2),
            ('{isRescue:true,frozen:false,duration:.2}', .2),
        ):
            with self.subTest(options=options):
                self.run_js(REPLACEMENT + f'''const r=await beginReplacement({options});await r.fresh();
await r.tick(51);assert.ok(session.fade);assert.equal(session.fade.duration,{expected});
assert.equal(session.promotion,null);assert.equal(node.active,outgoing);
controller.abort();await r.pending;assert.equal(r.outcome.name,'AbortError');
assert.equal(node.active,outgoing);assert.equal(r.leases,0);assert.equal(jobs.size,0);''')

    def test_freshness_needs_two_distinct_nonseeking_frames_and_fulfilled_play(self):
        self.run_js('''let ready=false;state.ready.then(()=>{ready=true},()=>{});
advance(0);await Promise.resolve();assert.equal(plays,1);
media.seeking=true;frame(.1);frame(.2);await Promise.resolve();assert.equal(ready,false);
media.seeking=false;frame(.3);frame(.3);await Promise.resolve();assert.equal(ready,false);
frame(.4);await Promise.resolve();assert.equal(ready,true);state.stop();assert.equal(jobs.size,0);''')

    def test_deadline_crosses_fade_and_promotion_and_cancels_owned_waiters(self):
        self.run_js('''advance(0);await Promise.resolve();frame(.1);frame(.2);await state.ready;
state.visible=true;state.phase='fade';const finished=[];
session.fade={incoming,handoff:state,finish(error){finished.push(['fade',error.name]);session.fade=null}};
advance(400);state.phase='promotion';
session.promotion={deck:incoming,handoff:state,finish(error){finished.push(['promotion',error.name]);session.promotion=null}};
advance(400);assert.equal(state.error.name,'DeferredHandoffError');
assert.deepEqual(finished,[['fade','DeferredHandoffError'],['promotion','DeferredHandoffError']]);
assert.equal(session.handoff,null);assert.equal(incoming.handoff,null);assert.equal(jobs.size,0);
assert.equal(session.proofMaxGapMs,1234);frame(.3);assert.equal(jobs.size,0);''')

    def test_visible_pause_excludes_only_paused_time_from_existing_gap(self):
        self.run_js('''advance(0);await Promise.resolve();frame(.1);frame(.2);await state.ready;state.visible=true;
advance(300);session.running=false;session.generation++;state.pause();advance(10000);
assert.equal(state.error,null);session.running=true;session.generation++;state.resume();
advance(499);assert.equal(state.error,null);advance(1);assert.equal(state.error.name,'DeferredHandoffError');''')

    def test_pause_before_reveal_cancels_hidden_play_task_and_defers(self):
        self.run_js('''session.running=false;session.generation++;state.pause();
session.running=true;session.generation++;state.resume();advance(1000);
assert.equal(plays,0);assert.equal(state.error.name,'DeferredHandoffError');assert.equal(jobs.size,0);''')

    def test_abort_and_reused_epoch_cannot_run_late_hidden_play_or_frame(self):
        self.run_js('''controller.abort();incoming.sourceEpoch++;incoming.url='blob:reused';
advance(1000);frame(.1);assert.equal(plays,0);assert.equal(state.error.name,'AbortError');
assert.equal(incoming.url,'blob:reused');assert.equal(jobs.size,0);''')

    # A successor of 26 frames at 30 fps (the hosted #868 target) that is visible and then stops
    # presenting. The deferral must say where it stopped; it does not decide why it stopped.
    SHORT_SUCCESSOR = '''advance(0);await Promise.resolve();
incoming.item={asset:{fps:30}};media.duration=26/30;
const show=(n,ms=33)=>{media.currentTime=n/30;frame(n/30,ms)};
show(1);show(2);await state.ready;state.visible=true;state.phase='fade';
'''

    def test_successor_stalled_after_its_first_loop_seam_is_observed_as_a_wrap(self):
        self.run_js(self.SHORT_SUCCESSOR + '''for(let n=3;n<26;n++)show(n);
state.phase='promotion';show(0);show(1);media.currentTime=.1;
advance(799);assert.equal(state.error,null,'the progress budget is unchanged');advance(1);
assert.equal(state.error.name,'DeferredHandoffError');
assert.equal(state.error.message,'Incoming frames did not keep advancing');
const detail=state.error.detail;assert.equal(detail.phase,'promotion');assert.equal(detail.budgetMs,800);
assert.deepEqual(detail.incoming,{currentTime:.1,decoded:1/30,duration:26/30,paused:false,seeking:false,
 readyState:4,networkState:null,clock:null,played:true,lastProgressPhase:'promotion',reachedEnd:true,wrapped:true});
assert.equal(jobs.size,0);''')

    def test_successor_stalled_mid_clip_reports_no_seam(self):
        self.run_js(self.SHORT_SUCCESSOR + '''show(3);state.phase='promotion';advance(800);
const seen=state.error.detail.incoming;
assert.equal(seen.reachedEnd,false);assert.equal(seen.wrapped,false);assert.equal(seen.decoded,3/30);
assert.equal(seen.lastProgressPhase,'fade','progress stopped before promotion began');''')

    def test_successor_parked_on_its_end_frame_is_not_reported_as_wrapped(self):
        self.run_js(self.SHORT_SUCCESSOR + '''for(let n=3;n<26;n++)show(n);advance(800);
const seen=state.error.detail.incoming;assert.equal(seen.reachedEnd,true);assert.equal(seen.wrapped,false);''')

    def test_end_frame_already_decoded_when_monitoring_starts_counts_toward_the_wrap(self):
        self.run_js('''state.stop();incoming.item={asset:{fps:30}};media.duration=26/30;
incoming.decoded={mediaTime:25/30};const late=session.watchHandoff(node,incoming,outgoing,controller.signal);
advance(0);await Promise.resolve();wall+=33;late.observe(wall,0);wall+=33;late.observe(wall,1/30);await late.ready;
late.visible=true;advance(800);const seen=late.error.detail.incoming;
assert.equal(seen.reachedEnd,true);assert.equal(seen.wrapped,true);''')

    def test_clock_feed_ahead_of_a_decoded_callback_is_not_a_wrap(self):
        self.run_js('''state.stop();incoming.item={asset:{fps:30}};media.duration=1;let feed;
session.watchStarvedProgress=(m,fn)=>{feed=fn;return()=>{}};
const starved=session.watchHandoff(node,incoming,outgoing,controller.signal);
advance(0);await Promise.resolve();wall+=33;starved.observe(wall,.9);wall+=33;feed(wall,.97);await starved.ready;
starved.visible=true;wall+=33;starved.observe(wall,.94);advance(800);const seen=starved.error.detail.incoming;
assert.equal(seen.wrapped,false);assert.equal(seen.decoded,.94);assert.equal(seen.clock,.97);''')

    def test_unknown_frame_rate_and_unreadable_media_never_change_the_deferral(self):
        self.run_js('''advance(0);await Promise.resolve();media.duration=26/30;frame(.8);frame(.1);await state.ready;
state.visible=true;advance(800);const seen=state.error.detail.incoming;
assert.equal(seen.reachedEnd,null);assert.equal(seen.wrapped,null);''')
        self.run_js('''advance(0);await Promise.resolve();frame(.1);frame(.2);await state.ready;state.visible=true;
Object.defineProperty(media,'duration',{get(){throw Error('gone')}});advance(800);
assert.equal(state.error.name,'DeferredHandoffError');
assert.deepEqual(state.error.detail.incoming,{unread:'Error: gone'});assert.equal(jobs.size,0);''')

    def test_actual_decode_error_is_not_readiness_deferral(self):
        self.run_js('''advance(0);await Promise.resolve();media.error={code:3};media.dispatchEvent(new Event('error'));
assert.equal(state.error.name,'Error');assert.match(state.error.message,/decoded/);assert.equal(jobs.size,0);''')

    def test_decode_error_beats_simultaneous_pause_deferral(self):
        self.run_js('''media.error={code:3};session.running=false;state.pause();
assert.equal(state.error.name,'Error');assert.match(state.error.message,/decoded/);assert.equal(jobs.size,0);''')

    def test_changing_but_seeking_or_paused_frames_cannot_extend_freshness_forever(self):
        for mode in ('seeking', 'paused'):
            with self.subTest(mode=mode):
                self.run_js(f'''advance(0);await Promise.resolve();media.{mode}=true;
for(let i=1;i<=16;i++){{frame(i/30);advance(0)}}
assert.equal(state.error.name,'DeferredHandoffError');
assert.match(state.error.message,/did not become ready/);assert.equal(jobs.size,0);''')

    def test_healthy_visible_fade_can_exceed_freshness_budget_while_frames_advance(self):
        self.run_js('''advance(0);await Promise.resolve();frame(.1);frame(.2);await state.ready;
state.visible=true;state.phase='fade';
for(let i=1;i<=40;i++){frame(i/30+.2);advance(0)}
assert.equal(state.error,null);state.stop();assert.equal(jobs.size,0);''')

    def test_visible_fade_reasserts_play_once_when_reveal_stalls_webkit_frames(self):
        # WebKit can present the fresh hidden frames and then hold its picture at
        # the fade reveal until play() is requested on the now-visible element.
        # The original progress deadline is unchanged; a healthy frame or a
        # single paused deck never receives the extra request.
        self.run_js('''advance(0);await Promise.resolve();assert.equal(plays,1);
frame(.1,50);frame(.2,50);await state.ready;
media.play=()=>{plays++;media.paused=false;return Promise.resolve()};
state.visible=true;state.phase='fade';state.reveal();
advance(199);assert.equal(plays,1);assert.equal(state.error,null);
advance(1);assert.equal(plays,2);assert.equal(state.error,null);
frame(.3,50);advance(549);assert.equal(state.error,null);
state.stop();assert.equal(jobs.size,0);''')
        self.run_js('''advance(60);await Promise.resolve();frame(.1,20);frame(.2,20);await state.ready;
media.play=()=>{plays++;return Promise.resolve()};
state.visible=true;state.phase='fade';state.reveal();
advance(200);assert.equal(plays,2);
advance(599);assert.equal(state.error,null);
advance(1);assert.equal(state.error.name,'DeferredHandoffError');
assert.match(state.error.message,/did not keep advancing/);assert.equal(jobs.size,0);''')
        self.run_js('''advance(0);await Promise.resolve();frame(.1);frame(.2);await state.ready;
media.play=()=>{plays++;return Promise.resolve()};media.paused=true;
state.visible=true;state.phase='fade';state.reveal();advance(1000);
assert.equal(plays,1);assert.equal(state.error.name,'DeferredHandoffError');assert.equal(jobs.size,0);''')

    def test_visible_play_is_rearmed_when_a_frame_postpones_the_first_check(self):
        # A frame shortly after reveal must not disable the reassertion: the
        # check is rescheduled against the updated silence window, once, and the
        # progress deadline still decides at its original bound.
        self.run_js('''advance(0);await Promise.resolve();frame(.1,50);frame(.2,50);await state.ready;
media.play=()=>{plays++;media.paused=false;return Promise.resolve()};
state.visible=true;state.phase='fade';state.reveal();
advance(100);frame(.3,50);advance(100);assert.equal(plays,1);
advance(100);assert.equal(plays,2);assert.equal(state.error,null);
advance(1000);assert.equal(plays,2);assert.equal(state.error.name,'DeferredHandoffError');''')

    def test_visible_play_waits_out_a_loop_seam_seek_instead_of_giving_up(self):
        # Hosted Safari run 51517555387: a 26-frame successor reached its loop seam
        # inside the fade and was still seeking when the only check ran, so the
        # one request was never made. A seek postpones the request; it does not
        # cancel it, and the progress deadline is unchanged.
        self.run_js('''advance(0);await Promise.resolve();frame(.1,50);frame(.2,50);await state.ready;
state.visible=true;state.phase='fade';state.reveal();
media.seeking=true;advance(200);assert.equal(plays,1);
advance(100);assert.equal(plays,1,'never requested during the seek');
media.seeking=false;advance(50);assert.equal(plays,2);assert.equal(state.error,null);
advance(449);assert.equal(plays,2);assert.equal(state.error,null);
advance(1);assert.equal(state.error.name,'DeferredHandoffError');assert.equal(jobs.size,0);''')

    def test_seek_that_outlasts_the_deadline_or_the_fade_never_adds_a_play_request(self):
        self.run_js('''advance(0);await Promise.resolve();frame(.1,50);frame(.2,50);await state.ready;
state.visible=true;state.phase='fade';state.reveal();media.seeking=true;
for(let i=0;i<79;i++)advance(10);
assert.equal(state.error,null);advance(10);assert.equal(plays,1);
assert.equal(state.error.name,'DeferredHandoffError');assert.equal(jobs.size,0);''')
        # Promotion requests play itself; the postponed check must not repeat it.
        self.run_js('''advance(0);await Promise.resolve();frame(.1,50);frame(.2,50);await state.ready;
state.visible=true;state.phase='fade';state.reveal();media.seeking=true;advance(250);
state.phase='promotion';media.seeking=false;for(let i=0;i<54;i++)advance(10);
assert.equal(plays,1);assert.equal(state.error,null);advance(10);
assert.equal(state.error.name,'DeferredHandoffError');assert.equal(jobs.size,0);''')

    def test_silence_that_starts_late_in_the_fade_gets_one_promotion_play_and_the_original_deadline(self):
        # The last frame is 100 ms before the fade ends, so the visible check is
        # due during promotion, which has already requested play. Neither a pending
        # nor a fulfilled request may stand in for frames or move the deadline.
        for play in ('Promise.resolve()', 'new Promise(()=>{})'):
            with self.subTest(play=play):
                self.run_js(REPLACEMENT + f'''const r=await beginReplacement({{isRescue:false,frozen:false}});await r.fresh();
await r.tick(50);await r.tick(50);await r.present(.1);const lastFrame=wall;
let asked=[];media.play=()=>{{asked.push(wall);return {play}}};
await r.tick(50);await r.tick(51);assert.ok(session.promotion);assert.equal(asked.length,1);
await r.tick(lastFrame+799-wall);assert.equal(r.outcome,undefined);assert.equal(node.active,outgoing);
await r.tick(1);await r.pending;assert.equal(r.outcome.name,'DeferredHandoffError');
assert.equal(asked.length,1,'one request, made by promotion');
assert.equal(r.outcome.detail.phase,'promotion');assert.equal(node.active,outgoing);
assert.equal(outgoing.weight,1);assert.equal(r.leases,0);assert.equal(jobs.size,0);''')

    def test_late_visible_play_timer_never_requests_play_after_the_progress_deadline(self):
        # A stalled event loop runs both expired timers late, earliest due first.
        self.run_js('''advance(0);await Promise.resolve();frame(.1,50);frame(.2,50);await state.ready;
state.visible=true;state.phase='fade';state.reveal();wall+=810;
for(let i=0;i<100;i++){
 const job=[...jobs].filter(([,j])=>j.at<=wall).sort((a,b)=>a[1].at-b[1].at)[0];
 if(!job)break;
 jobs.delete(job[0]);job[1].fn();}
assert.equal(plays,1);assert.equal(state.error.name,'DeferredHandoffError');assert.equal(jobs.size,0);''')

    def test_late_second_frame_cannot_beat_delayed_freshness_timer(self):
        self.run_js('''advance(0);await Promise.resolve();frame(.1,700);frame(.2,150);
await Promise.resolve();assert.equal(state.error.name,'DeferredHandoffError');assert.equal(jobs.size,0);''')

    def test_late_play_resolution_cannot_beat_freshness_deadline_or_decode_error(self):
        self.run_js('''let release;media.play=()=>new Promise(resolve=>{release=resolve});advance(0);
frame(.1);frame(.2);wall=850;release();await Promise.resolve();
assert.equal(state.error.name,'DeferredHandoffError');assert.equal(jobs.size,0);''')
        self.run_js('''let release;media.play=()=>new Promise(resolve=>{release=resolve});advance(0);
frame(.1);frame(.2);media.error={code:3};release();await Promise.resolve();
assert.equal(state.error.name,'Error');assert.equal(jobs.size,0);''')

    def test_pending_hidden_play_has_bounded_freshness_even_with_frames(self):
        self.run_js('''media.play=()=>{plays++;return new Promise(()=>{})};advance(0);
for(let i=1;i<=16;i++){frame(i/30);advance(0)}
assert.equal(plays,1);assert.equal(state.error.name,'DeferredHandoffError');
assert.match(state.error.message,/play did not settle/);assert.equal(jobs.size,0);''')

    def test_owned_promotion_timeout_defers_but_play_rejection_stays_fatal(self):
        self.run_js('''advance(0);await Promise.resolve();frame(.1);frame(.2);await state.ready;
state.visible=true;state.phase='promotion';media.play=()=>new Promise(()=>{});
const result=session.playPromoted(incoming,controller.signal,state).catch(error=>error);
for(let i=1;i<=24;i++){frame(.2+i/30);advance(0)}
assert.equal((await result).name,'DeferredHandoffError');assert.equal(jobs.size,0);''')
        self.run_js('''advance(0);await Promise.resolve();frame(.1);frame(.2);await state.ready;
state.visible=true;state.phase='promotion';media.play=()=>Promise.reject(new DOMException('Refused','NotAllowedError'));
const result=await session.playPromoted(incoming,controller.signal,state).catch(error=>error);
assert.equal(result.name,'NotAllowedError');state.stop();assert.equal(jobs.size,0);''')

    def test_handoff_promotion_commits_on_presented_frames_while_play_stays_pending(self):
        # WebKit can leave the promotion play() promise pending on an incoming
        # that already settled play() during freshness while it keeps presenting
        # new frames. The pending promise must not defer the handoff (#874).
        self.run_js('''advance(0);await Promise.resolve();frame(.1);frame(.2);await state.ready;
state.visible=true;state.phase='promotion';
media.play=()=>new Promise(()=>{});
let callback,verified=false;
media.requestVideoFrameCallback=fn=>{callback=fn;return 1};
media.cancelVideoFrameCallback=()=>{callback=null};
const present=t=>{const fn=callback;callback=null;fn(wall,{mediaTime:t})};
const result=session.playPromoted(incoming,controller.signal,state).then(value=>{verified=value});
await Promise.resolve();present(.3);await Promise.resolve();
assert.equal(verified,false,'one presented frame cannot commit promotion');
present(.4);await Promise.resolve();
assert.equal(verified,false,'a pending play() keeps a short grace so a prompt refusal can still win');
wall+=600;present(.5);await Promise.resolve();assert.equal(verified,true);
await result;state.stop();assert.equal(jobs.size,0);''')

    def test_initial_promotion_timeout_without_outgoing_defers_for_retry(self):
        # No resident is displaced, so the stall is transient: it defers like a
        # handoff timeout and the studio may re-attempt the admission (#769).
        self.run_js('''state.stop();media.play=()=>new Promise(()=>{});
const result=session.playPromoted(incoming,controller.signal).catch(error=>error);advance(1200);
assert.equal((await result).name,'DeferredHandoffError');assert.equal(jobs.size,0);
// The deferral says which stall this was: play() never fulfilled and the clock stood still (#791).
const stall=(await result).detail.stall;assert.equal(stall.unread,undefined);
assert.equal(stall.played,false);assert.equal(stall.frames,0);assert.equal(stall.advanced,0);
assert.equal(stall.paused,false);assert.equal(stall.ready,4);''')

    def test_initial_promotion_reasserts_play_once_after_native_pause(self):
        self.run_js('''state.stop();let callback,verified=false;
media.requestVideoFrameCallback=fn=>{callback=fn;return 1};
media.cancelVideoFrameCallback=()=>{callback=null};
const present=t=>{const fn=callback;callback=null;fn(wall,{mediaTime:t})};
const result=session.playPromoted(incoming,controller.signal).then(value=>{verified=value});
await Promise.resolve();assert.equal(plays,1);
media.paused=true;media.dispatchEvent(new Event('pause'));
await Promise.resolve();if(plays!==2){controller.abort();await result.catch(()=>{});}
assert.equal(plays,2);assert.equal(media.paused,false);
present(.1);await Promise.resolve();assert.equal(verified,false);
present(.2);await result;assert.equal(verified,true);assert.equal(jobs.size,0);
media.paused=true;media.dispatchEvent(new Event('pause'));assert.equal(plays,2);''')

    def test_initial_promotion_pause_retry_keeps_clock_baseline_without_frame_callbacks(self):
        self.run_js('''state.stop();let verified=false;
media.requestVideoFrameCallback=undefined;media.readyState=4;media.currentTime=1;
const result=session.playPromoted(incoming,controller.signal).then(value=>{verified=value});
await Promise.resolve();assert.equal(plays,1);
media.paused=true;media.dispatchEvent(new Event('pause'));
await Promise.resolve();if(plays!==2){controller.abort();await result.catch(()=>{});}
assert.equal(plays,2);assert.equal(media.paused,false);
media.dispatchEvent(new Event('timeupdate'));await Promise.resolve();assert.equal(verified,false);
media.currentTime=1.1;media.dispatchEvent(new Event('timeupdate'));await Promise.resolve();assert.equal(verified,false);
media.currentTime=1.2;media.dispatchEvent(new Event('timeupdate'));await result;assert.equal(verified,true);''')

    def test_initial_promotion_pause_retry_keeps_clock_feed_baseline_with_frame_callbacks(self):
        # A starved page feeds the media clock even when frame callbacks exist. The retry
        # resets the decoded baseline but must not make an unchanged clock sample count.
        self.run_js('''state.stop();let verified=false,feed;
media.requestVideoFrameCallback=()=>1;media.cancelVideoFrameCallback=()=>{};media.currentTime=1;
session.watchStarvedProgress=(m,fn)=>{feed=fn;return()=>{}};
const result=session.playPromoted(incoming,controller.signal).then(value=>{verified=value});
await Promise.resolve();assert.equal(plays,1);
media.paused=true;media.dispatchEvent(new Event('pause'));
await Promise.resolve();if(plays!==2){controller.abort();await result.catch(()=>{});}
assert.equal(plays,2);assert.equal(media.paused,false);
feed(wall,1);await Promise.resolve();assert.equal(verified,false);
feed(wall,1.1);await Promise.resolve();assert.equal(verified,false);
feed(wall,1.2);await result;assert.equal(verified,true);''')

    def test_promotion_counts_one_advance_once_across_clock_feed_and_decoded_callback(self):
        # With frame callbacks the clock feed and decoded callbacks keep separate baselines
        # but share one frame count: the same new time seen by both is one advance.
        self.run_js('''state.stop();let verified=false,feed,callback;
media.requestVideoFrameCallback=fn=>{callback=fn;return 1};media.cancelVideoFrameCallback=()=>{};media.currentTime=1;
session.watchStarvedProgress=(m,fn)=>{feed=fn;return()=>{}};
const result=session.playPromoted(incoming,controller.signal).then(value=>{verified=value});
await Promise.resolve();assert.equal(plays,1);
feed(wall,1.1);const first=callback;callback=null;first(wall,{mediaTime:1.1});
await Promise.resolve();assert.equal(verified,false);
feed(wall,1.2);await result;assert.equal(verified,true);''')

    def test_promotion_ignores_stale_decoded_callback_behind_the_clock_feed(self):
        # The clock feed ran ahead to 1.1; a late decoded callback for 1.0 is not a second advance.
        self.run_js('''state.stop();let verified=false,feed,callback;
media.requestVideoFrameCallback=fn=>{callback=fn;return 1};media.cancelVideoFrameCallback=()=>{};media.currentTime=1;
session.watchStarvedProgress=(m,fn)=>{feed=fn;return()=>{}};
const result=session.playPromoted(incoming,controller.signal).then(value=>{verified=value});
await Promise.resolve();assert.equal(plays,1);
feed(wall,1.1);const stale=callback;callback=null;stale(wall,{mediaTime:1.0});
await Promise.resolve();assert.equal(verified,false);
feed(wall,1.2);await result;assert.equal(verified,true);''')

    def test_promotion_ignores_pre_wrap_decoded_callback_after_the_clock_feed_wraps(self):
        # The clock feed wrapped to 0.1; a late decoded callback for 9.8 (before the wrap) is not an advance.
        self.run_js('''state.stop();let verified=false,feed,callback;
media.requestVideoFrameCallback=fn=>{callback=fn;return 1};media.cancelVideoFrameCallback=()=>{};media.currentTime=9.9;
session.watchStarvedProgress=(m,fn)=>{feed=fn;return()=>{}};
const result=session.playPromoted(incoming,controller.signal).then(value=>{verified=value});
await Promise.resolve();assert.equal(plays,1);
feed(wall,0.1);const stale=callback;callback=null;stale(wall,{mediaTime:9.8});
await Promise.resolve();assert.equal(verified,false);
feed(wall,0.2);await result;assert.equal(verified,true);''')

    def test_promotion_counts_a_wrap_of_exactly_half_the_clip(self):
        # A two-frame clip (80 ms) alternates 0 and 0.04; the wrap back to 0 spans exactly half the clip.
        self.run_js('''state.stop();let verified=false,callback;
media.requestVideoFrameCallback=fn=>{callback=fn;return 1};media.cancelVideoFrameCallback=()=>{};media.currentTime=0;media.duration=0.08;
session.watchStarvedProgress=()=>()=>{};
const result=session.playPromoted(incoming,controller.signal).then(value=>{verified=value});
await Promise.resolve();assert.equal(plays,1);
const present=t=>{const fn=callback;callback=null;fn(wall,{mediaTime:t})};
present(0.04);await Promise.resolve();assert.equal(verified,false);
present(0);await result;assert.equal(verified,true);''')

    def test_promotion_counts_sparse_forward_steps_beyond_half_a_short_clip(self):
        # A 0.1 s clip delivering 0.08 then 0.09: genuine forward steps larger than half the clip count.
        self.run_js('''state.stop();let verified=false,callback;
media.requestVideoFrameCallback=fn=>{callback=fn;return 1};media.cancelVideoFrameCallback=()=>{};media.currentTime=0;media.duration=0.1;
session.watchStarvedProgress=()=>()=>{};
const result=session.playPromoted(incoming,controller.signal).then(value=>{verified=value});
await Promise.resolve();assert.equal(plays,1);
const present=t=>{const fn=callback;callback=null;fn(wall,{mediaTime:t})};
present(0.08);await Promise.resolve();assert.equal(verified,false);
present(0.09);await result;assert.equal(verified,true);''')

    def test_promotion_counts_a_wrap_that_skips_the_start_of_the_loop(self):
        # A 0.12 s clip delivering 0.08 then 0.04 (the frame at 0 skipped): the backward step is a wrap.
        self.run_js('''state.stop();let verified=false,callback;
media.requestVideoFrameCallback=fn=>{callback=fn;return 1};media.cancelVideoFrameCallback=()=>{};media.currentTime=0.04;media.duration=0.12;
session.watchStarvedProgress=()=>()=>{};
const result=session.playPromoted(incoming,controller.signal).then(value=>{verified=value});
await Promise.resolve();assert.equal(plays,1);
const present=t=>{const fn=callback;callback=null;fn(wall,{mediaTime:t})};
present(0.08);await Promise.resolve();assert.equal(verified,false);
present(0.04);await result;assert.equal(verified,true);''')

    def test_promotion_aligns_sources_that_start_on_either_side_of_a_wrap(self):
        # Decoded time is still pre-wrap (9.9) while the clock already looped (0.1): both sources must count.
        self.run_js('''state.stop();let verified=false,feed,callback;
media.requestVideoFrameCallback=fn=>{callback=fn;return 1};media.cancelVideoFrameCallback=()=>{};media.currentTime=0.1;media.duration=10;
incoming.decoded={mediaTime:9.9};
session.watchStarvedProgress=(m,fn)=>{feed=fn;return()=>{}};
const result=session.playPromoted(incoming,controller.signal).then(value=>{verified=value});
await Promise.resolve();assert.equal(plays,1);
const present=t=>{const fn=callback;callback=null;fn(wall,{mediaTime:t})};
present(0.2);await Promise.resolve();assert.equal(verified,false);
feed(wall,0.3);await result;assert.equal(verified,true);''')

    def test_promotion_reconciles_a_source_that_missed_the_wrap_the_other_counted(self):
        # The clock feed wrapped (9.9 -> 0.2); decoded callbacks resume at 0.3 without ever seeing the wrap.
        # The callback reports it was presented after the wrap was counted, so it belongs to the new loop.
        self.run_js('''state.stop();let verified=false,feed,callback;
media.requestVideoFrameCallback=fn=>{callback=fn;return 1};media.cancelVideoFrameCallback=()=>{};media.currentTime=9.9;media.duration=10;
incoming.decoded={mediaTime:0.1};
session.watchStarvedProgress=(m,fn)=>{feed=fn;return()=>{}};
const result=session.playPromoted(incoming,controller.signal).then(value=>{verified=value});
await Promise.resolve();assert.equal(plays,1);
const present=(t,at)=>{const fn=callback;callback=null;fn(wall,{mediaTime:t,presentationTime:at,expectedDisplayTime:at+5})};
feed(wall,0.2);await Promise.resolve();assert.equal(verified,false);
present(0.3,wall+20);await result;assert.equal(verified,true);''')

    def test_promotion_ignores_a_delayed_pre_wrap_decoded_callback_on_a_short_clip(self):
        # The .15 frame was presented 400 ms before the clock was seen at .10 (after the wrap): it
        # belongs to the previous loop, so it is no second progress observation. The next real clock
        # observation then verifies.
        self.run_js(SHORT_CLIP + '''
media.currentTime=0.10;present(wrap+50,{mediaTime:0.15,presentationTime:wrap-400,expectedDisplayTime:wrap-390});
await Promise.resolve();assert.equal(verified,false);
media.currentTime=0.20;feed(wrap+100,0.20);await result;assert.equal(verified,true);''')

    def test_promotion_counts_a_genuine_current_loop_decoded_callback_on_a_short_clip(self):
        # The same .15 frame presented after the wrap was counted is the second observation.
        self.run_js(SHORT_CLIP + '''
media.currentTime=0.15;present(wrap+50,{mediaTime:0.15,presentationTime:wrap+45,expectedDisplayTime:wrap+50});
await result;assert.equal(verified,true);''')

    def test_promotion_does_not_reconcile_a_decoded_callback_that_reports_no_presentation_time(self):
        # Without ordering evidence a callback ahead of the counted loop is not proof of a missed wrap.
        self.run_js(SHORT_CLIP + '''
media.currentTime=0.10;present(wrap+50,{mediaTime:0.15});
await Promise.resolve();assert.equal(verified,false);
media.currentTime=0.20;feed(wrap+100,0.20);await result;assert.equal(verified,true);''')

    def test_seeking_decoded_observation_does_not_overwrite_the_clock_baseline(self):
        # A decoded 0 while seeking must not copy 0 into the clock baseline: an unchanged clock sample is no advance.
        self.run_js('''state.stop();let verified=false,feed,callback;
media.requestVideoFrameCallback=fn=>{callback=fn;return 1};media.cancelVideoFrameCallback=()=>{};media.currentTime=1;media.duration=10;
incoming.decoded={mediaTime:0};
session.watchStarvedProgress=(m,fn)=>{feed=fn;return()=>{}};
const result=session.playPromoted(incoming,controller.signal).then(value=>{verified=value});
await Promise.resolve();assert.equal(plays,1);
media.seeking=true;const seek=callback;callback=null;seek(wall,{mediaTime:0});media.seeking=false;
feed(wall,1);await Promise.resolve();assert.equal(verified,false);
feed(wall,1.1);await Promise.resolve();assert.equal(verified,false);
feed(wall,1.2);await result;assert.equal(verified,true);''')

    def test_promotion_counts_the_new_loop_of_a_short_clip_after_a_seeking_seam(self):
        # Hosted Safari run 51483959018 (#870): a .583 s clip was refused three times in a
        # row while it presented ten frames in the two seconds allowed. Promotion began with
        # the clock at .38; each loop seam arrived as a decoded 0 while seeking, and counting
        # restarted from that old .38, so only the last frame of every loop could count.
        # Frame times and gaps are the ones sampled there.
        for play in ('Promise.resolve()', 'new Promise(()=>{})'):
            with self.subTest(play=play):
                self.run_js(f'''advance(0);await Promise.resolve();frame(.1);frame(.2);await state.ready;
state.visible=true;state.phase='promotion';media.play=()=>{play};
session.primeTimeoutMs=2000;let callback,verified=false;media.duration=.583;media.currentTime=.38;incoming.decoded={{mediaTime:0}};
media.requestVideoFrameCallback=fn=>{{callback=fn;return 1}};media.cancelVideoFrameCallback=()=>{{callback=null}};
const result=session.playPromoted(incoming,controller.signal,state).then(value=>{{verified=value}});
const present=async(t,ms,clock=t+.03)=>{{advance(ms);media.currentTime=clock;state.observe(wall,t);
 const fn=callback;callback=null;fn(wall,{{mediaTime:t,presentationTime:wall-5,expectedDisplayTime:wall}});await Promise.resolve()}};
await present(.233,64);await present(.35,117);await present(.467,118);assert.equal(verified,false);
media.seeking=true;await present(0,159,0);media.seeking=false;assert.equal(verified,false,'a seeking frame proves nothing');
await present(.117,656);assert.equal(verified,false,'one frame of the new loop is not enough');
await present(.233,117);assert.equal(verified,true);await result;state.stop();assert.equal(jobs.size,0);''')

    def test_seeking_seam_does_not_let_a_frozen_or_late_frame_commit_promotion(self):
        # The clock is read again at the seam, not trusted as progress: the same frozen
        # picture, or a clock that moves without a presented frame, still commits nothing.
        self.run_js('''advance(0);await Promise.resolve();frame(.1);frame(.2);await state.ready;
state.visible=true;state.phase='promotion';let callback,verified=false;
media.duration=.583;media.currentTime=.38;incoming.decoded={mediaTime:0};
media.requestVideoFrameCallback=fn=>{callback=fn;return 1};media.cancelVideoFrameCallback=()=>{callback=null};
const result=session.playPromoted(incoming,controller.signal,state).catch(error=>error);
const present=async(t,ms,clock)=>{wall+=ms;media.currentTime=clock;const fn=callback;callback=null;
 fn(wall,{mediaTime:t,presentationTime:wall-5,expectedDisplayTime:wall});await Promise.resolve()};
media.seeking=true;await present(.55,100,0);await present(0,20,0);media.seeking=false;
await present(0,50,.1);await present(0,50,.3);assert.ok(session.promotion,'a frozen picture is no progress');
advance(800);assert.equal((await result).name,'DeferredHandoffError');assert.equal(jobs.size,0);''')

    def test_initial_promotion_pause_retry_is_bounded_and_owned(self):
        for interruption in ('repeat', 'suspended', 'superseded'):
            with self.subTest(interruption=interruption):
                self.run_js(f'''state.stop();const interruption='{interruption}';
const result=session.playPromoted(incoming,controller.signal).catch(error=>error);
await Promise.resolve();
const pause=()=>{{media.paused=true;media.dispatchEvent(new Event('pause'))}};
if(interruption==='repeat'){{pause();await Promise.resolve();}}
if(interruption==='suspended')session.running=false;
if(interruption==='superseded')session.generation++;
pause();await Promise.resolve();advance(1200);
const error=await result;
assert.equal(plays,interruption==='repeat'?2:1);
assert.equal(error.name,'DeferredHandoffError');assert.equal(jobs.size,0);''')

    def test_initial_promotion_retry_aborted_by_native_pause_stays_a_deferral(self):
        self.run_js('''state.stop();let pending;
const result=session.playPromoted(incoming,controller.signal).catch(error=>error);
await Promise.resolve();assert.equal(plays,1);
media.play=function(){plays++;this.paused=false;return new Promise((resolve,reject)=>{pending=reject})};
media.paused=true;media.dispatchEvent(new Event('pause'));
await Promise.resolve();assert.equal(plays,2);
media.paused=true;pending(new DOMException('Interrupted by pause','AbortError'));
await Promise.resolve();advance(1200);
const error=await result;
assert.equal(error.name,'DeferredHandoffError');assert.equal(jobs.size,0);''')

    def test_initial_promotion_not_allowed_defers_after_muted_retry(self):
        self.run_js('''state.stop();incoming.media.muted=false;let calls=0;
media.play=()=>Promise.reject(new DOMException('Refused','NotAllowedError'));
const result=session.playPromoted(incoming,controller.signal).catch(error=>error);
await Promise.resolve();assert.equal((await result).name,'DeferredHandoffError');
assert.equal((await result).detail.notAllowed,true);assert.equal(jobs.size,0);''')

    def test_initial_promotion_muted_retry_stays_muted_through_audio_updates(self):
        self.run_js('''state.stop();incoming.media.muted=false;Object.assign(incoming,{binding:{}});
const node={id:'one',decks:[incoming],promoting:incoming,active:null};
Object.assign(session,{nodes:new Map([['one',node]]),audio:{enabled:true,context:{state:'suspended'}},sound:{enabled:true}});
const plays=[];media.play=()=>new Promise((resolve,reject)=>plays.push({resolve,reject}));
const result=session.playPromoted(incoming,controller.signal).catch(error=>error);
await Promise.resolve();assert.equal(plays.length,1);
plays[0].reject(new DOMException('Refused','NotAllowedError'));
await Promise.resolve();await Promise.resolve();assert.equal(plays.length,2);
assert.equal(media.muted,true);assert.equal(incoming.promotionMuted,true);
session.updateNodeAudio(node);assert.equal(media.muted,true,'audio updates must not unmute the pending fallback play');
controller.abort();assert.equal((await result).name,'AbortError');
assert.equal(incoming.promotionMuted,false);assert.equal(jobs.size,0);''')

    def test_initial_promotion_first_attempt_abort_stays_a_deferral(self):
        self.run_js('''state.stop();
media.play=()=>Promise.reject(new DOMException('Interrupted by pause','AbortError'));
const result=session.playPromoted(incoming,controller.signal).catch(error=>error);
await Promise.resolve();advance(1200);
const error=await result;
assert.equal(error.name,'DeferredHandoffError');assert.equal(error.detail.phase,'promotion');assert.equal(jobs.size,0);''')

    def test_promotion_requires_two_consecutive_valid_playing_frames_and_allows_wrap(self):
        for invalid in ('seeking', 'paused', 'nonfinite'):
            with self.subTest(invalid=invalid):
                self.run_js(f'''advance(0);await Promise.resolve();frame(.1);frame(.2);await state.ready;
state.visible=true;let callback,verified=false;
media.requestVideoFrameCallback=fn=>{{callback=fn;return 1}};
media.cancelVideoFrameCallback=()=>{{callback=null}};
const present=t=>{{const fn=callback;callback=null;fn(wall,{{mediaTime:t}})}};
const result=session.playPromoted(incoming,controller.signal,state).then(value=>{{verified=value}});
await Promise.resolve();present(.3);
const invalid='{invalid}';if(invalid!=='nonfinite')media[invalid]=true;
present(invalid==='nonfinite'?NaN:.4);assert.ok(session.promotion,'invalid frame must not commit promotion');
present(invalid==='nonfinite'?Infinity:.5);
await Promise.resolve();assert.equal(verified,false);
media.seeking=false;media.paused=false;present(.8);await Promise.resolve();assert.equal(verified,false);
present(.8);await Promise.resolve();assert.equal(verified,false);
present(0);await result;assert.equal(verified,true);state.stop();assert.equal(jobs.size,0);''')

    def test_promotion_fulfillment_rechecks_playing_and_source_ownership(self):
        self.run_js('''advance(0);await Promise.resolve();frame(.1);frame(.2);await state.ready;
state.visible=true;let callback,release,verified=false;
media.requestVideoFrameCallback=fn=>{callback=fn;return 1};media.cancelVideoFrameCallback=()=>{callback=null};
media.play=()=>new Promise(resolve=>{release=resolve});
const present=t=>{const fn=callback;callback=null;fn(wall,{mediaTime:t})};
const result=session.playPromoted(incoming,controller.signal,state).then(value=>{verified=value});
present(.3);present(.4);media.seeking=true;release();await Promise.resolve();
assert.ok(session.promotion,'play fulfillment while seeking must not commit promotion');assert.equal(verified,false);
media.seeking=false;present(.5);await Promise.resolve();assert.equal(verified,false);
present(.6);await result;assert.equal(verified,true);state.stop();''')
        for lost in ('currentSrc', 'url', 'sourceEpoch', 'generation'):
            with self.subTest(lost=lost):
                self.run_js(f'''advance(0);await Promise.resolve();frame(.1);frame(.2);await state.ready;
state.visible=true;let callback;
media.requestVideoFrameCallback=fn=>{{callback=fn;return 1}};media.cancelVideoFrameCallback=()=>{{callback=null}};
const result=session.playPromoted(incoming,controller.signal,state).catch(error=>error);await Promise.resolve();
const lost='{lost}';if(lost==='currentSrc')media.currentSrc='blob:other';
else if(lost==='url')incoming.url='blob:other';else if(lost==='sourceEpoch')incoming.sourceEpoch++;else session.generation++;
callback(wall,{{mediaTime:.3}});const error=await result;assert.equal(error.name,'AbortError');state.stop();assert.equal(jobs.size,0);''')

    def test_owned_native_abort_rejections_are_not_transaction_cancellation(self):
        self.run_js('''const nativeError=new DOMException('Native interrupted playback','AbortError');
media.play=()=>Promise.reject(nativeError);advance(0);await Promise.resolve();
assert.equal(state.error.name,'Error');assert.equal(state.error.cause,nativeError);assert.equal(jobs.size,0);''')
        self.run_js('''advance(0);await Promise.resolve();frame(.1);frame(.2);await state.ready;
state.visible=true;const nativeError=new DOMException('Native interrupted playback','AbortError');
media.play=()=>Promise.reject(nativeError);
const error=await session.playPromoted(incoming,controller.signal,state).catch(error=>error);
assert.equal(error.name,'Error');assert.equal(error.cause,nativeError);state.stop();''')

    def test_late_rejection_after_source_or_generation_loss_cannot_report_new_failure(self):
        self.run_js('''advance(0);await Promise.resolve();frame(.1);frame(.2);await state.ready;state.visible=true;
let reject;media.play=()=>new Promise((_,r)=>{reject=r});
const result=session.playPromoted(incoming,controller.signal,state).catch(error=>error);
session.generation++;reject(new DOMException('Old play','AbortError'));
assert.equal((await result).name,'AbortError');state.stop();assert.equal(jobs.size,0);''')
