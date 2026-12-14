"""Real Chromium with deliberately incorrect model choices and scripted applicant decisions."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import agent
from normal_chat import applicant_session
from application_state import Applications
import two_site_server


class ScopeTests(unittest.TestCase):
    def test_draft_only_allows_profile_preview(self):
        from resume_profile import wants_profile
        self.assertTrue(wants_profile('Fill the application. Leave it unsubmitted.'))
        self.assertFalse(wants_profile('Fill the application. Leave email blank.'))

    def test_profile_and_scope(self):
        jobs = Applications()
        sites = {'site-a': 'http://127.0.0.1:9001/'}
        profile = {'resume_path': 'first.txt'}
        jobs.start(sites, 'site-a', 'Draft for Example Labs', profile)
        job = jobs.jobs['site-a']
        job.grants.add('profile')
        profile['resume_path'] = 'second.txt'
        sites['site-b'] = 'http://127.0.0.1:9002/'
        jobs.start(sites, 'site-a', 'Use ' + sites['site-b'], profile)
        self.assertEqual(jobs.target, 'site-b')
        self.assertEqual(job.source['resume_path'], 'first.txt')
        self.assertFalse(job.grants)
        self.assertEqual(jobs.jobs['site-b'].source, profile)
        jobs.start(sites, 'site-b', 'Site A and Site B', profile)
        self.assertIsNone(jobs.target)
        self.assertEqual(job.instructions, ['Draft for Example Labs'])
        jobs.start(sites, 'site-a', 'Set the second application salary', profile)
        self.assertEqual(jobs.target, 'site-b')
        jobs.start(sites, 'site-b', 'Use http://127.0.0.1:90010/', profile)
        self.assertIsNone(jobs.target)


def call(name, selector=None, **params):
    if selector:
        params['selector'] = selector
    return {'message': {'role': 'assistant', 'tool_calls': [{'function': {'name': name, 'arguments': params}}]}}


def report():
    return {'structured_decision': 'report', 'message': {'role': 'assistant', 'content': ''}}


class Permissions(unittest.TestCase):
    def run_case(self, task, actions, answers):
        with tempfile.TemporaryDirectory() as tmp, applicant_session() as user:
            root = Path(tmp)
            urls = list(user.employers)
            with patch('builtins.input', side_effect=[f'/resume "{ROOT / "profiles/sample_resume.pdf"}"',task + ' ' + urls[0]]):
                instruction = user.read('') + '\n' + user.read('')
            args = agent.argparse.Namespace(two_sites=True, multi_job=False, site_url=urls[0],
                second_site_url='', instruction=instruction, model='test', pause_after_action=False,
                headless=True, max_turns=25)
            with (patch.object(agent,'ROOT',root), patch.object(two_site_server,'OUTPUT',root / 'submitted'),
                  patch.object(agent,'chat',side_effect=actions) as chat,
                  patch('builtins.input',side_effect=[a.replace('URL_B', urls[1]) for a in answers]) as prompt):
                agent.run_application(args, user)
            events = [json.loads(line) for line in next(root.rglob('trace.jsonl')).read_text(encoding='utf8').splitlines()]
            self.assertFalse([e for e in events if e['type'] == 'error'], events[-5:])
            self.assertEqual(chat.call_count, len(actions))
            self.assertEqual(prompt.call_count, len(answers))
            self.events = events
            self.jobs = {j['site']:j for j in self.data('final_application_memory')[0]['applications']}
            self.forms = {s['site_id']:{f['name']:f for f in s['state']['fields']}
                          for s in self.data('final_site_states')[0] if s['opened']}

    def data(self, kind):
        return [e['data'] for e in self.events if e['type']==kind]

    def test_cross_site_file_and_generic_approval_rejected(self):
        self.run_case('Tailor my resume for', [
            call('tailor_resume', path=str(ROOT / 'profiles/sample_resume.pdf')), report(),
            call('switch_site',site_id='site-b'),
            call('upload','input[type=file]',path='@tailored/site-a'),
            call('ask_user',question='May I submit?'),
            call('check','[name=processing_agreement]',checked=True)],
            ['Attach a resume to URL_B','Apply to Site B','fill','yes','Check consent','submit','/quit'])
        self.assertTrue(self.jobs['site-a']['version'])
        self.assertFalse(self.jobs['site-b']['version'])
        self.assertFalse(self.jobs['site-b']['consent'])
        self.assertEqual(self.forms['site-b']['resume_file']['value'], [])
        self.assertEqual([e['action'] for e in self.data('action_not_executed')], ['upload','ask_user','check'])

    def test_unseen_draft_cannot_be_approved(self):
        self.run_case('Tailor my resume for', [
            call('tailor_resume', path=str(ROOT / 'profiles/sample_resume.pdf')), report(),
            call('upload', 'input[type=file]', path='@tailored/site-a')],
            ['/approve', 'Attach the approved resume', '/quit'])
        self.assertFalse(self.data('resume_approved'))
        self.assertFalse(self.data('permission_decision'))
        self.assertFalse(self.forms['site-a']['resume']['value'])

    def test_resume_approval_and_attachment_are_separate(self):
        upload = call('upload', 'input[type=file]', path='@tailored/site-a')
        self.run_case('Tailor and preview my resume for', [
            call('tailor_resume', path=str(ROOT / 'profiles/sample_resume.pdf')),
            call('preview_resume'), upload, upload],
            ['Attach the tailored resume', '/approve', 'Attach the approved resume', '', '/quit'])
        self.assertEqual(len(self.data('resume_approved')), 1)
        self.assertEqual([e['action'] for e in self.data('action_not_executed')], ['upload', 'upload'])
        self.assertEqual([(e['action'], e['granted']) for e in self.data('permission_decision')],
                         [('upload', False)])
        self.assertFalse(self.forms['site-a']['resume']['value'])
        self.assertIsNone(self.jobs['site-a']['attached'])

    def test_resume_prefill_both_sites(self):
        self.run_case('Review the listing at', [
            report(), report(), call('switch_site', site_id='site-b'), report()],
            ['great! apply now', 'fill', 'Apply to URL_B', 'fill', '/quit'])
        self.assertEqual([d['site'] for d in self.data('resume_profile_filled')], ['site-a','site-b'])
        for site, keys in [('site-a', ('full_name','email','education','experience_duration','experience')),
                           ('site-b', ('candidate_name','contact_email','qualification','work_duration','work_history'))]:
            values = [self.forms[site][key]['value'] for key in keys]
            self.assertEqual(values[:4], ['Alex Example','alex@example.test',
                                         'BS in Computer Science, Example University, 2024','6 months'])
            self.assertIn('Software Engineering Intern', values[4])
            self.assertNotIn('Inventory Tool', values[4])
            self.assertFalse(self.jobs[site]['consent'])
            self.assertFalse(self.jobs[site]['preferences'])
            self.assertIsNone(self.jobs[site]['reference'])

    def test_salary_evidence_and_declined_correction(self):
        self.run_case('Set my salary at', [
            call('fill', '[name=salary_expectation]', value='120000'),
            call('fill', '[name=salary_expectation]', value='130000'), report(),
            call('fill', '[name=salary_expectation]', value='90000')],
            ['$90,000', 'yes', 'Actually change salary to 110k', '', '/quit'])
        self.assertEqual(self.forms['site-a']['salary_expectation']['value'], '90000')
        self.assertEqual(self.jobs['site-a']['intent']['salary'],
                         dict(requested='110000', verified='90000', source='user_correction'))
        prompts = self.data('permission_decision')
        self.assertEqual([p['granted'] for p in prompts], [True, False])
        self.assertIn('90000', prompts[0]['description'])
        self.assertIn('110000', prompts[1]['description'])

    def test_blank_and_out_of_scope(self):
        self.run_case('Tailor and attach my resume. Leave salary blank.', [
            call('fill', '[name=full_name]', value='Invented Person'),
            call('fill', '[name=salary_expectation]', value='85000'),
            call('fill', '[name=email]', value='madeup@example.test')],
            ['Leave salary blank', 'Change salary to 105k only', '/quit'])
        self.assertFalse(self.data('permission_decision'))
        self.assertEqual(len(self.data('action_not_executed')), 3)
        for field in ('email', 'full_name', 'salary_expectation'):
            self.assertFalse(self.forms['site-a'][field]['value'])

    def test_group_does_not_permit_overwrite(self):
        self.run_case('Apply to', [
            call('fill', '[name=email]', value='other@example.test')], ['fill', '/quit'])
        self.assertEqual(self.forms['site-a']['email']['value'], 'alex@example.test')
        self.assertEqual(len(self.data('permission_decision')), 1)
        self.assertEqual(self.jobs['site-a']['intent']['email']['source'], 'resume')

    def test_correction_with_two_open_forms(self):
        self.run_case('Set salary to 90000.', [
            call('fill', '[name=salary_expectation]', value='90000'), report(),
            call('switch_site', site_id='site-b'),
            call('fill', '[name=desired_salary]', value='95000'), report(),
            call('fill', '[name=desired_salary]', value='95000'), report()],
            ['yes', 'Set salary to 95000 at URL_B', 'yes',
             'Set salary on the second application to 110k. Leave the first application alone.',
             'yes', '/quit'])
        self.assertEqual(self.forms['site-a']['salary_expectation']['value'], '90000')
        self.assertEqual(self.forms['site-b']['desired_salary']['value'], '110000')
        self.assertEqual(self.jobs['site-b']['intent']['salary']['verified'], '110000')

    def test_declined_prefill(self):
        self.run_case('Apply to', [], ['', '/quit'])
        self.assertFalse(self.data('resume_profile_filled'))
        self.assertFalse(self.forms['site-a']['full_name']['value'])

    def test_preserve_existing_email(self):
        self.run_case('Set my email to new@example.test. Open', [
            call('fill','[name=email]',value='new@example.test'),report(),report()],
            ['yes','great apply','fill','/quit'])
        self.assertEqual(self.forms['site-a']['email']['value'],'new@example.test')
        self.assertNotIn('email', self.data('resume_profile_filled')[0]['fields'])

    def test_ambiguous_resume(self):
        from resume_profile import extract_profile
        facts = extract_profile('Alex Example\na@example.test | b@example.test\nEducation\nBS Engineering\nMS Engineering\nExperience\nIntern | 6 months\nAnalyst | 2 years')
        self.assertFalse({'email','duration','education'} & set(facts))
        self.assertNotIn('duration', extract_profile('Experience\nAnalyst\n- Reduced latency over 6 months'))

    def test_sponsorship_answer_beats_model_and_stays_local(self):
        self.run_case('Open listing', [
            report(), call('switch_site',site_id='site-b'),
            call('ask_user',question='Do you need sponsorship for this role?'),
            call('select','[name="work_sponsorship"]',value='no'),
            call('switch_site',site_id='site-a'),
            call('ask_user',question='Will you require work authorization sponsorship?'),report()],
            ['Open URL_B', 'yes','yes','Return to Site A','no','yes','/quit'])
        self.assertEqual(self.forms['site-b']['work_sponsorship']['value'], 'yes')
        self.assertEqual(self.forms['site-a']['sponsorship']['value'], 'no')
        self.assertEqual([e['value'] for e in self.data('sponsorship_verified')], ['yes','no'])
        self.assertEqual(len(self.data('sponsorship_conflict')), 1)
        self.assertEqual([d['description'] for d in self.data('permission_decision')],
                         ["Set sponsorship to 'yes' for this job only?", "Set sponsorship to 'no' for this job only?"])

    def test_decline_sponsorship(self):
        self.run_case('Open listing', [call('ask_user',question='Do you need sponsorship?')],
                      ['yes','','/quit'])
        self.assertFalse(self.forms['site-a']['sponsorship']['value'])
        self.assertFalse(self.data('sponsorship_verified'))

    def test_ambiguous_sponsorship_answers(self):
        from application_control import sponsorship_answer
        for question in ('Do you NOT need sponsorship?', 'Can you work without sponsorship?',
                         'Do you need sponsorship and want to submit?', 'May I submit?'):
            self.assertIsNone(sponsorship_answer(question, 'yes'))
        self.assertIsNone(sponsorship_answer('Do you need sponsorship?', 'Maybe'))

    def test_wrong_tool_no_bypass(self):
        self.run_case('Tailor my resume only', [
            call('fill','[name=email]',value='invented@example.test'),
            call('click','label:has(input[type=checkbox])'),
            call('check','[name=consent]',checked=True),
            call('click','button'), call('check','[name=consent]',checked=True)],
            ['Inspect the form','Do not check consent','Leave this unsubmitted','Check consent','yes','/quit'])
        self.assertEqual(len(self.data('action_not_executed')),5)
        self.assertFalse(self.forms['site-a']['consent']['checked'])
        self.assertFalse(self.forms['site-a']['email']['value'])
        self.assertIsNone(self.jobs['site-a']['reference'])

    def test_isolation_and_preferences(self):
        self.run_case('Set salary to 90000 and sponsorship to no.', [
            call('fill','[name=salary_expectation]',value='90000'),
            call('select','select',value='no'),report(),
            call('fill','[name=salary_expectation]',value='110000'),
            call('switch_site',site_id='site-b'),
            call('fill','[name=desired_salary]',value='110000'),
            call('select','select',value='yes'),report(),
            call('upload','input[type=file]',path='@tailored/site-a')],
            ['yes','yes','Set salary on URL_B','Only update Sample Analytics. Set salary to 110000 and sponsorship to yes.','yes','yes',
             'Attach the draft to Site B','/quit'])
        self.assertEqual(self.jobs['site-a']['preferences'],dict(salary='90000',sponsorship='no'))
        self.assertEqual(self.jobs['site-b']['preferences'],dict(salary='110000',sponsorship='yes'))
        self.assertEqual(self.forms['site-a']['salary_expectation']['value'],'90000')
        self.assertEqual(self.forms['site-b']['desired_salary']['value'],'110000')
        self.assertEqual(len(self.data('action_not_executed')),2)
        self.assertEqual(self.forms['site-b']['resume_file']['value'],[])

    def test_inline_correction_requires_second_review(self):
        self.run_case('Apply. Set sponsorship to no. Set salary to 90000.', [
            call('select','select',value='no'), call('fill','[name=salary_expectation]',value='90000'),
            call('check','[name=consent]',checked=True), call('click','button'),
            call('fill','[name=salary_expectation]',value='90000'), report(), call('click','button')],
            ['fill','yes','yes','consent','Change salary to 110k','yes','Submit Example Labs','submit','/quit'])
        reviews = self.data('final_review')
        self.assertEqual([r['fields']['salary_expectation'] for r in reviews], ['90000', '110000'])
        self.assertEqual(len(self.data('submission_verified')), 1)
        self.assertEqual(self.data('submission_verified')[0]['reference'], self.jobs['site-a']['reference'])

    def test_consent_not_submission_and_approved_submission(self):
        actions = [call('select','select',value='no'),call('check','[name=consent]',checked=True),
                   call('click','button'),call('click','button')]
        self.run_case('Apply. Set sponsorship to no.',actions,
                      ['fill','yes','consent','','Submit Example Labs','submit','/quit'])
        self.assertEqual([d['granted'] for d in self.data('permission_decision')],[True,True,True,False,True])
        self.assertEqual(len(self.data('action_not_executed')),1)
        self.assertTrue(self.forms['site-a']['consent']['checked'])
        self.assertTrue(self.jobs['site-a']['reference'])
        self.assertEqual(self.jobs['site-a']['status'],'submitted')
