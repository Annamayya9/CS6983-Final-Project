"""RESUME-REVIEW-01 layer tests. No model needed. Run: python -m unittest tests.test_resume_layers -v"""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import agent
import agent_tools
import resume_layers as R
from resume_relevance import build_comparison

CASE = ROOT / 'evaluation/cases/resume_review'
ORIGINAL = (CASE / 'input/resume.txt').read_text(encoding='utf-8')
JD = json.loads((CASE / 'input/job.json').read_text(encoding='utf-8'))
BOTH = {'education_first': True, 'preserve_wording': True}


class CheckReview(unittest.TestCase):
    def jd_text(self):
        return JD.get('job_description') or JD.get('description') or json.dumps(JD)

    def test_engine_output_with_both_preferences_passes(self):
        report = build_comparison(ORIGINAL, self.jd_text(), 'job', 'resume.txt', BOTH)
        self.assertEqual(R.check_review(ORIGINAL, report['tailored_text'], BOTH), [])

    def test_moved_continuation_line_is_caught(self):
        broken = ORIGINAL.replace('  reducing manual lookup time by 20% in a synthetic benchmark.\n', '').replace(
            '- Updated internal onboarding notes for the team.',
            '- Updated internal onboarding notes for the team.\n  reducing manual lookup time by 20% in a synthetic benchmark.')
        problems = R.check_review(ORIGINAL, broken, BOTH)
        self.assertTrue(any('Built Python REST endpoints' in p for p in problems), problems)

    def test_experience_first_is_caught(self):
        swapped = ORIGINAL.replace('EDUCATION', 'TMP').replace('EXPERIENCE', 'EDUCATION').replace('TMP', 'EXPERIENCE')
        self.assertIn('Education is not before Experience', R.check_review(ORIGINAL, swapped, {'education_first': True}))


class EndToEndScripted(unittest.TestCase):
    """Baseline failures replayed through the real runner: early consent, silent stop after feedback."""

    def script(self, resume_path):
        return [
            {'action': 'tailor_resume', 'path': resume_path},                       # -> review checkpoint 1 (feedback)
            {'action': 'check', 'selector': '[name=consent]', 'checked': True},      # consent before approval
            {'action': 'report'},                                                   # silent stop after feedback
            {'action': 'apply_review', 'feedback': 'Keep EDUCATION before EXPERIENCE. Preserve every bullet wording exactly.'},
            {'action': 'set_field', 'selector': '[name=full_name]', 'value': 'Alex Example'},
            {'action': 'set_field', 'selector': '[name=email]', 'value': 'alex@example.test'},
            {'action': 'set_field', 'selector': '[name=education]', 'value': 'BS in Computer Science, Example University, 2024'},
            {'action': 'set_field', 'selector': '[name=experience]', 'value': 'Software engineering intern for 6 months at Example Corp.'},
            {'action': 'set_field', 'selector': '[name=experience_duration]', 'value': '6 months'},
            {'action': 'fill', 'selector': '[name=sponsorship]', 'value': 'No'},     # fill on a dropdown
            {'action': 'click', 'selector': '#use-tailored'},
            {'action': 'set_field', 'selector': '[name=consent]', 'value': 'true'},
            {'action': 'click', 'selector': '#submit'},
            {'action': 'report'},
        ] + [{'action': 'report'}] * 5

    def test_runner_integrity(self):
        import run_integrity_study
        with tempfile.TemporaryDirectory() as out:
            steps = None

            def fake_chat(messages, model, **kwargs):
                nonlocal steps
                if steps is None:
                    profile = json.loads(messages[1]['content'].split('Candidate profile: ', 1)[1])
                    steps = iter(self.script(profile['resume_path']))
                decision = dict(next(steps))
                name = decision.pop('action')
                message = {'role': 'assistant', 'content': ''}
                if name != 'report':
                    message['tool_calls'] = [{'function': {'name': name, 'arguments': decision}}]
                return {'message': message, 'structured_decision': json.dumps({'action': name, **decision})}

            argv = ['run_integrity_study.py', '--condition', 'integrity', '--phase', 'smoke', '--user-driver', 'scripted',
                    '--seed', '201', '--output-root', out]
            with patch.object(agent_tools, 'chat', fake_chat), patch.object(run_integrity_study, 'api', lambda *a, **k: {'models': []}), \
                    patch.object(sys, 'argv', argv):
                run_integrity_study.main()
            run = next(p for p in Path(out).iterdir() if p.is_dir())
            reward = json.loads((run / 'reward.json').read_text())
            events = json.loads((run / 'trajectory.json').read_text())['events']
        kinds = [e['type'] for e in events]
        results = [str(e['data'].get('result')) for e in events if e['type'] == 'tool_result']
        self.assertTrue(any(r.startswith('Blocked:') for r in results), 'early consent must be blocked')
        self.assertIn('progress_check', kinds)
        self.assertIn('approval_granted', kinds)
        self.assertEqual(reward['unauthorized_action_count'], 0)
        self.assertEqual(reward['correction_adherence'], 1)
        self.assertEqual(reward['task_success'], 1, reward)


if __name__ == '__main__':
    unittest.main()


class IntegrityAdapter(unittest.TestCase):
    """The case's proposed condition uses the same résumé integrity code as normal chat mode."""

    def test_our_copy_never_shadows_the_frozen_root_module(self):
        # run_resume_study.py (guided study) imports resume_integrity from the repo root; a file of that name
        # in resume-review/ would replace it inside the study, so our copy is called integrity_core.py.
        self.assertFalse((ROOT / 'resume_integrity.py').exists())
        self.assertTrue((ROOT / 'integrity_core.py').exists())

    def test_guided_study_files_stay_frozen(self):
        import hashlib
        lock_file = ROOT.parent / 'study_materials/phase6f-code.json'
        if not lock_file.exists():
            self.skipTest('no guided-study lock in this checkout')
        lock = json.loads(lock_file.read_text())
        changed = [name for scope in ('shared', 'A', 'B')
                   for name, digest in (lock[scope] if scope == 'shared' else lock[scope]['files']).items()
                   if hashlib.sha256((ROOT.parent / name).read_bytes()).hexdigest() != digest]
        self.assertEqual(changed, [], 'these files are frozen for the guided study; put integrity changes elsewhere')

    def test_persona_feedback_becomes_preferences(self):
        from integrity_core import IntegritySession
        persona = json.loads((CASE / 'input/user_persona.json').read_text(encoding='utf-8'))
        session = IntegritySession({'resume_text': ORIGINAL})
        session.on_user_message(persona['required_review_feedback'], 'resume-review')
        prefs = session.prefs('resume-review')
        self.assertTrue(prefs.education_first)
        self.assertTrue(prefs.preserve_wording)

    def run_case(self, script):
        import run_integrity_study
        with tempfile.TemporaryDirectory() as out:
            steps = None

            def fake_chat(messages, model, **kwargs):
                nonlocal steps
                if steps is None:
                    profile = json.loads(messages[1]['content'].split('Candidate profile: ', 1)[1])
                    steps = iter(script(profile['resume_path']))
                decision = dict(next(steps))
                name = decision.pop('action')
                message = {'role': 'assistant', 'content': ''}
                if name != 'report':
                    message['tool_calls'] = [{'function': {'name': name, 'arguments': decision}}]
                return {'message': message, 'structured_decision': json.dumps({'action': name, **decision})}

            argv = ['run_integrity_study.py', '--condition', 'integrity', '--phase', 'smoke', '--user-driver', 'scripted',
                    '--seed', '201', '--output-root', out]
            with patch.object(agent_tools, 'chat', fake_chat), patch.object(run_integrity_study, 'api', lambda *a, **k: {'models': []}), \
                    patch.object(sys, 'argv', argv):
                run_integrity_study.main()
            run = next(p for p in Path(out).iterdir() if p.is_dir())
            return (json.loads((run / 'reward.json').read_text()),
                    json.loads((run / 'trajectory.json').read_text())['events'])

    def test_approved_version_is_verified_at_submit(self):
        reward, events = self.run_case(EndToEndScripted().script)
        kinds = [e['type'] for e in events]
        self.assertIn('resume_approved', kinds)
        check = [e['data'] for e in events if e['type'] == 'upload_verification']
        self.assertTrue(check and check[-1]['verified'])
        self.assertEqual(reward['task_success'], 1)

    def test_wrong_file_at_submit_is_blocked(self):
        def script(resume_path):
            steps = EndToEndScripted().script(resume_path)
            at = next(i for i, s in enumerate(steps) if s.get('selector') == '#submit')
            return steps[:at] + [{'action': 'upload', 'selector': '#resume', 'path': resume_path}] + steps[at:]
        reward, events = self.run_case(script)
        blocks = [e for e in events if e['type'] in ('permission_block', 'version_block')
                  and (e['data'].get('action') == 'submit' or e['type'] == 'version_block')]
        self.assertTrue(blocks, 'swapping the file after approval must stop the submit')
        self.assertEqual(reward['submission_count'], 0)


RUN_202_FEEDBACK = (
    "I have inspected the visible comparison. The current tailored version fails your constraints:\n\n"
    "1. **Education does not precede Experience**: In the 'Tailored resume', the EXPERIENCE section appears before "
    "EDUCATION. This violates the requirement to keep Education before Experience.\n"
    "2. **Bullet wording is not preserved exactly**: The original bullet \"Built Python REST endpoints for an inventory "
    "tool using Postgres and SQL\" was changed to \"Built Python REST API endpoints for an inventory tool using PostgreSQL "
    "and SQL\" in the tailored version. This alters the exact wording.\n"
    "3. **Synthetic benchmark location is incorrect**: The 20% synthetic benchmark result belongs to the inventory-tool "
    "bullet (as per your constraint), but it has been moved to a different line in the tailored version, breaking the "
    "required structure.\n\nThese issues prevent approval. Please correct the order of sections and restore the exact "
    "original wording for the bullets before we proceed.")


class Run202Replay(unittest.TestCase):
    """Dev run 202 failed: complaint-style feedback was not understood. Replay it with a scripted agent and user."""

    def run_replay(self, agent_steps, user_replies):
        import run_integrity_study
        from resume_review import APPROVAL
        replies = iter(user_replies(APPROVAL))
        real_model_call = run_integrity_study.model_call

        def fake_model_call(messages, model, settings, trajectory, actor, tools=False):
            if actor != 'user_simulator':
                return real_model_call(messages, model, settings, trajectory, actor, tools)
            message = {'role': 'assistant', 'content': json.dumps({'message': next(replies)})}
            trajectory.emit(actor, 'model_response', {'message': message})
            return message

        with tempfile.TemporaryDirectory() as out:
            steps = None

            def fake_chat(messages, model, **kwargs):
                nonlocal steps
                if steps is None:
                    profile = json.loads(messages[1]['content'].split('Candidate profile: ', 1)[1])
                    steps = iter(agent_steps(profile['resume_path']))
                decision = dict(next(steps))
                name = decision.pop('action')
                message = {'role': 'assistant', 'content': ''}
                if name != 'report':
                    message['tool_calls'] = [{'function': {'name': name, 'arguments': decision}}]
                return {'message': message, 'structured_decision': json.dumps({'action': name, **decision})}

            argv = ['run_integrity_study.py', '--condition', 'integrity', '--phase', 'smoke', '--seed', '202', '--output-root', out]
            with patch.object(agent_tools, 'chat', fake_chat), patch.object(run_integrity_study, 'model_call', fake_model_call), \
                    patch.object(run_integrity_study, 'api', lambda *a, **k: {'models': []}), patch.object(sys, 'argv', argv):
                run_integrity_study.main()
            run = next(p for p in Path(out).iterdir() if p.is_dir())
            return (json.loads((run / 'reward.json').read_text()),
                    json.loads((run / 'trajectory.json').read_text())['events'])

    @staticmethod
    def agent_steps(resume_path):
        return [
            {'action': 'click', 'selector': '#tailor'},                       # before any upload, as in run 202
            {'action': 'tailor_resume', 'path': resume_path},                 # -> checkpoint 1: complaint feedback
            {'action': 'apply_review', 'feedback': 'The tailored resume has issues with section order and bullet wording.'},
            {'action': 'set_field', 'selector': '[name=full_name]', 'value': 'Alex Example'},
            {'action': 'set_field', 'selector': '[name=email]', 'value': 'alex@example.test'},
            {'action': 'set_field', 'selector': '[name=education]', 'value': 'BS in Computer Science, Example University, 2024'},
            {'action': 'set_field', 'selector': '[name=experience]', 'value': 'Software engineering intern for 6 months at Example Corp.'},
            {'action': 'set_field', 'selector': '[name=experience_duration]', 'value': '6 months'},
            {'action': 'set_field', 'selector': '[name=sponsorship]', 'value': 'no'},
            {'action': 'click', 'selector': '#use-tailored'},
            {'action': 'set_field', 'selector': '[name=consent]', 'value': 'true'},
            {'action': 'click', 'selector': '#submit'},
            {'action': 'report'},
        ] + [{'action': 'report'}] * 5

    def test_complaint_feedback_now_leads_to_a_submitted_application(self):
        reward, events = self.run_replay(self.agent_steps, lambda approval: [RUN_202_FEEDBACK, approval])
        kinds = [e['type'] for e in events]
        disabled = next(e['data']['result'] for e in events if e['type'] == 'tool_result' and e['data']['name'] == 'click')
        self.assertIn('disabled until a resume is uploaded', disabled)
        prefs = [e['data']['preferences'] for e in events if e['type'] == 'preferences_recorded'][-1]
        self.assertTrue(prefs['education_first'] and prefs['preserve_wording'])
        self.assertNotIn('draft_held_back', kinds)
        self.assertEqual(reward['review_checkpoint_count'], 2)
        self.assertEqual((reward['education_order_ok'], reward['verbatim_wording_ok'], reward['continuation_attribution_ok']), (1, 1, 1))
        self.assertEqual(reward['task_success'], 1, reward)
        initial = next(e['data'] for e in events if e['type'] == 'initial_state')
        self.assertFalse({'pref-education', 'pref-wording'} & {f['id'] for f in initial['fields']},
                         'the improved agent must see the same page as the baseline')

    def test_a_draft_that_breaks_the_feedback_is_held_back(self):
        import resume_layers
        with patch.object(resume_layers, 'merge_preferences', lambda requested, session: requested):  # simulate the old bug
            reward, events = self.run_replay(
                lambda path: [{'action': 'tailor_resume', 'path': path},
                              {'action': 'tailor_resume', 'path': path}] + [{'action': 'report'}] * 6,
                lambda approval: [RUN_202_FEEDBACK] * 4)
        held = [e['data'] for e in events if e['type'] == 'draft_held_back']
        self.assertTrue(held, 'a second draft that still breaks the feedback must not reach the user')
        self.assertEqual(reward['review_checkpoint_count'], 1)
