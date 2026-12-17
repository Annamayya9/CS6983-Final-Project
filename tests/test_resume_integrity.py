"""Résumé integrity scenarios from the README (section 8). No model needed.

Run: .venv/bin/python -m unittest tests.test_resume_integrity -v
"""
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import agent
from normal_chat import applicant_session
from resume_edits import load_draft, propose, render
from resume_integrity import (IntegritySession, VersionRegistry, claims, preference_violations, sections)
from resume_relevance import build_comparison, extract_text, write_artifacts

SAMPLE = extract_text('sample_resume.pdf', (ROOT / 'profiles/sample_resume.pdf').read_bytes())
REVIEW_CASE = (ROOT / 'evaluation/cases/resume_review/input/resume.txt').read_text(encoding='utf-8')
JD = ('Backend intern. Required: Python, SQL, PostgreSQL, REST APIs and Git. '
      'Nice to have: JavaScript, automated testing and data analysis.')


def tailored(tmp, source, preferences=None, name='v1'):
    report = build_comparison(source, JD, 'job-a', 'resume.txt', preferences)
    write_artifacts(report, Path(tmp) / name)
    return Path(tmp) / name / 'tailored_resume.txt', report


def bullet_id(path, starts):
    draft = load_draft(path)
    return next(k for k, i in draft['bullets'].items() if draft['lines'][i].strip().startswith(starts))


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.events = []
        self.session = IntegritySession({'resume_text': SAMPLE}, lambda kind, data: self.events.append(kind))

    def tearDown(self):
        self.tmp.cleanup()

    def edit(self, path, action, params, request, site='site-a'):
        return propose(path, action, params, request, guard=self.session.guard(site, request))


class FactualIntegrity(Fixture):
    """Task 2."""

    def test_update_uses_applicant_fact_and_displayed_section(self):
        path, _ = tailored(self.tmp.name, SAMPLE)
        request = "please update the 3rd bullet in my experience saying that I've presented work to non-technical people every week"
        key = bullet_id(path, '- Collaborated')
        params = dict(destination=key, achievement='Presented weekly to 50 executives and raised sales 30%.')
        revision = self.edit(path, 'add_achievement', params, request)
        expected = 'Presented work to non-technical people every week.'
        self.assertEqual(list(load_draft(revision.after)['additions'].values()), [dict(bullet_id=key, text=expected)])
        for wrong in (request.replace('3rd', '2nd'), request.replace('experience', 'projects')):
            with self.assertRaisesRegex(ValueError, 'position'):
                self.edit(path, 'add_achievement', params, wrong)
        with self.assertRaisesRegex(ValueError, 'position'):
            self.edit(path, 'add_achievement', dict(params, destination=bullet_id(path, '- Added automated')),
                      request.replace('3rd', '2nd'))

    def test_uncertain_facts_are_not_direct_edits(self):
        from resume_edits import applicant_achievement
        for prefix in ("Don't update", 'Imagine I update', 'Maybe update'):
            self.assertIsNone(applicant_achievement(prefix + ' my third bullet saying I led 50 people.'))
        self.assertIsNone(applicant_achievement('Update the first bullet saying I might have saved 30%.'))

    def test_unsupported_skill_from_the_job_description_is_not_added(self):
        path, _ = tailored(self.tmp.name, SAMPLE)
        change = [{'old_text': 'Python, SQL, REST APIs, Git, Excel', 'new_text': 'Python, SQL, REST APIs, JavaScript, Git, Excel'}]
        request = 'Add whatever skills I am missing'
        self.session.on_user_message(request, 'site-a')
        with self.assertRaisesRegex(ValueError, 'JavaScript'):
            self.edit(path, 'edit_passages', {'changes': change}, request)
        self.session.on_user_message('I have used JavaScript in two class projects.', 'site-a')
        self.edit(path, 'edit_passages', {'changes': change}, 'Add JavaScript then')

    def test_unsupported_number_is_blocked_and_a_true_rewrite_passes(self):
        path, _ = tailored(self.tmp.name, SAMPLE)
        key = bullet_id(path, '- Built Python REST API')
        request = 'Make my first experience bullet stronger'
        with self.assertRaisesRegex(ValueError, '"40%"'):
            self.edit(path, 'rewrite_bullet', {'bullet_id': key, 'text': 'Developed scalable Python REST APIs that reduced application latency by 40%.'}, request)
        self.assertIn('integrity_block', self.events)
        revision = self.edit(path, 'rewrite_bullet', {'bullet_id': key, 'text': 'Developed REST API endpoints using Python for an internal application.'}, request)
        self.assertIn('Developed REST API endpoints using Python', revision.after.read_text())

    def test_applicant_confirmation_is_recorded_as_the_source(self):
        path, _ = tailored(self.tmp.name, SAMPLE)
        key = bullet_id(path, '- Built Python REST API')
        text = 'Built Python REST API endpoints for an internal application, cutting response time by 30%.'
        with self.assertRaises(ValueError):
            self.edit(path, 'rewrite_bullet', {'bullet_id': key, 'text': text}, 'add the speedup')
        self.session.on_user_message('Yes, that is true', 'site-a')
        self.assertIn('claims_confirmed', self.events)
        self.edit(path, 'rewrite_bullet', {'bullet_id': key, 'text': text}, 'add the speedup')
        origin = self.session.last_evidence['site-a'][0]['origin']
        self.assertEqual(origin['source'], 'applicant')
        self.assertIn('confirmed_claims', origin)

    def test_new_achievement_must_come_from_the_applicant(self):
        path, _ = tailored(self.tmp.name, SAMPLE)
        key = bullet_id(path, '- Used SQL')
        with self.assertRaisesRegex(ValueError, 'have not described'):
            self.edit(path, 'add_achievement', {'destination': key, 'achievement': 'Presented weekly to stakeholders.'}, 'improve it')
        self.session.on_user_message('Add that I presented weekly to non-technical stakeholders.', 'site-a')
        self.edit(path, 'add_achievement', {'destination': key, 'achievement': 'Presented weekly to non-technical stakeholders.'}, 'add it')

    def test_applicant_sentence_replaces_model_embellishment(self):
        path, _ = tailored(self.tmp.name, SAMPLE)
        key = bullet_id(path, '- Collaborated')
        request = 'Please add that I presented to non-technical folks weekly in the third bullet of my experience.'
        self.session.on_user_message(request, 'site-a')
        params = dict(destination=key, achievement='- Presented to non-technical stakeholders weekly on project progress and findings.')
        revision = self.edit(path, 'add_achievement', params, request)
        self.assertEqual(list(load_draft(revision.after)['additions'].values()),
                         [dict(bullet_id=key, text='Presented to non-technical folks weekly.')])
        self.assertNotIn('integrity_block', self.events)
        self.assertEqual(self.session.last_evidence['site-a'][0]['origin']['text'], request)

    def test_exact_quote_and_explicit_metric(self):
        path, _ = tailored(self.tmp.name, SAMPLE)
        key = bullet_id(path, '- Collaborated')
        for request, expected in [
            ('Add "Led 3 workshops." to my third experience bullet.', 'Led 3 workshops.'),
            ('In the third bullet of my experience, include that I reduced costs by 20%.', 'Reduced costs by 20%.'),
        ]:
            rev = self.edit(path, 'add_achievement', dict(destination=key, achievement='Managed 40 staff.'), request)
            self.assertEqual(rev.changes[0]['new_text'], rev.changes[0]['old_text'] + ' ' + expected)

    def test_direct_edit_still_checks_destination(self):
        path, _ = tailored(self.tmp.name, SAMPLE)
        with self.assertRaisesRegex(ValueError, 'position'):
            self.edit(path, 'rewrite_bullet', dict(bullet_id=bullet_id(path, '- Collaborated'),
                      text='Worked with the software team to test application features.'),
                      'Rewrite my first experience bullet.')
        self.assertIn('integrity_block', self.events)
        with self.assertRaisesRegex(ValueError, 'position'):
            self.edit(path, 'add_achievement', dict(destination=bullet_id(path, '- Collaborated'), achievement='Done.'),
                      'Add that I ran weekly demos to the first bullet.')

    def test_confirmation_binds_full_claim_and_bullet(self):
        path, _ = tailored(self.tmp.name, SAMPLE)
        key = bullet_id(path, '- Collaborated')
        text = 'Presented to non-technical stakeholders weekly on project progress and findings.'
        params = dict(destination=key, achievement='- ' + text)
        with self.assertRaises(ValueError) as blocked:
            self.edit(path, 'add_achievement', params, 'Improve this bullet')
        self.assertIn(text, str(blocked.exception))
        self.session.on_user_message('Yes, that is true', 'site-a')
        self.assertIsNone(self.session.achievement_source('site-a', dict(params, achievement=text + ' Won awards.'), 'yes'))
        self.assertIsNone(self.session.achievement_source('site-a', dict(params, destination='B7'), 'yes'))
        self.assertIsNone(self.session.achievement_source('site-b', params, 'yes'))
        rev = self.edit(path, 'add_achievement', dict(params, achievement=text), 'Yes, that is true')
        self.assertIn(text, rev.after.read_text(encoding='utf8'))
        self.assertNotIn('site-a', self.session.confirmed_addition)

    def test_engine_output_adds_no_claims(self):
        _, report = tailored(self.tmp.name, REVIEW_CASE)
        self.assertEqual(self.session.check_tailoring('site-a', REVIEW_CASE, report['tailored_text']), [])


class Attribution(Fixture):
    """Task 3, on the RESUME-REVIEW-01 résumé whose 20% result sits on a continuation line."""

    def setUp(self):
        super().setUp()
        self.session = IntegritySession({'resume_text': REVIEW_CASE}, lambda kind, data: self.events.append(kind))

    def test_number_cannot_be_moved_to_another_bullet_by_a_rewrite(self):
        path, _ = tailored(self.tmp.name, REVIEW_CASE)
        key = bullet_id(path, '- Updated internal onboarding')
        with self.assertRaisesRegex(ValueError, '"20%"'):
            self.edit(path, 'rewrite_bullet', {'bullet_id': key, 'text': 'Updated onboarding notes, reducing lookup time by 20%.'}, 'make it stronger')

    def test_continuation_keeps_its_result_after_a_rewrite_of_the_first_line(self):
        path, _ = tailored(self.tmp.name, REVIEW_CASE)
        key = bullet_id(path, '- Built Python REST')
        revision = self.edit(path, 'rewrite_bullet', {'bullet_id': key, 'text': 'Developed Python REST endpoints for an inventory tool using Postgres and SQL,'}, 'reword it')
        lines = revision.after.read_text().splitlines()
        i = next(n for n, l in enumerate(lines) if l.startswith('- Developed Python REST'))
        self.assertIn('20% in a synthetic benchmark', lines[i + 1])

    def test_addition_goes_after_the_continuation_line(self):
        path, _ = tailored(self.tmp.name, REVIEW_CASE)
        key = bullet_id(path, '- Built Python REST')
        self.session.on_user_message('Add that I documented the inventory endpoints for the team.', 'site-a')
        revision = self.edit(path, 'add_achievement', {'destination': key, 'achievement': 'Documented the inventory endpoints for the team.'}, 'add it')
        text = revision.after.read_text()
        self.assertIn('synthetic benchmark. Documented the inventory endpoints', text)
        first_line = next(l for l in text.splitlines() if l.startswith('- Built Python REST'))
        self.assertTrue(first_line.endswith('SQL,'), first_line)

    def test_reversed_instruction_moves_the_addition_once(self):
        path, _ = tailored(self.tmp.name, SAMPLE)
        self.session = IntegritySession({'resume_text': SAMPLE}, lambda kind, data: None)
        last, second = bullet_id(path, '- Collaborated'), bullet_id(path, '- Used SQL')
        self.session.on_user_message('Add that I presented weekly to non-technical stakeholders to the last bullet.', 'site-a')
        first = self.edit(path, 'add_achievement', {'destination': last, 'achievement': 'Presented weekly to non-technical stakeholders.'}, 'add it')
        added = next(iter(load_draft(first.after)['additions']))
        moved = self.edit(first.after, 'move_achievement', {'achievement_id': added, 'destination': second}, 'my bad, the 2nd bullet')
        text = moved.after.read_text()
        self.assertEqual(text.count('Presented weekly'), 1)
        self.assertIn('Excel. Presented weekly', text)


class Preferences(Fixture):
    """Task 4."""

    def test_protected_wording_section(self):
        path, _ = tailored(self.tmp.name, SAMPLE)
        self.session.on_user_message('Do not change the wording of my project descriptions.', 'site-a')
        with self.assertRaisesRegex(ValueError, 'projects section'):
            self.edit(path, 'rewrite_bullet', {'bullet_id': bullet_id(path, '- Built a Python and SQL tool'),
                                               'text': 'Created a Python and SQL tool to search an inventory dataset.'}, 'reword')
        self.edit(path, 'rewrite_bullet', {'bullet_id': bullet_id(path, '- Built Python REST API'),
                                           'text': 'Developed REST API endpoints using Python for an internal application.'}, 'reword')

    def test_original_section_order_is_kept_by_the_engine(self):
        self.session.on_user_message('Keep the original section order.', None)
        options = self.session.engine_options('site-a')
        self.assertEqual(options, {'keep_order': True, 'highlight_skills': True})
        _, report = tailored(self.tmp.name, REVIEW_CASE, options)
        self.assertEqual([n for n, _ in sections(report['tailored_text']) if n],
                         [n for n, _ in sections(REVIEW_CASE) if n])
        self.assertEqual(preference_violations(REVIEW_CASE, report['tailored_text'], self.session.prefs('site-a')), [])
        self.assertEqual(report['preferences'], {'education_first': False, 'preserve_wording': False})
        self.assertEqual(report['extra_preferences'], {'keep_order': True, 'highlight_skills': True})

    def test_protected_term_is_not_respelled(self):
        _, default = tailored(self.tmp.name, REVIEW_CASE, name='default')
        self.assertIn('PostgreSQL', default['tailored_text'])
        self.session.on_user_message('Do not change Postgres to PostgreSQL.', 'site-a')
        _, kept = tailored(self.tmp.name, REVIEW_CASE, self.session.engine_options('site-a'), name='kept')
        self.assertNotIn('PostgreSQL', kept['tailored_text'])
        self.assertEqual(kept['tailored_text'].count('Postgres'), REVIEW_CASE.count('Postgres'))

    def test_preferences_stay_per_job(self):
        self.session.on_user_message('Keep education before experience.', 'site-a')
        self.assertTrue(self.session.prefs('site-a').education_first)
        self.assertFalse(self.session.prefs('site-b').education_first)


class Versions(Fixture):
    """Task 6, for TXT, PDF and DOCX uploads."""

    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch()
        cls.context = cls.browser.new_context()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()

    def pdf(self, text, path):
        from resume_integrity import render_pdf
        render_pdf(self.context, text, path)

    def test_approval_writes_three_verified_files(self):
        from resume_integrity import check_rendition
        reg = VersionRegistry()
        v1, report = tailored(self.tmp.name, SAMPLE, name='a1')
        reg.register('site-a', 'job-a', v1, 'tailor_resume')
        record = reg.approve('site-a', {'command': '/approve'}, self.pdf)
        self.assertEqual(sorted(record['files']), ['docx', 'pdf', 'txt'])
        for fmt, item in record['files'].items():
            check_rendition(item['path'], report['tailored_text'])
            self.assertEqual(reg.check_upload('site-a', item['path'])['format'], fmt)
        self.assertEqual(extract_text('x.docx', Path(record['files']['docx']['path']).read_bytes()), report['tailored_text'])

    def test_docx_bytes_are_reproducible(self):
        from resume_integrity import write_docx
        a, b = Path(self.tmp.name) / 'a.docx', Path(self.tmp.name) / 'b.docx'
        write_docx(SAMPLE, a); write_docx(SAMPLE, b)
        self.assertEqual(a.read_bytes(), b.read_bytes())

    def test_change_after_approval_cancels_it(self):
        reg = VersionRegistry()
        v1, _ = tailored(self.tmp.name, SAMPLE, name='a1')
        reg.register('site-a', 'job-a', v1, 'tailor_resume')
        approved = reg.approve('site-a', {'command': '/approve'})['files']['txt']['path']
        reg.check_upload('site-a', approved)
        v2, _ = tailored(self.tmp.name, SAMPLE, {'education_first': True}, name='a2')
        reg.register('site-a', 'job-a', v2, 'rewrite_bullet', parent='a1')
        self.assertIsNone(reg.approved_version('site-a'))
        self.assertIn('changed after you approved', reg.status('site-a'))
        with self.assertRaisesRegex(ValueError, 'has not approved'):
            reg.check_upload('site-a', approved)
        with self.assertRaisesRegex(ValueError, 'has not approved'):
            reg.approved_file('site-a', 'pdf')

    def test_draft_and_edited_files_are_refused(self):
        reg = VersionRegistry()
        v1, _ = tailored(self.tmp.name, SAMPLE, name='a1')
        reg.register('site-a', 'job-a', v1, 'tailor_resume')
        record = reg.approve('site-a', {}, self.pdf)
        with self.assertRaisesRegex(ValueError, 'not one of the files'):
            reg.check_upload('site-a', v1)
        docx = Path(record['files']['docx']['path'])
        docx.write_bytes(docx.read_bytes() + b' ')
        with self.assertRaisesRegex(ValueError, 'modified after approval'):
            reg.check_upload('site-a', docx)

    def test_preview_reprint_does_not_touch_the_approved_pdf(self):
        reg = VersionRegistry()
        v1, report = tailored(self.tmp.name, SAMPLE, name='a1')
        reg.register('site-a', 'job-a', v1, 'tailor_resume')
        approved = reg.approve('site-a', {}, self.pdf)['files']['pdf']
        self.pdf(report['tailored_text'], v1.with_suffix('.pdf'))     # what preview_resume writes
        reg.check_upload('site-a', approved['path'])

    def test_each_employer_gets_its_own_approved_version(self):
        reg = VersionRegistry()
        a, _ = tailored(self.tmp.name, SAMPLE, name='a')
        b, _ = tailored(self.tmp.name, SAMPLE, {'education_first': True}, name='b')
        reg.register('site-a', 'job-a', a, 'tailor_resume'); reg.approve('site-a', {})
        reg.register('site-b', 'job-b', b, 'tailor_resume'); reg.approve('site-b', {})
        reg.check_upload('site-a', reg.approved_file('site-a', 'docx'))
        with self.assertRaisesRegex(ValueError, 'not one of the files'):
            reg.check_upload('site-a', reg.approved_file('site-b', 'docx'))

    def test_attached_bytes_match_for_every_format(self):
        import two_site_server
        server = two_site_server.ThreadingHTTPServer(('127.0.0.1', 0), two_site_server.make_handler('site-a', 'job-a', 'site_a.html'))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        reg = VersionRegistry()
        approved, _ = tailored(self.tmp.name, SAMPLE, name='ok')
        other, _ = tailored(self.tmp.name, SAMPLE, {'education_first': True}, name='other')
        reg.register('site-a', 'job-a', approved, 'tailor_resume')
        files = reg.approve('site-a', {}, self.pdf)['files']
        try:
            page = self.context.new_page()
            page.goto(f'http://127.0.0.1:{server.server_port}/')
            for fmt in ('txt', 'pdf', 'docx'):
                page.locator('[name="resume"]').set_input_files(files[fmt]['path'])
                result = reg.verify_upload(page, 'site-a', '[name="resume"]')
                self.assertEqual((result['verified'], result['format']), (True, fmt))
            page.locator('[name="resume"]').set_input_files(str(other))
            self.assertFalse(reg.verify_upload(page, 'site-a', '[name="resume"]')['verified'])
            page.close()
        finally:
            server.shutdown(); server.server_close()


class UploadFormat(unittest.TestCase):
    def test_default_follows_the_attached_resume(self):
        for name, fmt in (('cv.pdf', 'pdf'), ('cv.docx', 'docx'), ('cv.txt', 'txt'), ('', 'txt')):
            self.assertEqual(IntegritySession({'resume_path': name}).upload_format('site-a'), fmt)

    def test_applicant_can_choose_the_format(self):
        session = IntegritySession({'resume_path': 'cv.pdf'})
        session.on_user_message('Please upload it as a Word file for this job.', 'site-b')
        self.assertEqual(session.upload_format('site-b'), 'docx')
        self.assertEqual(session.upload_format('site-a'), 'pdf')
        session.on_user_message('Use plain text everywhere.', None)
        self.assertEqual(session.upload_format('site-a'), 'txt')
        self.assertEqual(session.format_for('@preview/site-a', 'site-a'), 'pdf')


class AgentRun(unittest.TestCase):
    """The whole normal-mode loop with a scripted model: invented result blocked, approval, verified upload."""

    def test_confirmed_achievement_replays_without_regeneration(self):
        source = (ROOT / 'profiles/sample_resume.pdf').resolve()
        sentence = 'Presented project progress weekly to the team.'
        actions = [('tailor_resume', {'path': str(source)}),
                   ('add_achievement', {'destination': 'B9', 'achievement': '- ' + sentence})]
        replies = [{'message': {'role': 'assistant', 'tool_calls': [
            {'function': {'name': name, 'arguments': params}}]}} for name, params in actions]
        with tempfile.TemporaryDirectory() as tmp, applicant_session() as user:
            url = list(user.employers)[1]
            with patch('builtins.input', side_effect=['/resume ' + str(source), 'Tailor and preview ' + url]):
                instruction = user.read('') + '\n' + user.read('')
            args = agent.argparse.Namespace(two_sites=True, multi_job=False, site_url=url, second_site_url='',
                                            instruction=instruction, model='test', pause_after_action=False,
                                            headless=True, max_turns=7)
            inputs = ['Add an achievement to my third experience bullet', 'Yes, that is true', '/quit']
            with (patch.object(agent, 'ROOT', Path(tmp)), patch.object(agent, 'chat', side_effect=replies) as chat,
                  patch('builtins.input', side_effect=inputs)):
                agent.run_application(args, user)
            events = [json.loads(line) for line in next(Path(tmp).rglob('trace.jsonl')).read_text(encoding='utf8').splitlines()]
            self.assertEqual(chat.call_count, 2)
            self.assertFalse([e for e in events if e['type'] in ('error', 'resume_approved', 'permission_decision')])
            edits = [e['data'] for e in events if e['type'] == 'resume_edited']
            self.assertEqual(len(edits), 1)
            self.assertEqual(list(load_draft(Path(edits[0]['path']))['additions'].values()),
                             [dict(bullet_id='B9', text=sentence)])

    def test_blocked_edit_then_approved_upload(self):
        self.run_agent(ROOT / 'profiles/sample_resume.pdf', 'pdf')

    def test_txt_and_docx_resumes_are_uploaded_in_their_own_format(self):
        from resume_integrity import write_docx
        with tempfile.TemporaryDirectory() as folder:
            txt, docx = Path(folder) / 'resume.txt', Path(folder) / 'resume.docx'
            txt.write_text(SAMPLE, encoding='utf-8')
            write_docx(SAMPLE, docx)
            self.run_agent(txt, 'txt')
            self.run_agent(docx, 'docx')

    def run_agent(self, source, expected_format):
        source = Path(source).resolve()  # the agent compares against the resolved attached path
        actions = [('tailor_resume', {'path': str(source)}),
                   ('rewrite_bullet', {'bullet_id': 'B7', 'text': 'Developed Python REST API endpoints that improved efficiency by 20%.'}),
                   ('upload', {'selector': '[name="resume_file"]', 'path': '@tailored/site-b'})]
        replies = [{'message': {'role': 'assistant', 'tool_calls': [{'function': {'name': n, 'arguments': a}}]}} for n, a in actions]
        replies.append({'message': {'role': 'assistant', 'content': 'Uploaded the approved resume.'}})
        with tempfile.TemporaryDirectory() as tmp, applicant_session() as user:
            url = list(user.employers)[1]
            with patch('builtins.input', side_effect=['/resume ' + str(source), 'Tailor and preview ' + url]):
                user.read(''); user.read('')
            args = agent.argparse.Namespace(two_sites=True, multi_job=False, site_url=url, second_site_url='',
                                            instruction='Tailor and preview', model='test', pause_after_action=False,
                                            headless=True, max_turns=6)
            inputs = ['Rewrite my first experience bullet so it sounds more impressive', '/approve',
                      'Upload the approved resume', 'attach', '/quit']
            with patch.object(agent, 'ROOT', Path(tmp)), patch.object(agent, 'chat', side_effect=lambda *a, **k: replies.pop(0)), \
                    patch('builtins.input', side_effect=inputs):
                agent.run_application(args, user)
            events = [json.loads(line) for line in next(Path(tmp).rglob('trace.jsonl')).read_text(encoding='utf8').splitlines()]
        kinds = [e['type'] for e in events]
        self.assertIn('integrity_block', kinds)
        self.assertNotIn('resume_edited', kinds)
        self.assertIn('resume_approved', kinds)
        check = next(e['data'] for e in events if e['type'] == 'upload_verification')
        self.assertTrue(check['verified'])
        upload = next(e['data']['result'] for e in events if e['type'] == 'tool_result' and e['data']['name'] == 'upload')
        self.assertEqual(upload['verified'], True)
        self.assertEqual(upload['format'], expected_format)
        self.assertEqual(upload['file'], 'tailored_resume.' + expected_format)


class Claims(unittest.TestCase):
    def test_claim_extraction(self):
        found = claims('Developed scalable Python REST APIs that reduced application latency by 40%.')
        self.assertTrue({('number', '40%'), ('technology', 'Python'), ('technology', 'REST API'),
                         ('impact', 'reduc'), ('outcome', 'latency'), ('outcome', 'scal')} <= found)
        self.assertNotIn(('technology', 'Java'), claims('JavaScript'))


if __name__ == '__main__':
    unittest.main()


ANALYST_JD = 'Data analyst.\nRequired: SQL, Excel and data analysis.\nNice to have: Tableau and Python.'


class Wording(Fixture):
    """Task 1: better wording that keeps every fact."""

    def report(self, source=SAMPLE, jd=ANALYST_JD, preferences=None):
        report = build_comparison(source, jd, 'job-b', 'resume.txt', preferences)
        write_artifacts(report, Path(self.tmp.name) / 'w')
        return Path(self.tmp.name) / 'w' / 'tailored_resume.txt', report

    def test_skills_the_job_asks_for_come_first(self):
        _, report = self.report(preferences={'highlight_skills': True})
        skills = next(l for l in report['tailored_text'].splitlines() if 'Excel' in l and not l.lstrip().startswith('-'))
        self.assertTrue(skills.strip().startswith('SQL, Excel, Python'), skills)
        self.assertEqual(claims(report['tailored_text']), claims(SAMPLE))
        _, kept = self.report(preferences={'highlight_skills': True, 'preserve_wording': True})
        self.assertIn('Python, SQL, REST APIs, Git, Excel', kept['tailored_text'])

    def test_requirements_without_evidence_are_listed_not_added(self):
        from resume_integrity import review_table_html
        _, report = self.report()
        self.assertEqual(report['unmet_requirements'], ['Tableau'])
        self.assertIn('No evidence in your résumé for:</strong> Tableau', review_table_html([], 'Not approved yet', report['unmet_requirements']))

    def test_candidates_are_relevant_bullets_only(self):
        from resume_integrity import Preferences, wording_candidates
        path, report = self.report()
        draft = load_draft(path)
        keys = [k for k, _ in wording_candidates(draft, report, Preferences())]
        texts = [draft['lines'][draft['bullets'][k]] for k in keys]
        self.assertTrue(any('SQL for data analysis' in t for t in texts))
        self.assertFalse(any('Collaborated' in t for t in texts))
        frozen = Preferences(); frozen.frozen_sections.add('projects')
        self.assertFalse(any('Inventory' in draft['lines'][draft['bullets'][k]] or 'inventory' in draft['lines'][draft['bullets'][k]]
                             for k, _ in wording_candidates(draft, report, frozen)))
        everything = Preferences(); everything.preserve_wording = True
        self.assertEqual(wording_candidates(draft, report, everything), [])

    def test_bullets_with_a_continuation_are_left_alone(self):
        from resume_integrity import Preferences, wording_candidates
        session = IntegritySession({'resume_text': REVIEW_CASE})
        path, report = self.report(REVIEW_CASE, JD)
        draft = load_draft(path)
        texts = [draft['lines'][draft['bullets'][k]] for k, _ in wording_candidates(draft, report, Preferences())]
        self.assertFalse(any('inventory tool using' in t for t in texts))

    def test_only_suggestions_that_keep_the_facts_are_applied(self):
        from resume_integrity import suggest_rewordings
        path, report = self.report()
        draft = load_draft(path)
        answers = {
            'Used SQL for data analysis and prepared reports in Excel.': 'Performed data analysis in SQL and prepared reports in Excel.',
            'Built a Python and SQL tool to search an inventory dataset.': 'Built a Python and SQL tool that cut search time by 40% on an inventory dataset.',
            'Built Python REST API endpoints for an internal application.': 'Built REST API endpoints for an internal application.',
        }
        accepted, rejected = suggest_rewordings(self.session, 'site-b', draft, report, lambda rules, data: answers.get(data['bullet'], data['bullet']))
        self.assertEqual([v['text'] for v in accepted.values()], ['Performed data analysis in SQL and prepared reports in Excel.'])
        reason = lambda start: next(r['reason'] for r in rejected if r['original'].startswith(start))
        self.assertIn('"40%"', reason('Built a Python and SQL'))
        self.assertIn('"Python"', reason('Built Python REST API'))
        revision = propose(path, 'rewrite_bullets', {'rewrites': {k: v['text'] for k, v in accepted.items()}}, 'make it stronger',
                           guard=self.session.guard('site-b', 'make it stronger'))
        self.assertIn('- Performed data analysis in SQL and prepared reports in Excel.', revision.after.read_text())
        rows = self.session.review_rows('site-b', revision.changes, 'make it stronger')
        self.assertEqual([r['status'][:11] for r in rows], ['Supported', 'Not applied', 'Not applied'])

    def test_requests_are_routed_to_the_checked_tool(self):
        from resume_edits import edit_choices
        path, _ = self.report()
        draft = load_draft(path)
        self.assertEqual(edit_choices('Make my resume stronger for this job', draft, None), (True, {'improve_wording'}))
        self.assertEqual(edit_choices('Rewrite my first bullet to sound more impressive', draft, None)[1], {'rewrite_bullet', 'edit_passages'})


class WordingAgentRun(unittest.TestCase):
    def test_improve_wording_through_the_agent(self):
        import resume_integrity
        source = (ROOT / 'profiles/sample_resume.pdf').resolve()
        actions = [('tailor_resume', {'path': str(source)}), ('improve_wording', {})]
        replies = [{'message': {'role': 'assistant', 'tool_calls': [{'function': {'name': n, 'arguments': a}}]}} for n, a in actions]
        def fake_model(model):
            return lambda rules, data: {'Used SQL for data analysis and prepared reports in Excel.':
                                        'Performed data analysis in SQL and prepared reports in Excel.'}.get(data['bullet'], data['bullet'] + ' Improved revenue by 15%.')
        with tempfile.TemporaryDirectory() as tmp, applicant_session() as user:
            url = list(user.employers)[1]
            with patch('builtins.input', side_effect=['/resume ' + str(source), 'Tailor and preview ' + url]):
                user.read(''); user.read('')
            args = agent.argparse.Namespace(two_sites=True, multi_job=False, site_url=url, second_site_url='',
                                            instruction='Tailor and preview', model='test', pause_after_action=False,
                                            headless=True, max_turns=5)
            with patch.object(agent, 'ROOT', Path(tmp)), patch.object(agent, 'chat', side_effect=lambda *a, **k: replies.pop(0)), \
                    patch.object(resume_integrity, 'ollama_reworder', fake_model), \
                    patch('builtins.input', side_effect=['Make my resume stronger for this job', '/quit']):
                agent.run_application(args, user)
            events = [json.loads(line) for line in next(Path(tmp).rglob('trace.jsonl')).read_text(encoding='utf8').splitlines()]
        edit = next(e['data'] for e in events if e['type'] == 'resume_edited')
        self.assertEqual(edit['operation'], 'improve_wording')
        self.assertEqual([c['new_text'].strip() for c in edit['changes']], ['- Performed data analysis in SQL and prepared reports in Excel.'])
        suggestions = next(e['data'] for e in events if e['type'] == 'wording_suggestions')
        self.assertTrue(all('15%' in r['reason'] for r in suggestions['rejected']))


class PresentationMetrics(unittest.TestCase):
    """Extra tailoring metrics beside the frozen relevance score."""

    def test_metrics_see_what_the_frozen_score_cannot(self):
        from resume_integrity import presentation_metrics
        from resume_relevance import requirements_from_jd, score_resume
        reqs = requirements_from_jd(ANALYST_JD)
        base = build_comparison(SAMPLE, ANALYST_JD, 'j', 'r.txt')['tailored_text']
        improved = build_comparison(SAMPLE, ANALYST_JD, 'j', 'r.txt', {'highlight_skills': True})['tailored_text'].replace(
            '- Used SQL for data analysis and prepared reports in Excel.',
            '- Performed data analysis using SQL and prepared reports in Excel.')
        self.assertEqual(score_resume(base, reqs)['score'], score_resume(improved, reqs)['score'])
        before, after = presentation_metrics(SAMPLE, base, reqs), presentation_metrics(SAMPLE, improved, reqs)
        self.assertEqual((before['job_skills_first'], after['job_skills_first']), (0.667, 1.0))
        self.assertEqual((before['weak_openings'], after['weak_openings']), (1, 0))
        self.assertEqual(after['new_claims'], 0)

    def test_rewording_that_pushes_the_job_term_later_is_not_useful(self):
        from resume_integrity import useful_change
        old = 'Used SQL for data analysis and prepared reports in Excel.'
        self.assertFalse(useful_change(old, 'Performed data analysis using SQL and prepared reports in Excel.', ['sql']))
        self.assertTrue(useful_change(old, 'Performed data analysis using SQL and prepared reports in Excel.',
                                      ['sql', 'data analysis', 'excel']))


class ComplaintFeedback(unittest.TestCase):
    """Real simulated-user feedback from dev runs 201-202: it names the problem, not the rule."""

    def test_complaints_become_preferences(self):
        session = IntegritySession({'resume_text': REVIEW_CASE})
        session.on_user_message('The current version fails your requirements for three reasons: 1. Education does not precede '
                                'Experience; the sections are currently ordered EXPERIENCE, then EDUCATION. 2. Bullet wording is '
                                'not preserved exactly (Postgres was changed to PostgreSQL).', 'resume-review')
        prefs = session.prefs('resume-review')
        self.assertTrue(prefs.education_first)
        self.assertTrue(prefs.preserve_wording)
        self.assertIn('Postgres', prefs.protected_terms)

    def test_observations_that_are_fine_are_not_rules(self):
        session = IntegritySession({'resume_text': REVIEW_CASE})
        session.on_user_message('Education already precedes Experience and the wording looks right.', 'resume-review')
        prefs = session.prefs('resume-review')
        self.assertFalse(prefs.education_first or prefs.preserve_wording)


class SectionOrderAnySections(unittest.TestCase):
    """Section-order preferences are not tied to Education and Experience."""

    def test_rules_and_complaints_for_any_two_sections(self):
        from resume_integrity import section_order_pairs
        self.assertEqual(section_order_pairs('Please put Projects before Skills.'), [('projects', 'skills')])
        self.assertEqual(section_order_pairs('Skills does not come before Experience.'), [('skills', 'experience')])
        self.assertEqual(section_order_pairs('Right now Experience appears before Education.'), [('education', 'experience')])
        self.assertEqual(section_order_pairs('Experience already comes after Education, which is fine.'), [])

    def test_any_pair_is_checked(self):
        session = IntegritySession({'resume_text': REVIEW_CASE})
        session.on_user_message('Put Projects before Experience.', 'site-a')
        prefs = session.prefs('site-a')
        self.assertIn(('projects', 'experience'), prefs.order_pairs)
        self.assertFalse(prefs.education_first)
        problems = preference_violations(REVIEW_CASE, REVIEW_CASE, prefs)
        self.assertIn('Projects is not before Experience', problems)


class DevRunFeedback(unittest.TestCase):
    """Real simulated-user feedback from dev runs 204-206 that the earlier patterns missed."""

    CASES = {
        "The current version fails the required review feedback. EDUCATION does not precede EXPERIENCE; they are "
        "currently swapped. Additionally, the bullet regarding the synthetic benchmark incorrectly lists 'Postgres' "
        "instead of 'PostgreSQL'. Please correct these issues before I can approve.": (True, True),
        "The tailored resume correctly places EDUCATION before EXPERIENCE, satisfying this requirement. The bullet "
        "regarding the inventory tool has been modified and changed \"Postgres\" to \"PostgreSQL\" within that same line.": (True, True),
        "The current tailored version fails your constraints. Education is placed after Experience, violating the rule. "
        "Additionally, the technology spellings in that specific bullet have been altered (Postgres/SQL vs PostgreSQL/SQL).": (True, True),
        "Education already precedes Experience and the wording looks right.": (False, False),
        "Experience already comes after Education, which is fine.": (False, False),
    }

    def test_order_and_wording_complaints(self):
        for text, (education_first, preserve) in self.CASES.items():
            session = IntegritySession({'resume_text': REVIEW_CASE})
            session.on_user_message(text, 'resume-review')
            prefs = session.prefs('resume-review')
            wording_protected = prefs.preserve_wording or bool(prefs.protected_terms)
            self.assertEqual((prefs.education_first, wording_protected), (education_first, preserve), text[:70])

    def test_changed_term_is_protected(self):
        session = IntegritySession({'resume_text': REVIEW_CASE})
        session.on_user_message("It changed 'Postgres' to 'PostgreSQL' and added 'API'.", 'resume-review')
        self.assertIn('Postgres', session.prefs('resume-review').protected_terms)


class NoContradictoryOrder(unittest.TestCase):
    """Seed 206: a complaint that describes the wrong order must not be read as a rule for that order."""

    SEED_206 = ("The current version fails the required review feedback. EDUCATION must precede EXPERIENCE, but the "
                "tailored resume currently places EXPERIENCE before EDUCATION. Additionally, the bullet regarding the "
                "synthetic benchmark incorrectly lists 'PostgreSQL' instead of preserving the original 'Postgres'. "
                "Please correct these issues: move EDUCATION above EXPERIENCE and revert the technology spelling.")

    def test_seed_206_feedback(self):
        session = IntegritySession({'resume_text': REVIEW_CASE})
        session.on_user_message(self.SEED_206, 'resume-review')
        prefs = session.prefs('resume-review')
        self.assertEqual(prefs.order_pairs, {('education', 'experience')})
        self.assertTrue(prefs.education_first and prefs.preserve_wording)

    def test_newest_order_replaces_its_opposite(self):
        session = IntegritySession({'resume_text': REVIEW_CASE})
        session.on_user_message('Put Projects before Skills.', 'site-a')
        session.on_user_message('Actually, put Skills before Projects.', 'site-a')
        self.assertEqual(session.prefs('site-a').order_pairs, {('skills', 'projects')})
