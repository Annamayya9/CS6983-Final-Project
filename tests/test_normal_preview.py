"""Replay the normal chat edit with a real browser and deterministic model actions."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import agent
import resume_integrity
from normal_chat import applicant_session
from pypdf import PdfReader


class PreviewTests(unittest.TestCase):
    def test_review_returns_to_chat(self):
        source = ROOT / 'profiles/sample_resume.pdf'
        old = '- Built Python REST API endpoints for an internal application.'
        addition = 'Reduced latency with efficient REST API design.'
        new = old + ' ' + addition
        sql = '- Used SQL for data analysis and prepared reports in Excel.'
        actions = [('tailor_resume', dict(path=str(source))), ('preview_resume', {}),
                   ('add_achievement', dict(destination='B8', achievement=addition)),
                   ('move_achievement', dict(destination='B7')),
                   ('edit_passages', dict(changes=[dict(old_text='Inventory Tool', new_text='Inventory Search'),
                                                  dict(old_text='Boston, MA', new_text='Boston, Massachusetts')]))]
        replies = [{'message': {'role': 'assistant', 'tool_calls': [
            {'function': {'name': name, 'arguments': args}}]}} for name, args in actions]
        def decide(*args, **kwargs):
            response = replies.pop(0)
            fn = response['message']['tool_calls'][0]['function']
            if fn['name'] == 'move_achievement':
                fn['arguments']['achievement_id'] = next(iter(kwargs['draft']['additions']))
                self.assertEqual(fn['arguments'], kwargs['move'])
            return response

        show = agent.show_resume
        previews = []
        panels = []
        add_panel = resume_integrity.add_review_panel

        def check_panel(page, markup):
            add_panel(page, markup)
            panel = page.locator('aside.integrity')
            self.assertEqual(page.locator('aside').count(), 1)
            self.assertEqual(panel.locator('table').count(), 0)
            self.assertFalse(panel.locator('details').evaluate('(el) => el.open'))
            self.assertNotIn('Your résumé, line', panel.inner_text())
            panel.locator('summary').click()
            panels.append(panel.inner_text())
            for width in (320, 440, 1100):
                page.set_viewport_size(dict(width=width, height=720))
                self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'), width)
            page.emulate_media(media='print')
            self.assertFalse(panel.is_visible())
            page.emulate_media(media='screen')
            panel.locator('summary').click()

        def check(context, path, content, employer, changes):
            show(context, path, content, employer, changes)
            page = context.pages[-1]
            self.assertEqual(page.locator('del').count(), len(changes))
            self.assertEqual(page.locator('ins').count(), len(changes))
            for width in (440, 1100, 1850):
                page.set_viewport_size(dict(width=width, height=720))
                box = page.locator('main').bounding_box()
                self.assertAlmostEqual(box['x'] + box['width']/2, width/2, delta=1)
                self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'), width)
            with page.expect_download(timeout=4000) as download:
                page.locator('a').click()
            self.assertEqual(download.value.path().read_bytes(), path.read_bytes())
            previews.append(PdfReader(path).pages[0].extract_text())

        with tempfile.TemporaryDirectory() as tmp, applicant_session() as user:
            url = list(user.employers)[1]
            with patch('builtins.input', side_effect=['/resume ' + str(source), 'Tailor and preview ' + url]):
                user.read(''); user.read('')
            args = agent.argparse.Namespace(two_sites=True, multi_job=False, site_url=url,
                second_site_url='', instruction='Tailor and preview', model='test',
                pause_after_action=False, headless=True, max_turns=5)
            inputs = ['Add that I reduced latency with efficient REST API design to the first bullet',
                      'oh my bad, add it to the 2nd bullet, not first', '/approve',
                      'Rename the project and expand MA', '/reject', '/quit']
            with (patch.object(agent, 'ROOT', Path(tmp)), patch.object(agent, 'show_resume', check),
                  patch.object(resume_integrity, 'add_review_panel', check_panel),
                  patch.object(agent, 'chat', side_effect=decide) as model,
                  patch('builtins.input', side_effect=inputs) as prompt):
                agent.run_application(args, user)
            events = [json.loads(line) for line in next(Path(tmp).rglob('trace.jsonl')).read_text(encoding='utf8').splitlines()]
            self.assertFalse([e['data'] for e in events if e['type']=='error' or (e['type']=='tool_result' and isinstance(e['data']['result'], str))])
            self.assertEqual(model.call_count, len(actions))
            self.assertEqual(prompt.call_count, len(inputs))
            self.assertEqual(len(previews), 4)
            self.assertEqual(len(panels), 4)
            self.assertIn('Your résumé, line', panels[0])
            self.assertNotIn(sql, panels[0])
            self.assertIn(addition, panels[1])
            self.assertNotIn('View detailed changes', previews[0])
            self.assertNotIn('latency', previews[0])
            self.assertIn(sql + ' ' + addition, ' '.join(previews[1].split()))
            fixed = ' '.join(previews[2].split())
            self.assertIn(sql, fixed)
            self.assertIn(new, fixed)
            self.assertEqual(fixed.count('latency'), 1)
            self.assertIn('Inventory Search', previews[3])
            self.assertIn('Boston, Massachusetts', previews[3])
            reviews = [e['data'] for e in events if e['type']=='resume_review']
            self.assertEqual([r['approved'] for r in reviews], [True, False])
            self.assertEqual(reviews[0]['active'], reviews[1]['active'])
            self.assertEqual(events[-1]['data'][0]['state']['fields'],
                             next(e['data']['fields'] for e in events if e['type']=='initial_state'))


    def test_skipped_suggestion_and_escaped_evidence(self):
        row = dict(original='A', proposed='<script>', reason='Suggested by the model',
                   evidence='A & B', status='Not applied: unsupported')
        markup = resume_integrity.review_table_html([row], 'Not approved yet')
        self.assertIn('1 suggestion skipped', markup.split('<details>')[0])
        self.assertIn('Not applied: unsupported', markup)
        self.assertIn('&lt;script&gt;', markup)
        self.assertIn('A &amp; B', markup)

    def test_invalid_batch(self):
        from resume_edits import replace_all
        for bad in ('absent', 'abc', 'bc'):
            with self.assertRaises(ValueError):
                replace_all('abcdef', [dict(old_text='abc', new_text='A'), dict(old_text=bad, new_text='B')])

    def test_pdf_mismatch(self):
        from resume_edits import verify_pdf
        with self.assertRaises(ValueError):
            verify_pdf(ROOT / 'profiles/sample_resume.pdf', 'Different draft')
