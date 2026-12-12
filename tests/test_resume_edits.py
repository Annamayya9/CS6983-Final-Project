import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from resume_edits import describe, edit_choices, load_draft, ordinal_move, propose, render
from resume_relevance import build_comparison, write_artifacts


class ResumeEdits(unittest.TestCase):
    fact = 'Presented weekly to non-technical stakeholders.'

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = 'Alex\nEXPERIENCE\n- Built Python APIs.\n- Wrote SQL queries.\n- Collaborated on tests.\n'
        self.path = self.create('site-b', 'SQL')

    def create(self, site, job):
        report = build_comparison(self.source, job, site, 'resume.txt')
        folder = self.root / site / 'initial'
        write_artifacts(report, folder)
        return folder / 'tailored_resume.txt'

    def add(self):
        return propose(self.path, 'add_achievement', dict(destination='B5', achievement=self.fact), 'add')

    def test_identity_across_order_and_rewrite(self):
        first = describe(load_draft(self.create('site-a', 'Python')))['bullets']
        second = describe(load_draft(self.path))['bullets']
        self.assertNotEqual(first['B3']['position'], second['B3']['position'])
        self.assertEqual(first['B3']['base'], second['B3']['base'])
        edit = propose(self.path, 'rewrite_bullet', dict(bullet_id='B3', text='Developed Python APIs.'), 'rewrite')
        self.assertEqual(describe(load_draft(edit.after))['bullets']['B3']['base'], '- Developed Python APIs.')

    def test_move_twice_remove_and_undo(self):
        revision = self.add()
        for request, expected in [('Ah mb, 2nd bullet, not last', 'B3'),
                                  ('Move it from the second bullet to the first', 'B4')]:
            draft = load_draft(revision.after)
            params = ordinal_move(request, draft)
            self.assertEqual(params['destination'], expected)
            revision = propose(revision.after, 'move_achievement', params, request, revision, params)
            self.assertEqual(len(revision.changes), 2)
            self.assertEqual(render(load_draft(revision.after)).count(self.fact), 1)
        remove = propose(revision.after, 'remove_achievement', dict(achievement_id=params['achievement_id']), 'remove')
        self.assertEqual(remove.after.read_bytes(), self.path.read_bytes())
        undo = propose(remove.after, 'undo_edit', {}, 'undo', remove)
        self.assertEqual(undo.after.read_bytes(), revision.after.read_bytes())
        undo2 = propose(undo.after, 'undo_edit', {}, 'undo', undo)
        self.assertEqual(undo2.after.read_bytes(), revision.before.read_bytes())

    def test_clarification_and_discussion(self):
        draft = load_draft(self.add().after)
        with self.assertRaises(ValueError):
            ordinal_move('Move it', draft)
        with self.assertRaises(ValueError):
            ordinal_move('Move it from last bullet to 7th', draft)
        self.assertIsNone(ordinal_move('Why did you move it to the second bullet, not last?', draft))
        self.assertEqual(edit_choices('Just discuss', draft, None), (True, set()))
        self.assertEqual(edit_choices('Include it in the last bullet', draft, None), (True, {'add_achievement'}))

    def test_no_duplicate_or_wrong_target(self):
        path = self.add().after
        draft = load_draft(path)
        params = ordinal_move('2nd bullet not last', draft)
        with self.assertRaises(ValueError):
            propose(path, 'move_achievement', dict(params, destination='B4'), 'move', expected=params)
        with self.assertRaises(ValueError):
            propose(path, 'add_achievement', dict(destination='B4', achievement=self.fact), 'add')
        with self.assertRaises(ValueError):
            propose(path, 'edit_passages', dict(changes=[dict(old_text='Built Python APIs.', new_text='Replaced.')]), 'edit')
        self.assertEqual(load_draft(path), draft)
