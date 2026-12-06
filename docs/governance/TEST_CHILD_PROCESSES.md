# Test child processes

Tests that spawn a render, an ffmpeg or ffprobe decode, or a node fixture run it through
`simvltanea.subprocess_retry.run`:

```python
from simvltanea import subprocess_retry as retry

result = retry.run(['node', '-e', script], capture_output=True, text=True, timeout=30)
```

The helper has the signature and the return value of `subprocess.run`. It runs the child once more
when the child died of SIGTERM, and returns any other verdict as it is, including an exit status or a
different signal. A child signalled on every attempt is returned (or raised, when `check=True`) with a
note on its stderr that names the signal and says the run judged nothing about the code.

## The sender of the SIGTERM is unconfirmed

Nothing in this repository sends SIGTERM to a test child: the sources contain no `kill`, `terminate`
or process-group signal aimed at a test's children. Failures of this kind were seen on a shared
workstation, in runs of the browser and render tests, and the sender was never observed. The workstation
may run a cleanup or a resource guard that signals long-lived children, but that is a hypothesis that no
log, process trace or reproduction has confirmed. Until the sender is identified (for example with a `dtruss` or `eslogger` trace of the signal
on a reproducing run), the retry is a containment of a failure that does not describe the code, not a
fix for its cause. Do not describe the cause as known in a commit, an issue or a review.

## Per-test time budget and duration record

Pytest gives every ordinary test 300 seconds. This deliberately generous default is above the
measured ordinary-test maximum while still turning a stuck child into one failed test instead of a
stalled job. The report reserves a 30-second diagnostic margin: an ordinary, unmarked test over 270
seconds fails the duration check. The timeout method is pytest-timeout's default `signal` method, so a hang fails that one test and the rest of the suite and the durations table still run (the `thread` method ends the whole process). Browser-driven and render modules receive an explicit 600-second mark;
benchmark modules receive 1,200 seconds. The classes are explicit module lists in `tools/verification/timeout_policy.py` (loaded with `-p`, so no root `conftest.py`), not words matched in test names. These categories describe inherently larger
work rather than hiding a regression. Never skip, quarantine, or enlarge an existing test's budget to
make this check pass: fix the regression or classify genuinely long work honestly.

The 6 December 2026 measurement recorded 2,447 passing tests and 12,072 passing subtests in 1,641.92
seconds before this container reported its missing FFmpeg as an environment failure. The slowest
ordinary test was 70.35 seconds; the slowest marked benchmark was 277.28 seconds. Those figures support
the 300-second default and leave substantial normal-run headroom. The 25 entries printed by the command
are the renewable record, not a promise that different hardware will reproduce identical wall times.
Refresh and inspect it with:

```bash
python3 -m tools.verification.test_durations
```

A test that hits its timeout is listed by name as `TIMEOUT <node id>`. The command runs `pytest -q --durations=0`, prints the 25 slowest call durations and pytest's total,
and returns pytest's failure status or a policy failure. To review CI output without rerunning tests,
save the complete pytest durations output and pass its path with `--durations`. The log must contain
`--durations=0` call records so the policy can judge every test:

```bash
python3 -m tools.verification.test_durations --durations var/work/pytest-durations.log
```

## What the lint covers

`src/simvltanea/test_subprocess_sweep_lint.py` fails when a test file calls `subprocess.run`,
`check_output`, `check_call`, `call` or `Popen` on a render, ffmpeg, ffprobe or node child, or on a
`python -m` module child (the CLI, a build or a verifier), without the helper. A command held in a variable, or unpacked into a list, is judged by what the module assigns to that
name (plain or annotated, at any depth, following one name to the next), whether it is passed
positionally or as `args=`. `import subprocess as sp` and `from subprocess import run` are followed. The match is on the words `ffmpeg`, `ffprobe`, `node`, `render`
and on a `-m` module run by a python executable, anywhere in the call, so a child whose arguments merely
mention one of them can be flagged. A call whose program is `git`, `swift` or `rm` is never flagged, and
`python -c` snippets are not covered. The helper has no `check_output` equivalent:
write `retry.run(command, check=True, stdout=subprocess.PIPE).stdout`.
