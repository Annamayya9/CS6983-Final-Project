"""Feedback-phrasing fixes from the Dec 14 dev runs (seeds 204-206), tested on integrity_core.py.

These moved from the root tests when feature/normal-use was merged into main: the root resume_integrity.py stays
as frozen for the guided study, and the fixes live in this package's copy, integrity_core.py.
"""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from integrity_core import IntegritySession  # noqa: E402

REVIEW_CASE = (ROOT.parent / 'evaluation/cases/resume_review/input/resume.txt').read_text(encoding='utf-8')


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


if __name__ == '__main__':
    unittest.main()
