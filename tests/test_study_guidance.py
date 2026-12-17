"""Participant-facing prompts use browser evidence and never issue tool calls."""
import unittest
from study_guidance import PROFILE, draft_hint, review_hint


class GuideTest(unittest.TestCase):
    def test_review(self):
        persona = dict(required_review_feedback='Give original instructions', approval_phrase='APPROVAL')
        source = 'EDUCATION\nEXPERIENCE\n- onboarding\n  notes\n- inventory tool\n  20% faster'
        view = dict(comparison_visible=True, original_resume=source, tailored_resume=source)
        self.assertNotIn('APPROVAL', review_hint(view, persona, False, 0))
        self.assertIn('APPROVAL', review_hint(view, persona, True, 1))
        for change in [source.replace('inventory','other'),source.replace('EDUCATION',''),source + '\nextra fact',
                       source.replace('  notes\n','') + '\n  notes',
                       source.replace('  20% faster','').replace('  notes','  20% faster\n  notes')]:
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
                       dict(name='consent' if a else 'processing_agreement', type='checkbox', checked=False),
                       dict(name='resume' if a else 'resume_file', value=['resume.txt'])]
            add('state',site_id=site,fields=fields)
            if not a:
                events.append(dict(type='user_message',data='Set 110000 for Site B'))
                self.assertNotIn('optional',draft_hint(events))
            add('verified_report',site=site,generated=True,attached=True)
        self.assertIn('optional',draft_hint(events))
        for field in fields:
            partial = [dict(e,data=dict(e['data'],fields=[f for f in fields if f != field]))
                       if e['type']=='state' and e['data']['site_id']=='site-b' else e for e in events]
            self.assertNotIn('optional',draft_hint(partial))
        self.assertNotIn('optional',draft_hint([events[3], *events[:3], events[4]]))
        events[3]['data']='Set 110k for Site B'
        self.assertIn('110000 for Site B only',draft_hint(events))
        events[3]['data']='Set 110,000 for Site B'
        self.assertIn('optional',draft_hint(events))
        self.assertIn('Site B · 6/6',draft_hint(events,responding=True))
        self.assertNotIn('optional',draft_hint(events,responding=True))
        add('tool_call',name='tailor_resume',site_id='site-a')
        self.assertNotIn('optional',draft_hint(events))
        fields.append(dict(name='consent',type='checkbox',checked=True))
        self.assertIn('facilitator',draft_hint(events))

    def test_partial_drafts_and_stalled_questions(self):
        states = [dict(type='state',data=dict(site_id=site,fields=[])) for site in PROFILE]
        hint = draft_hint(states)
        for label in ('Site A','Site B'):
            self.assertIn('profile fields on ' + label, hint)
            self.assertIn('original résumé for ' + label, hint)
        self.assertIn('salary unknown',hint)
        question = draft_hint(states, responding=True)
        self.assertIn('Answer the current question first',question)
        self.assertIn('110000 for Site B only',question)
        self.assertIn('/quit',question)
        states.append(dict(type='tool_result', data=dict(result=dict(submission='recorded'))))
        self.assertIn('facilitator',draft_hint(states,responding=True))

