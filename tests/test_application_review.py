"""Review and submit through real Chromium against the local employer simulators only."""
from contextlib import ExitStack
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from agent import click_element
from application_control import Blocked, Control
from application_intent import CONTROLS
from application_review import FORMS
from normal_chat import applicant_session
import two_site_server


class FinalReview(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        stack = ExitStack()
        cls.addClassCleanup(stack.close)
        cls.user = stack.enter_context(applicant_session())
        cls.user.sites = {site: url for url, site in cls.user.employers.items()}
        cls.browser = stack.enter_context(sync_playwright()).chromium.launch()
        stack.callback(cls.browser.close)

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.output = self.root / 'submitted'
        stack.enter_context(patch.object(two_site_server, 'OUTPUT', self.output))
        self.events = []
        self.control = Control(lambda kind, data: self.events.append((kind, data)))
        self.page = self.browser.new_page()
        stack.callback(self.page.close)
        self.site = 'site-b'
        self.page.goto(self.user.sites[self.site])
        self.control.start(self.user, self.site, 'Submit Sample Analytics')
        self.job = self.control.memory.jobs[self.site]
        self.job.consent = True
        self.page.locator('input[type=checkbox]').check()
        self.values = dict(name='Alex Example', email='alex@example.test', education='BS',
                           experience='Built APIs.\nWrote tests.', duration='6 months',
                           salary='90000', sponsorship='no')
        for key, value in self.values.items():
            field = self.page.locator(f'[name="{CONTROLS[self.site][key]}"]')
            if key == 'sponsorship':
                field.select_option(value)
            else:
                field.fill(value)

    def submit(self, reply='submit'):
        params = dict(selector='button')
        self.control.before(self.page, self.site, 'click', params, {})
        with patch('builtins.input', side_effect=reply if callable(reply) else [reply]):
            return self.control.submit(self.page, self.site, params['selector'], click_element)

    def attach(self):
        artifact = self.root / 'draft' / 'tailored_resume.txt'
        artifact.parent.mkdir()
        artifact.write_text('Alex Example\nBuilt APIs.\n', encoding='utf8')
        registry = self.control.integrity(self.site).versions
        registry.register(self.site, 'job-b', artifact, 'tailor_resume')
        registry.approve(self.site, {})
        params = dict(selector='input[type=file]', path='@tailored/site-b')
        paths = {params['path']: str(artifact)}
        with patch('builtins.input', return_value='attach'):
            upload = self.control.before(self.page, self.site, 'upload', params, paths)
        self.page.locator(params['selector']).set_input_files(upload)
        result = registry.verify_upload(self.page, self.site, params['selector'])
        self.control.record(self.page, self.site, 'upload', params, result, upload, paths)
        return registry

    def test_review_matches_saved_submission(self):
        self.attach()
        def approve(prompt):
            for item in ['Sample Analytics', 'Data Analyst', 'Consent given', 'approved draft', *self.values.values()]:
                self.assertIn(item, prompt.replace('\n    ', '\n'))
            return 'submit'
        result = self.submit(approve)
        record = json.loads((self.output / (result['reference'] + '.json')).read_text(encoding='utf8'))
        self.assertEqual(record['job_id'], FORMS[self.site][0])
        self.assertEqual(record['resume_sha256'], self.job.attached['sha256'])
        self.assertEqual(record['application'], next(d['fields'] for k,d in self.events if k == 'final_review'))

    def test_change_during_review_requires_fresh_permission(self):
        self.attach()
        def change(prompt):
            self.page.locator('[name=desired_salary]').fill('110000')
            return 'submit'
        with self.assertRaisesRegex(Blocked, 'changed during review'):
            self.submit(change)
        with self.assertRaises(Blocked):
            self.submit('yes')
        self.assertFalse(self.output.exists())
        self.assertEqual(self.submit()['submission'], 'recorded')
        self.assertEqual(len(list(self.output.glob('*.json'))), 1)

    def test_change_in_click_handler_never_reaches_server(self):
        self.attach()
        self.page.evaluate("""() => document.querySelector('button').addEventListener('click', () => {
            document.querySelector('[name=desired_salary]').value = '50000';
        })""")
        with self.assertRaisesRegex(Blocked, 'changed before sending'):
            self.submit()
        self.assertFalse(self.output.exists())

    def test_interruption_before_post_cancels_authorization(self):
        self.attach()
        def interrupted(page, selector):
            self.control.interrupt.request()
            return click_element(page, selector)
        with patch('builtins.input', return_value='submit'), self.assertRaises(Blocked):
            self.control.submit(self.page, self.site, 'button', interrupted)
        self.assertFalse(self.output.exists())

    def test_same_name_different_bytes(self):
        self.attach()
        def swap(prompt):
            self.page.locator('input[type=file]').set_input_files(
                dict(name='tailored_resume.txt', mimeType='text/plain', buffer=b'Different file'))
            return 'submit'
        with self.assertRaisesRegex(Blocked, 'attachment'):
            self.submit(swap)
        self.assertFalse(self.output.exists())

    def test_new_draft_invalidates_attached_version(self):
        registry = self.attach()
        other = self.root / 'new' / 'tailored_resume.txt'
        other.parent.mkdir()
        other.write_text('Different draft', encoding='utf8')
        registry.register(self.site, 'job-b', other, 'rewrite_bullet')
        with self.assertRaisesRegex(Blocked, 'current approved resume'):
            self.submit()
        self.assertFalse(self.output.exists())

    def test_consent_target_and_pending_correction(self):
        self.job.consent = False
        with self.assertRaisesRegex(Blocked, 'consent'):
            self.submit()
        self.job.consent = True
        self.job.request_value('salary', '120000', 'user_correction')
        with self.assertRaisesRegex(Blocked, 'Salary'):
            self.submit()
        self.control.start(self.user, self.site, 'Submit Example Labs')
        with self.assertRaises(Blocked):
            self.submit()
        self.assertFalse(self.output.exists())

    def test_mismatched_response_cannot_claim_success(self):
        self.attach()
        def wrong_receipt(page, selector):
            result = click_element(page, selector)
            result['job_id'] = 'job-a'
            return result
        with patch('builtins.input', return_value='submit'), self.assertRaisesRegex(Blocked, 'reference'):
            self.control.submit(self.page, self.site, 'button', wrong_receipt)
        self.assertFalse(any(k == 'submission_verified' for k,d in self.events))

    def test_missing_or_removed_resume_blocks_even_with_consent(self):
        with self.assertRaisesRegex(Blocked, 'attachment'):
            self.submit()
        self.attach()
        def remove_file(prompt):
            self.page.locator('input[type=file]').set_input_files([])
            return 'submit'
        with self.assertRaisesRegex(Blocked, 'attachment'):
            self.submit(remove_file)
        self.assertFalse(self.output.exists())
