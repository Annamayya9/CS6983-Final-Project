import unittest
from unittest.mock import patch
from types import SimpleNamespace

from application_control import Blocked, Control
from application_intent import instructions, question_field


class IntentTests(unittest.TestCase):
    def setUp(self):
        self.user = SimpleNamespace(sites={'site-a': 'http://localhost:1/', 'site-b': 'http://localhost:2/'},
                                    profile={}, attachment=False)
        self.control = Control(lambda *args: None)

    def test_correction(self):
        self.control.start(self.user, 'site-a', 'Set salary on Site B to $90,000')
        a, b = self.control.memory.jobs.values()
        b.intent['salary']['verified'] = '90000'
        self.control.start(self.user, 'site-a', 'Change salary on the second application to 110k. Leave the first application alone.')
        self.assertEqual(a.intent, {})
        self.assertEqual(b.intent['salary'], dict(requested='110000', verified='90000', source='user_correction'))

    def test_unknown_blank_and_ambiguous(self):
        for text in ('Set salary', 'Salary 90k or 100k', 'Do not set salary to 90k', 'Salary 90k and salary 100k'):
            self.assertEqual(instructions(text)[1], {})
        self.assertEqual(instructions('Leave salary blank')[1], {'salary': ''})

    def test_question(self):
        self.control.start(self.user, 'site-a', 'Apply but do not submit')
        q = 'What is your expected salary?'
        self.control.asking(self.user, 'site-a', q)
        call = self.control.response(self.user, 'site-a', q, '$110,000')
        self.assertEqual(call['function']['arguments']['value'], '110000')
        self.assertIn('do not submit', self.control.memory.request)
        self.assertIsNone(self.control.pending)
        self.assertIsNone(question_field('What is your email and salary?'))
        self.assertIsNone(question_field('Can you work without sponsorship?'))

    def test_unrelated_changes_fail_verification(self):
        self.control.start(self.user, 'site-a', 'Set salary to 90000')
        job = self.control.memory.jobs['site-a']
        before = {('site-a', 'salary_expectation'): '', ('site-b', 'contact_email'): 'old'}
        for pair in before:
            after = {**before, ('site-a', 'salary_expectation'): '90000', pair: 'unexpected'}
            with patch.object(self.control, 'snapshot', return_value=after), self.assertRaises(Blocked):
                self.control.verify(job, before, {'salary': '90000'})
            self.assertIsNone(job.intent['salary']['verified'])

    def test_profile_fields(self):
        self.assertEqual(instructions('My name is Alex Example. Email: name@example.test. '
                                      'Set education to BS, experience duration to 6 months '
                                      'and work history to Engineering intern.')[1],
                         dict(name='Alex Example', email='name@example.test', education='BS',
                              duration='6 months', experience='Engineering intern'))

    def test_resume_preferences_follow_requested_employer(self):
        self.user.profile = {'resume_path': 'first.pdf'}
        self.control.start(self.user, 'site-a', 'Open Example Labs')
        self.control.start(self.user, 'site-a', 'For Sample Analytics, upload it as a Word file.')
        a = self.control.integrity('site-a')
        b = self.control.integrity('site-b')
        self.assertEqual(a.upload_format('site-a'), 'pdf')
        self.assertEqual(b.upload_format('site-b'), 'docx')
        self.user.attachment = True
        self.user.profile = {'resume_path': 'replacement.txt'}
        self.control.start(self.user, 'site-b', '/resume')
        self.assertIs(self.control.integrity('site-a'), a)
        self.assertIsNot(self.control.integrity('site-b'), b)
        self.assertEqual(self.control.integrity('site-b').upload_format('site-b'), 'txt')
