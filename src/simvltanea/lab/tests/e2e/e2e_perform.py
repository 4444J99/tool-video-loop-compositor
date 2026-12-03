"""Performance mode in the real lab: no chrome, every action on the keyboard and through the MIDI path."""
import json

from simvltanea import subprocess_retry as retry
from simvltanea.lab.tests.e2e.helpers import APP, APP_DIR


def table():
    script = "import('%s/perform.js').then(m => console.log(JSON.stringify(m.ACTIONS.map(a => a.label))))" % APP_DIR.as_posix()
    return json.loads(retry.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8", check=True).stdout)


LABELS = table()


def state(lab):
    return lab.js("__lab.perform.state()")


def visible(lab, selector):
    return lab.js("(s) => { const e = document.querySelector(s); return !!e && getComputedStyle(e).display !== 'none' && !e.hidden; }", selector)


def enter(lab):
    lab.page.keyboard.press("p")
    lab.page.wait_for_function("__lab.perform.state().active")


def test_p_enters_with_no_chrome_and_escape_leaves(lab):
    assert visible(lab, "#rack")
    enter(lab)
    assert lab.js("document.body.classList.contains('performing')")
    for selector in ("#rack", "#ui-fab", "#start", "#toast", ".ptools", ".vu"):
        assert not visible(lab, selector), selector
    assert lab.js("getComputedStyle(document.querySelector('.panel')).cursor") == "none"
    lab.page.keyboard.press("Escape")
    lab.page.wait_for_function("!__lab.perform.state().active")
    assert visible(lab, "#rack")
    assert lab.errors == []


FAKE_FULLSCREEN = """() => {
  // Full screen as the browser reports it, without a user gesture: the page is already full screen.
  window.__fs = {element: document.documentElement, exits: 0};
  Object.defineProperty(document, 'fullscreenElement', {configurable: true, get: () => window.__fs.element});
  document.exitFullscreen = () => { window.__fs.exits += 1; window.__fs.element = null;
    document.dispatchEvent(new Event('fullscreenchange')); return Promise.resolve(); };
}"""


def test_entering_while_already_full_screen_still_leaves_with_escape(lab):
    lab.js(FAKE_FULLSCREEN)
    enter(lab)
    assert state(lab)["fullscreen"], "an existing full screen counts as performance mode's own"
    # The browser's Escape leaves full screen (fullscreenchange, no element): performance mode follows.
    lab.js("() => { window.__fs.element = null; document.dispatchEvent(new Event('fullscreenchange')); }")
    lab.page.wait_for_function("!__lab.perform.state().active")
    assert not state(lab)["fullscreen"]
    assert visible(lab, "#rack")
    assert lab.errors == []


def test_leaving_with_p_keeps_a_full_screen_it_did_not_ask_for(lab):
    lab.js(FAKE_FULLSCREEN)
    enter(lab)
    lab.page.keyboard.press("p")
    lab.page.wait_for_function("!__lab.perform.state().active")
    assert lab.js("window.__fs.exits") == 0
    assert lab.js("Boolean(document.fullscreenElement)")
    assert lab.errors == []


def test_every_keyboard_action(lab):
    enter(lab)
    before = lab.js("__lab.engine()")
    lab.page.keyboard.press("2")
    assert state(lab)["chosen"] == 1
    lab.page.keyboard.press("]")
    assert state(lab)["chosen"] == 2
    lab.page.keyboard.press("[")
    assert state(lab)["chosen"] == 1
    lab.page.keyboard.press("9")
    assert state(lab)["chosen"] == 1, "a panel that does not exist is refused"

    lab.page.keyboard.press("m")
    assert lab.js("__lab.params()['audio.muted_panels']") == [2]
    lab.page.keyboard.press("m")
    assert lab.js("__lab.params()['audio.muted_panels']") == []

    lab.page.keyboard.press("n")
    lab.page.wait_for_function("(b) => __lab.engine()[1] !== b[1] && __lab.engine().every(Boolean)", arg=before, timeout=15000)
    after = lab.js("__lab.engine()")
    assert [after[0], after[2], after[3]] == [before[0], before[2], before[3]], "only the chosen panel swaps"

    lab.page.keyboard.press("=")
    lab.page.keyboard.press("=")
    assert lab.js("__lab.ratios()") == ["1:1", "3:2", "1:1", "1:1"]
    assert abs(lab.js("__lab.rates()")[1] - 1.5) < 1e-6, "the panel's video plays at its ratio"
    lab.page.keyboard.press("-")
    assert lab.js("__lab.ratios()")[1] == "4:3"
    lab.page.keyboard.press("c")
    assert lab.js("__lab.ratios()") == ["1:1"] * 4

    lab.page.keyboard.press(".")
    assert state(lab)["mode"] == "random"
    assert lab.page.locator("#preset-select").input_value() == "random"
    lab.page.keyboard.press(".")
    assert state(lab)["mode"] == "chronological"
    assert lab.js("__lab.params()['order.axis']") == "captured_at"
    lab.page.keyboard.press(",")
    assert state(lab)["mode"] == "random"

    lab.page.keyboard.press("Space")
    assert lab.js("__lab.paused()") is True
    lab.page.keyboard.press("Space")
    assert lab.js("__lab.paused()") is False

    lab.page.keyboard.press("b")
    assert lab.js("__lab.blackout()") is True
    box = lab.js("(() => { const r = document.getElementById('perform-black').getBoundingClientRect(); return [r.width, r.height, innerWidth, innerHeight]; })()")
    assert box[0] == box[2] and box[1] == box[3], "blackout covers the whole screen"
    assert visible(lab, "#perform-black")
    if lab.js("__lab.audioStarted()"):
        lab.page.wait_for_function("__lab.master() === 0")
    lab.page.keyboard.press("b")
    assert lab.js("__lab.blackout()") is False
    assert not visible(lab, "#perform-black")
    assert lab.errors == []


def test_pointer_does_nothing_on_stage(lab):
    enter(lab)
    lab.page.mouse.click(100, 100)
    lab.settle()
    assert lab.js("__lab.reveal().open") is False
    assert state(lab)["active"]


def test_midi_messages_drive_the_same_actions(lab):
    enter(lab)
    assert lab.js("__lab.perform.midi([0x90, 37, 100])") == "panel.select.2"
    assert state(lab)["chosen"] == 1
    assert lab.js("__lab.perform.midi([0x90, 37, 0])") is None, "note-off does nothing"
    assert lab.js("__lab.perform.midi([0xb0, 1, 127])") == "clock.set"
    assert lab.js("__lab.ratios()")[1] == "4:1"
    assert lab.js("__lab.perform.midi([0xb0, 1, 64])") == "clock.set"
    assert lab.js("__lab.ratios()")[1] == "1:1"
    assert lab.js("__lab.perform.midi([0x90, 48, 90])") == "panel.mute"
    assert lab.js("__lab.params()['audio.muted_panels']") == [2]
    assert lab.js("__lab.perform.midi([0x90, 56, 90])") == "blackout"
    assert lab.js("__lab.blackout()") is True
    assert lab.js("__lab.perform.midi([0x90, 55, 90])") == "freeze"
    assert lab.js("__lab.paused()") is True
    assert state(lab)["midi"] in ("on", "denied", "unavailable", "pending")
    lab.page.keyboard.press("Escape")
    assert lab.js("__lab.blackout()") is False, "leaving clears the blackout"
    assert lab.js("__lab.perform.midi([0x90, 56, 90])") is None, "MIDI acts only in performance mode"


def test_midi_learn_binds_and_persists(lab):
    enter(lab)
    lab.page.keyboard.press("l")
    assert state(lab)["learn"] == "action"
    assert visible(lab, "#perform-learn")
    lab.page.keyboard.press("b")
    assert state(lab)["learn"] == "control"
    assert lab.js("__lab.blackout()") is False, "keys pressed while learning only choose"
    assert lab.js("__lab.perform.midi([0x90, 70, 100])") == "learned"
    assert state(lab)["learn"] == "off"
    assert state(lab)["bindings"]["note:70"] == "blackout"
    assert not visible(lab, "#perform-learn")
    assert lab.js("__lab.perform.midi([0x90, 70, 100])") == "blackout"
    lab.page.reload()
    lab.ready()
    assert state(lab)["bindings"]["note:70"] == "blackout", "learned bindings are kept in this browser"
    assert state(lab)["bindings"]["note:36"] == "panel.select.1", "the defaults stay"


def test_p_while_typing_does_not_enter(lab):
    field = lab.page.locator("#rack input:not([type=file])").first
    field.focus()
    lab.page.keyboard.press("p")
    assert not state(lab)["active"]


def test_perform_query_opens_in_performance_mode(make_lab):
    lab = make_lab()
    lab.open(query="&perform=1")
    assert state(lab)["active"]
    assert not visible(lab, "#rack")
    assert lab.errors == []


def test_printable_key_map_is_served_and_lists_every_action(lab):
    lab.page.goto(lab.server + APP + "keymap.html")
    text = lab.page.locator("body").inner_text()
    for label in LABELS:
        assert label in text, label
    assert lab.page.locator("tbody tr:not(.group)").count() == len(LABELS)


# ---- Codex review of #209 ----

def modes():
    script = ("import('%s/presets.js').then(m => console.log(JSON.stringify("
              "m.PRESETS.filter(p => p.kind === 'preset').map(p => p.id))))") % APP_DIR.as_posix()
    return json.loads(retry.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8", check=True).stdout)


def test_next_and_previous_mode_step_from_the_preset_chosen_in_the_rack(lab):
    order = modes()
    lab.page.locator("#preset-select").select_option("chronological")
    lab.settle()
    enter(lab)
    assert state(lab)["mode"] == "chronological"
    lab.page.keyboard.press(".")
    assert state(lab)["mode"] == order[(order.index("chronological") + 1) % len(order)]
    lab.page.keyboard.press("Escape")
    # Changed in the rack between performances: the next step starts from there.
    lab.page.locator("#preset-select").select_option("random")
    lab.settle()
    enter(lab)
    lab.page.keyboard.press(",")
    assert state(lab)["mode"] == order[(order.index("random") - 1) % len(order)]
    assert lab.errors == []


def test_a_controller_button_released_between_performances_fires_on_the_next_press(lab):
    enter(lab)
    lab.page.keyboard.press("l")
    lab.page.keyboard.press("f")
    assert lab.js("__lab.perform.midi([0xb0, 20, 127])") == "learned"
    assert state(lab)["bindings"]["cc:20"] == "freeze"
    assert lab.js("__lab.perform.midi([0xb0, 20, 0])") is None
    assert lab.js("__lab.perform.midi([0xb0, 20, 127])") == "freeze"
    assert lab.js("__lab.paused()") is True
    lab.page.keyboard.press("Escape")
    # The button is let go while performance mode is off; the next press after returning still fires.
    assert lab.js("__lab.perform.midi([0xb0, 20, 0])") is None
    enter(lab)
    assert lab.js("__lab.perform.midi([0xb0, 20, 127])") == "freeze"
    assert lab.errors == []


# An AudioContext whose resume() is honoured only on a user gesture, as in a browser that enforces autoplay:
# a call without one stays pending until a later call with one. Counts the contexts the page makes.
GESTURE_AUDIO = """(() => {
  const Native = window.AudioContext;
  window.__contexts = 0;
  window.AudioContext = class extends Native {
    constructor(...args) { super(...args); window.__contexts += 1; this.__waiting = []; super.suspend(); }
    resume() {
      if (!navigator.userActivation.isActive) return new Promise(resolve => this.__waiting.push(resolve));
      return super.resume().then(() => { this.__waiting.splice(0).forEach(go => go()); });
    }
  };
})();"""


# An AudioContext whose first resume() is rejected (the browser could not acquire the audio device), leaving it
# suspended; a later resume() on a user gesture succeeds, as the Web Audio resume algorithm allows.
REJECTED_AUDIO = """(() => {
  const Native = window.AudioContext;
  window.__resumes = 0;
  window.AudioContext = class extends Native {
    constructor(...args) { super(...args); super.suspend(); }
    resume() {
      window.__resumes += 1;
      if (!navigator.userActivation.isActive) return Promise.reject(new DOMException('no device', 'InvalidStateError'));
      return super.resume();
    }
  };
})();"""


def test_a_rejected_first_resume_is_retried_on_the_next_key(make_lab):
    # CodeRabbit review of 2b52d7b on #310: the rejected resume still marks the player started, so the retry
    # must follow the context's state, not `started`.
    lab = make_lab()
    lab.page.add_init_script(REJECTED_AUDIO)
    lab.open(query="&perform=1")
    assert state(lab)["active"]
    lab.page.wait_for_function("__lab.audioStarted()", timeout=5000)
    assert lab.js("__lab.player.audio.ctx.state") == "suspended"
    lab.page.keyboard.press("2")
    lab.page.wait_for_function("__lab.player.audio.ctx.state === 'running'", timeout=5000)
    resumes = lab.js("window.__resumes")
    lab.page.keyboard.press("3")
    lab.settle(200)
    assert lab.js("window.__resumes") == resumes, "a running context is not started again"
    assert lab.errors == []


def test_a_performance_opened_by_link_starts_its_sound_on_the_first_key(make_lab):
    for gesture in ("key", "clicks"):
        lab = make_lab()
        lab.page.add_init_script(GESTURE_AUDIO)
        lab.open(query="&perform=1")
        assert state(lab)["active"]
        lab.settle(300)
        assert lab.js("__lab.audioStarted()") is False, "no gesture yet: the sound waits"
        if gesture == "key":
            lab.page.keyboard.press("2")
        else:
            for _ in range(3):
                lab.page.mouse.click(200, 200)
        lab.page.wait_for_function("__lab.audioStarted()", timeout=5000)
        assert lab.js("window.__contexts") == 1, "the gesture resumes the context already made, not a new one"
        assert lab.errors == []
