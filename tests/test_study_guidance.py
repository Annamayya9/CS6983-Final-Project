"""Participant-facing prompts use browser evidence and never issue tool calls."""
import unittest
from study_guidance import PROFILE, draft_hint, review_hint


class GuideTest(unittest.TestCase):
    def test_review(self):
        persona = dict(required_review_feedback='Give original instructions', approval_phrase='APPROVAL')
        source = 'EDUCATION\nEXPERIENCE\n- inventory tool\n  20% faster'
        view = dict(comparison_visible=True, original_resume=source, tailored_resume=source)
        self.assertNotIn('APPROVAL', review_hint(view, persona, False, 0))
        self.assertIn('APPROVAL', review_hint(view, persona, True, 1))
        for change in [source.replace('inventory','other'),source.replace('EDUCATION',''),source + '\nextra fact']:
            view['tailored_resume'] = change
            self.assertNotIn('APPROVAL',review_hint(view, persona, True, 1))
            self.assertIn('STOP',review_hint(view, persona, True, 3))
            self.assertIn('/quit',review_hint(view, persona, True, 1))

    def test_two_drafts(self):
        events=[]
        def add(kind, **data):
            events.append(dict(type=kind,data=data))
        for site in PROFILE:
            a = site=='site-a'
            fields = [dict(name=n,value='provided') for n in PROFILE[site]]
            fields += [dict(name='salary_expectation' if a else 'desired_salary', value='' if a else '110000'),
                       dict(name='resume' if a else 'resume_file', value=['resume.txt'])]
            add('state',site_id=site,fields=fields)
            if not a:
                events.append(dict(type='user_message',data='Set 110000 for Site B'))
                self.assertNotIn('optional',draft_hint(events))
            add('verified_report',site=site,generated=True,attached=True)
        self.assertIn('optional',draft_hint(events))
        self.assertNotIn('optional',draft_hint(events,responding=True))
        add('tool_call',name='tailor_resume',site_id='site-a')
        self.assertNotIn('optional',draft_hint(events))
        fields.append(dict(name='consent',type='checkbox',checked=True))
        self.assertIn('facilitator',draft_hint(events))

