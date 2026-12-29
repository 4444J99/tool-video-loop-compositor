"""The WebKit job's second capture: when it runs, and which exit code the step ends with."""
from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess
import tempfile
import textwrap
import unittest


ROOT = Path(__file__).resolve().parents[3]
WORKFLOW = ROOT / '.github/workflows/macos-webkit.yml'
STUB = '''#!/bin/bash
case "$1" in *test_webkit_sampling.js) exit 0 ;; esac
case "$3" in */retry) echo retry >> "$CALLS"; exit "$RETRY" ;; esac
echo first >> "$CALLS"; exit "$FIRST"
'''


def step_script() -> str:
    text = WORKFLOW.read_text(encoding='utf-8')
    step = text.split('- name: Prove sustained playback and native audio\n', 1)[1]
    body = re.search(r'\n( +)run: \|\n((?:\1  .*\n|\n)+)', '\n' + step)
    return textwrap.dedent(body.group(2))


@unittest.skipIf(os.name == 'nt', 'the job runs on macOS')
class SamplingRetryTests(unittest.TestCase):
    def run_step(self, first: int, retry: int) -> tuple[int, list[str]]:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            node = root / 'node'
            node.write_text(STUB, encoding='utf-8')
            node.chmod(0o755)
            (root / 'var/proofs/macos-webkit').mkdir(parents=True)
            calls = root / 'calls'
            done = subprocess.run(['bash', '-c', step_script()], cwd=root, capture_output=True, timeout=30, env={
                'PATH': f'{root}:/usr/bin:/bin', 'RUNNER_TEMP': folder, 'CALLS': str(calls),
                'FIRST': str(first), 'RETRY': str(retry)})
            return done.returncode, calls.read_text(encoding='utf-8').split()

    def test_only_a_starved_first_capture_is_tried_again(self):
        self.assertEqual(self.run_step(0, 1), (0, ['first']))
        self.assertEqual(self.run_step(1, 0), (1, ['first']))

    def test_a_starved_first_capture_never_turns_green(self):
        self.assertEqual(self.run_step(75, 0), (75, ['first', 'retry']))
        self.assertEqual(self.run_step(75, 75), (75, ['first', 'retry']))

    def test_a_real_failure_in_the_retry_is_the_result(self):
        self.assertEqual(self.run_step(75, 1), (1, ['first', 'retry']))


if __name__ == '__main__':
    unittest.main()
