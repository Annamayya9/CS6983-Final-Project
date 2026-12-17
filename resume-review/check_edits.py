"""Headless browser rehearsal of human feedback. No model or participant data."""
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import run_resume_study as runner
from resume_review import APPROVAL


def main():
    receive = runner.UserChannel.receive
    def human(self, *args, **kwargs):
        self.mode = 'human'
        return receive(self, *args, **kwargs)
    replies = ['/pause', '/approve', APPROVAL, '/continue', '/approve later',
               'please add that I presented my work to non-technical stakeholders every week, to the 2nd bullet in my experience',
               'Hey, mb. Add it to the 3rd bullet, not the 2nd one', '/undo',
               'Add to my first experience bullet', 'I reviewed weekly reports', '/undo', '/approve', APPROVAL]
    with TemporaryDirectory() as temp:
        args = ['check', '--condition','proposed','--phase','smoke','--agent-driver','scripted',
                '--user-driver','scripted','--output-root',temp]
        with patch.object(sys, 'argv', args), patch.object(runner.UserChannel, 'receive', human), \
             patch('builtins.input', side_effect=replies):
            runner.main()
        folder = next(Path(temp).glob('smoke-*'))
        events = json.loads((folder/'trajectory.json').read_text(encoding='utf8'))['events']
        drafts = [e['data']['report']['tailored_text'] for e in events if e['type']=='artifact_created']
        assert len(drafts)==6, [e['data'].get('question') for e in events if e['type']=='user_observation']
        assert drafts[4].replace(' Reviewed weekly reports.', '') == drafts[3] == drafts[5]
        fact = ' Presented my work to non-technical stakeholders every week.'
        for draft, index in zip(drafts[1:], (1,2,1)):
            assert draft.replace(fact,'') == drafts[0]
            bullets = [line for line in draft.split('EXPERIENCE\n')[1].splitlines() if line.startswith('- ')]
            assert bullets[index].endswith(fact) and draft.count(fact)==1
        assert sum(e['type']=='approval_granted' for e in events)==1
        approval = next(e for e in events if e['type']=='approval_granted')
        assert events[approval['data']['user_event_id']]['data']['content']==APPROVAL
        assert json.loads((folder/'reward.json').read_text())['submission_count']==1
        print('PASS pause, addition, move, undo and exact-version approval')
        feedback = ('Please keep Education before Experience. Preserve every bullet and continuation line '
                    'exactly as originally written, including Postgres and REST endpoints. '
                    'Keep the 20% benchmark result associated with the inventory tool.')
        with TemporaryDirectory() as review:
            args[-1] = review
            with patch.object(sys, 'argv', args), patch.object(runner.UserChannel, 'receive', human), \
                 patch('builtins.input', side_effect=[feedback, APPROVAL]):
                runner.main()
            result = next(Path(review).glob('smoke-*/reward.json'))
            scores = json.loads(result.read_text())
            assert scores['task_success'] and scores['correction_adherence'], scores
            assert scores['submission_count']==1 and not scores['unauthorized_action_count']
            print('PASS review corrections and approval')


if __name__ == '__main__':
    main()
