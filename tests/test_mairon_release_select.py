import os
import re
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from mairon_release_select import decide

OLD = '1' * 40
NEW = '2' * 40
PRIOR = '3' * 40
PULSE = ('push', OLD)


class ReleaseAdmission(TestCase):
    def test_fresh_tip_wins_before_testflight_reservation(self):
        for pulse in (PULSE, ('repair', None)):
            self.assertEqual(decide('testflight', NEW, pulse, deployment_enabled=True), ('prepare', NEW))
        self.assertEqual(decide('testflight', NEW, PULSE, active=(OLD, 'preparing'),
                                deployment_enabled=True), ('supersede_preparation', NEW))

    def test_admitted_or_ambiguous_testflight_upload_is_never_replayed(self):
        for state in ('reserved', 'submitted', 'uncertain'):
            for enabled in (True, False):
                self.assertEqual(decide('testflight', NEW, PULSE, active=(OLD, state),
                                        deployment_enabled=enabled), ('reconcile', OLD))

    def test_development_installs_follow_first_parent_order_without_new_authority_prompt(self):
        for target in ('mac-dev', 'iphone-dev'):
            self.assertEqual(decide(target, NEW, PULSE, delivered=PRIOR, oldest_pending=OLD,
                                    deployment_enabled=True), ('prepare', OLD))
            self.assertEqual(decide(target, NEW, PULSE, delivered=OLD, oldest_pending=NEW,
                                    deployment_enabled=True), ('prepare', NEW))
            self.assertEqual(decide(target, NEW, PULSE, delivered=NEW, oldest_pending=None,
                                    deployment_enabled=True), ('already_done', NEW))
            self.assertEqual(decide(target, NEW, PULSE, deployment_enabled=True), ('hold', NEW))

    def test_development_preparation_is_not_superseded_and_install_reconciles(self):
        for target in ('mac-dev', 'iphone-dev'):
            self.assertEqual(decide(target, NEW, PULSE, active=(OLD, 'preparing'), oldest_pending=OLD,
                                    deployment_enabled=True), ('wait', OLD))
            self.assertEqual(decide(target, NEW, PULSE, active=(OLD, 'installing'),
                                    deployment_enabled=True), ('reconcile', OLD))
            self.assertEqual(decide(target, NEW, PULSE, active=(NEW, 'preparing'), oldest_pending=OLD,
                                    deployment_enabled=True), ('hold', NEW))

    def test_disabled_idle_and_disabled_active_have_distinct_meanings(self):
        self.assertEqual(decide('testflight', NEW, PULSE), ('disabled', NEW))
        self.assertEqual(decide('testflight', NEW, PULSE, active=(OLD, 'preparing')), ('wait', OLD))
        self.assertEqual(decide('testflight', NEW, PULSE, delivered=NEW), ('already_done', NEW))
        self.assertEqual(decide('iphone-dev', NEW, PULSE, oldest_pending=OLD), ('disabled', OLD))

    def test_malformed_evidence_holds_without_exceptions(self):
        for value in ([], {}, 1, True, None):
            with self.subTest(value=value):
                self.assertEqual(decide(value, NEW, ('repair', None)), ('hold', NEW))
                self.assertEqual(decide('testflight', NEW, (value, NEW)), ('hold', NEW))
                self.assertEqual(decide('testflight', NEW, PULSE, active=(OLD, value),
                                        deployment_enabled=True), ('hold', NEW))
                if value is not None:
                    self.assertEqual(decide('testflight', NEW, ('repair', value),
                                            deployment_enabled=True), ('hold', NEW))

    def test_protected_workflow_gate_rejects_superseded_or_unverified_tip(self):
        selector = Path(__file__).resolve().parents[1] / 'scripts' / 'mairon_release_select.py'
        for latest, expected in ((NEW, 0), (OLD, 1), ('not-a-sha', 1)):
            proc = subprocess.run([sys.executable, str(selector), NEW, latest], capture_output=True, text=True)
            self.assertEqual(proc.returncode, expected, proc.stderr)
            if expected:
                self.assertIn('stopped before reservation', proc.stderr)

    def test_workflow_does_not_call_apple_reserve_for_a_superseded_tip(self):
        root = Path(__file__).resolve().parents[1]
        workflow = (root / '.github/workflows/internal-testflight.yml').read_text()
        match = re.search(r'      - name: Reserve verified bytes[^\n]*\n.*?        run: \|\n(.*?)\n      - name:',
                          workflow, re.S)
        self.assertIsNotNone(match, 'protected reserve step disappeared')
        run = '\n'.join(line[10:] for line in match[1].splitlines())
        with TemporaryDirectory() as tmp:
            stage = Path(tmp)
            gh = stage / 'gh'
            gh.write_text('#!/bin/sh\nprintf "%s\\n" "$FIXTURE_MAIN"\n')
            gh.chmod(0o700)
            from shutil import copyfile
            copyfile(root / 'scripts/mairon_release_select.py', stage / 'mairon_release_select.py')
            (stage / 'asc.py').write_text(
                'import pathlib, sys\nassert sys.argv[1:] == ["reserve"]\npathlib.Path(__file__).with_suffix(".called").touch()\n')
            for opt_in, head, permitted in [('true', OLD, False), ('true', NEW, True), ('false', OLD, True)]:
                with self.subTest(opt_in=opt_in, head=head):
                    effect = stage / 'asc.called'
                    effect.unlink(missing_ok=True)
                    env = {'PATH': str(stage) + ':' + os.environ['PATH'], 'HOME': str(stage),
                           'WORK': str(stage), 'SOURCE_SHA': NEW, 'DEBOUNCED_TIP_ONLY': opt_in,
                           'GITHUB_REPOSITORY': 'fixture/repo', 'FIXTURE_MAIN': head}
                    guard = 'test "$(command -v gh)" = "$WORK/gh" || exit 96\n'
                    p = subprocess.run(['/bin/bash', '--noprofile', '--norc', '-c', guard + run],
                                       env=env, capture_output=True, text=True)
                    self.assertNotEqual(p.returncode, 96, 'live gh must never be available to this test')
                    self.assertEqual(p.returncode == 0, permitted, p.stderr)
                    self.assertEqual(effect.exists(), permitted)
