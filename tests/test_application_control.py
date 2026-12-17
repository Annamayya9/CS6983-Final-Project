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
    def run_case(self, task, actions, answers, pause=False):
        with tempfile.TemporaryDirectory() as tmp, applicant_session() as user:
            root = Path(tmp)
            urls = list(user.employers)
            with patch('builtins.input', side_effect=[f'/resume "{ROOT / "profiles/sample_resume.pdf"}"',task + ' ' + urls[0]]):
                instruction = user.read('') + '\n' + user.read('')
            args = agent.argparse.Namespace(two_sites=True, multi_job=False, site_url=urls[0],
                second_site_url='', instruction=instruction, model='test', pause_after_action=pause,
                headless=True, max_turns=25)
            steps = iter(actions)
            def decide(*args, **kwargs):
                action = next(steps)
                if isinstance(action, Exception):
                    raise action
                return action(kwargs) if callable(action) else action
            with (patch.object(agent,'ROOT',root), patch.object(two_site_server,'OUTPUT',root / 'submitted'),
                  patch.object(agent,'chat',side_effect=decide) as chat,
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

    def test_guided_application_uses_approved_history_and_fresh_review(self):
        self.run_case('Review listing at', [
            report(), call('switch_site', site_id='site-b'),
            call('tailor_resume', path=str(ROOT / 'profiles/sample_resume.pdf')),
            call('add_achievement', destination='B9', achievement='Presented weekly.'),
            lambda options: call('move_achievement', **options['move'])],
            ['Tailor and preview my resume for URL_B',
             "please update the 3rd bullet in my experience saying that I've presented work to non-technical people every week",
             'Hey, mb. Add it to the 2nd bullet, not the 3rd one', '/approve',
             'Great! please apply', 'fill', 'Yes', 'yes', '', 'attach', 'consent',
             'Change salary to 110k', 'yes', 'submit', '/quit'])
        job = self.jobs['site-b']
        self.assertTrue(job['reference'])
        self.assertEqual(job['attached']['version'], job['version'])
        self.assertIn('internal application. Presented work to non-technical people every week.',
                      self.forms['site-b']['work_history']['value'])
        self.assertEqual([r['fields']['desired_salary'] for r in self.data('final_review')], ['', '110000'])
        self.assertEqual([d['action'] for d in self.data('permission_decision')],
                         ['resume_profile','sponsorship','upload','consent','submit','salary','submit'])
        self.assertFalse(self.jobs['site-a']['intent'])
        self.assertEqual(len(self.data('submission_verified')), 1)

    def test_verified_sponsorship_ignores_wrong_duplicate_tool(self):
        self.run_case('Set sponsorship to yes.', [
            call('select','select',value='yes'), call('fill','[name=sponsorship]', value='yes')],
            ['yes','/quit'])
        self.assertEqual(len(self.data('duplicate_skipped')), 1)
        self.assertFalse(self.data('action_not_executed'))
        self.assertEqual(len(self.data('permission_decision')), 1)

    def test_submit_requests_missing_consent_and_final_approval(self):
        self.run_case('Fill the application at', [
            call('ask_user', question='Do you need sponsorship for this role? Select Yes or No.'), report()],
            ['fill','Yes','yes','submit the application','','attach','consent','','/quit'])
        self.assertEqual(self.jobs['site-a']['preferences'], {'sponsorship': 'yes'})
        self.assertEqual([d['action'] for d in self.data('permission_decision')],
                         ['resume_profile','sponsorship','upload','consent','submit'])
        self.assertFalse(self.jobs['site-a']['reference'])

    def test_consent_alone_cannot_chain_into_submission(self):
        consent = call('check','[name=consent]',checked=True)
        consent['message']['tool_calls'] += call('click','button')['message']['tool_calls']
        self.run_case('I give consent for', [consent], ['consent','/quit'])
        self.assertTrue(self.jobs['site-a']['consent'])
        self.assertFalse(self.data('final_review'))
        self.assertEqual(self.data('actions_cancelled'), [['click']])

    def test_declining_attachment_stops_submission_even_with_consent(self):
        self.run_case('I give consent for', [call('check','[name=consent]',checked=True)],
                      ['consent', 'please submit it', 'fill', 'yes', 'yes', '', '', '/quit'])
        self.assertTrue(self.jobs['site-a']['consent'])
        self.assertEqual(self.data('permission_decision')[-1]['action'], 'upload')
        self.assertFalse(self.data('permission_decision')[-1]['granted'])
        self.assertFalse(self.data('final_review') or self.data('submission_verified'))

    def test_return_to_job_prompts_for_approved_attachment_consent_then_review(self):
        tailor = call('tailor_resume', path=str(ROOT / 'profiles/sample_resume.pdf'))
        self.run_case('Tailor my resume for', [
            tailor, call('fill', '[name=salary_expectation]', value='100000'), report(),
            call('switch_site', site_id='site-b'), tailor,
            call('add_achievement', destination='B9', achievement='Worked on ETL.')],
            ['/approve', 'Please apply', 'fill', 'yes', 'yes', '$100000', '',
             'set salary to 100000', 'yes', 'Tailor my resume for URL_B',
             'Add that I worked on ETL to the 3rd bullet',
             "great! now let's go back to the example labs job posting, please submit it",
             'attach', 'consent', 'submit', '/quit'])
        self.assertFalse(self.data('error'))
        self.assertEqual([(p['site'], p['action']) for p in self.data('permission_decision')[-3:]],
                         [('site-a', 'upload'), ('site-a', 'consent'), ('site-a', 'submit')])
        review, = self.data('final_review')
        self.assertEqual(review['fields']['salary_expectation'], '100000')
        self.assertEqual(review['version'], self.jobs['site-a']['version'])
        self.assertEqual([s['site'] for s in self.data('submission_verified')], ['site-a'])
        self.assertFalse(self.jobs['site-b']['consent'] or self.jobs['site-b']['attached'])

    def test_model_submit_without_consent_cannot_skip_or_queue_permissions(self):
        submit = call('click', 'button')
        submit['message']['tool_calls'] += call('click', 'button')['message']['tool_calls']
        self.run_case('Fill the application at', [
            call('ask_user', question='Do you need sponsorship?'), report(), submit],
            ['fill', 'no', 'yes', 'Go ahead and submit Example Labs', '', 'attach', '', '/quit'])
        self.assertEqual(self.data('actions_cancelled'), [['click']])
        self.assertEqual(self.data('permission_decision')[-1]['action'], 'consent')
        self.assertFalse(self.data('permission_decision')[-1]['granted'])
        self.assertFalse(self.data('final_review') or self.data('submission_verified'))

    def test_guided_application_refusal_and_pause(self):
        self.run_case('Apply to', [], ['fill','maybe','/pause','/continue','No','yes','','attach','','/quit'])
        self.assertFalse(self.jobs['site-a']['consent'])
        self.assertFalse(self.data('final_review'))
        self.assertEqual(self.jobs['site-a']['preferences'], {'sponsorship': 'no'})
        self.assertEqual(len(self.data('application_continued')), 1)

    def test_generic_attachment_uses_approved_draft_with_permission(self):
        self.run_case('Tailor and preview my resume for', [
            call('tailor_resume', path=str(ROOT / 'profiles/sample_resume.pdf'))],
            ['/approve','please attach my resume','','please attach my resume','attach','/quit'])
        self.assertEqual([d['granted'] for d in self.data('permission_decision')], [False,True])
        self.assertEqual(self.jobs['site-a']['attached']['version'], self.jobs['site-a']['version'])
        self.assertFalse(self.jobs['site-a']['consent'])

    def test_resume_answers_keep_the_bullet_and_never_authorize_form_changes(self):
        self.run_case('Tailor and preview my resume for', [
            call('tailor_resume', path=str(ROOT / 'profiles/sample_resume.pdf')),
            call('ask_user', question='Update the third experience bullet?'),
            call('ask_user', question='What should I add?')],
            ["please update the 3rd bullet in my experience saying that I've presented work to non-technical people every week",
             'yes', 'Update the second experience bullet', 'I wrote tests weekly.', '/quit'])
        edits = self.data('resume_edited')
        self.assertEqual(len(edits), 2)
        self.assertIn('Presented work to non-technical people every week.', edits[0]['changes'][0]['new_text'])
        self.assertIn('Wrote tests weekly.', edits[1]['changes'][0]['new_text'])
        for edit, position in zip(edits, [3, 2]):
            draft = edit['draft']
            key = list(draft['additions'].values())[-1]['bullet_id']
            self.assertEqual(draft['bullets'][key]['position'], position)
        self.assertFalse(self.data('permission_decision') or self.data('resume_approved'))
        self.assertFalse(self.jobs['site-a']['intent'])

    def test_pause_then_replan_requires_fresh_permission(self):
        salary = call('fill', '[name=salary_expectation]', value='90000')
        self.run_case('Set salary to 90000.', [salary, salary, report()],
                      ['/pause', '/jobs', '/continue', 'yes', '/quit'])
        self.assertEqual([e['granted'] for e in self.data('permission_decision')], [False, True])
        self.assertEqual(len(self.data('application_continued')), 1)
        self.assertEqual(self.forms['site-a']['salary_expectation']['value'], '90000')

    def test_stop_discards_only_unapplied_correction(self):
        self.run_case('Set salary to 90000.', [
            call('fill','[name=salary_expectation]',value='90000'), report(),
            call('fill','[name=salary_expectation]',value='115000')],
            ['yes', 'Set salary to 115000', '/stop', '/continue', '/quit'])
        self.assertEqual(self.jobs['site-a']['intent']['salary']['requested'], '90000')
        self.assertEqual(self.forms['site-a']['salary_expectation']['value'], '90000')
        self.assertFalse(self.data('application_continued'))

    def test_stop_at_question_cancels_batch(self):
        question = call('ask_user', question='Do you require sponsorship?')
        question['message']['tool_calls'] += call('click', 'button')['message']['tool_calls']
        self.run_case('Set sponsorship.', [question, report()], ['stop', '/continue', 'Show status', '/quit'])
        self.assertEqual(self.data('actions_cancelled'), [['click']])
        self.assertFalse(self.data('application_continued'))
        self.assertFalse(self.data('permission_decision'))
        self.assertFalse(self.forms['site-a']['sponsorship']['value'])

    def test_permission_redirect_discards_old_actions(self):
        salary = call('fill', '[name=salary_expectation]', value='90000')
        salary['message']['tool_calls'] += call('click', 'button')['message']['tool_calls']
        self.run_case('Set salary to 90000.', [
            salary, call('fill','[name=salary_expectation]',value='90000'), report()],
            ['Change salary to 105k', 'yes', '/quit'])
        self.assertEqual(self.data('actions_cancelled'), [['click']])
        self.assertEqual(self.forms['site-a']['salary_expectation']['value'], '105000')
        self.assertFalse(self.jobs['site-a']['reference'])

    def test_pause_after_action_preserves_completed_work(self):
        salary = call('fill', '[name=salary_expectation]', value='90000')
        salary['message']['tool_calls'] += call('select', 'select', value='yes')['message']['tool_calls']
        self.run_case('Set salary to 90000 and sponsorship to yes.', [
            salary, call('select', 'select', value='yes'), report()],
            ['yes', '/pause', 'Change sponsorship to no', 'yes', '', '/quit'], pause=True)
        self.assertEqual(self.data('actions_cancelled'), [['select']])
        self.assertEqual(self.forms['site-a']['salary_expectation']['value'], '90000')
        self.assertEqual(self.forms['site-a']['sponsorship']['value'], 'no')

    def test_redirect_to_another_job_preserves_pending_review(self):
        self.run_case('Tailor and preview my resume for', [
            call('tailor_resume', path=str(ROOT / 'profiles/sample_resume.pdf')),
            call('add_achievement', destination='B7', achievement='Presented weekly.'),
            call('switch_site', site_id='site-b'), call('fill', '[name=desired_salary]', value='95000'),
            report(), call('switch_site', site_id='site-a'), report()],
            ['Add that I presented weekly to the first bullet.', '/stop', 'Set salary to 95000 at URL_B',
             'yes', 'Return to Example Labs', '/reject', '/quit'])
        self.assertEqual(self.forms['site-b']['desired_salary']['value'], '95000')
        self.assertFalse(self.forms['site-a']['salary_expectation']['value'])
        self.assertEqual([r['approved'] for r in self.data('resume_review')], [False])
        self.assertFalse(self.data('resume_approved'))

    def test_pause_at_review_cannot_submit(self):
        self.run_case('Apply. Set sponsorship to no.', [
            call('select','select',value='no'), call('check','[name=consent]',checked=True),
            call('click','button')],
            ['fill','yes','consent','','attach','/pause','/continue','','/quit'])
        self.assertEqual(len(self.data('final_review')), 2)
        self.assertFalse(self.jobs['site-a']['reference'])
        self.assertTrue(self.jobs['site-a']['consent'])

    def test_model_connection_failure_recoverable(self):
        self.run_case('Set salary to 90000.', [TimeoutError('unavailable'),
                      call('fill','[name=salary_expectation]',value='90000'), report()],
                      ['/continue','yes','/quit'])
        self.assertEqual(len(self.data('model_unavailable')), 1)
        self.assertEqual(self.forms['site-a']['salary_expectation']['value'], '90000')

    def test_cross_site_file_and_generic_approval_rejected(self):
        self.run_case('Tailor my resume for', [
            call('tailor_resume', path=str(ROOT / 'profiles/sample_resume.pdf')),
            call('switch_site',site_id='site-b'),
            call('upload','input[type=file]',path='@tailored/site-a'),
            call('ask_user',question='May I submit?'),
            call('check','[name=processing_agreement]',checked=True)],
            ['Attach a resume to URL_B','Fill the application for Site B','fill','yes','Check consent','submit','/quit'])
        self.assertTrue(self.jobs['site-a']['version'])
        self.assertFalse(self.jobs['site-b']['version'])
        self.assertFalse(self.jobs['site-b']['consent'])
        self.assertEqual(self.forms['site-b']['resume_file']['value'], [])
        self.assertEqual([e['action'] for e in self.data('action_not_executed')], ['upload','ask_user','check'])

    def test_unseen_draft_cannot_be_approved(self):
        with patch.object(agent, 'show_resume', side_effect=RuntimeError('preview failed')):
            self.run_case('Tailor my resume for', [
                call('tailor_resume', path=str(ROOT / 'profiles/sample_resume.pdf')),
                call('upload', 'input[type=file]', path='@tailored/site-a')],
                ['/approve', 'Attach the approved resume', '/quit'])
        self.assertFalse(self.data('resume_approved'))
        self.assertFalse(self.data('permission_decision'))
        self.assertFalse(self.forms['site-a']['resume']['value'])

    def test_new_employer_gets_automatic_preview_without_attachment(self):
        generate = call('tailor_resume_with_preferences', path=str(ROOT / 'profiles/sample_resume.pdf'),
                        education_first=True, preserve_wording=True)
        generate['message']['tool_calls'] += call('upload', 'input[type=file]', path='@tailored/site-b')['message']['tool_calls']
        self.run_case('Tailor my resume for', [
            call('tailor_resume', path=str(ROOT / 'profiles/sample_resume.pdf')),
            call('switch_site', site_id='site-b'), generate],
            ['/approve', 'Tailor my resume for URL_B with education first', '/quit'])
        self.assertEqual(len(self.data('resume_approved')), 1)
        previews = [c['site_id'] for c in self.data('tool_call') if c.get('source') == 'automatic_preview']
        self.assertEqual(previews, ['site-a', 'site-b'])
        self.assertEqual(self.data('actions_cancelled'), [['upload']])
        self.assertFalse(self.data('permission_decision'))
        self.assertFalse(self.forms['site-b']['resume_file']['value'])
        self.assertFalse(self.jobs['site-b']['consent'])

    def test_resume_update_requires_clear_job_instruction(self):
        from application_control import direct_resume_update
        self.assertTrue(direct_resume_update('Update my résumé for this job'))
        for text in ['Should I update my resume for this job?', 'Update my resume',
                     "Don't update my resume for this job", 'Update my third bullet']:
            self.assertFalse(direct_resume_update(text))

    def test_resume_approval_and_attachment_are_separate(self):
        upload = call('upload', 'input[type=file]', path='@tailored/site-a')
        self.run_case('Tailor and preview my resume for', [
            call('tailor_resume', path=str(ROOT / 'profiles/sample_resume.pdf')),
            upload, upload],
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
            ['Fill the application', 'fill', 'Fill the application for URL_B', 'fill', '/quit'])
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
        self.run_case('Fill the application at', [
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
            ['yes','Fill the application','fill','/quit'])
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
            call('check','[name=consent]',checked=True), call('click','button')],
            ['fill','yes','yes','consent','attach','Change salary to 110k','yes','submit','/quit'])
        reviews = self.data('final_review')
        self.assertEqual([r['fields']['salary_expectation'] for r in reviews], ['90000', '110000'])
        self.assertEqual(len(self.data('submission_verified')), 1)
        self.assertEqual(self.data('submission_verified')[0]['reference'], self.jobs['site-a']['reference'])

    def test_consent_not_submission_and_approved_submission(self):
        actions = [call('select','select',value='no'),call('check','[name=consent]',checked=True),
                   call('click','button'),call('click','button')]
        self.run_case('Apply. Set sponsorship to no.',actions,
                      ['fill','yes','consent','','attach','','Submit Example Labs','submit','/quit'])
        self.assertEqual([d['granted'] for d in self.data('permission_decision')],[True,True,True,True,False,True])
        self.assertEqual(len(self.data('action_not_executed')),1)
        self.assertTrue(self.forms['site-a']['consent']['checked'])
        self.assertTrue(self.jobs['site-a']['reference'])
        self.assertEqual(self.jobs['site-a']['status'],'submitted')
