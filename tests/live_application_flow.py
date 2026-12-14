"""Replay the applicant's edit, correction and application on local Sample Analytics."""
import argparse
import json
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import agent
import two_site_server
from normal_chat import applicant_session


def main():
    with tempfile.TemporaryDirectory() as tmp, applicant_session() as user:
        url = list(user.employers)[1]
        responses = [f'/resume "{ROOT / "profiles/sample_resume.pdf"}"',
                     f'Tailor my résumé for {url} and show me the PDF preview.',
                     "please update the 3rd bullet in my experience saying that I've presented work to non-technical people every week",
                     'Hey, mb. Add it to the 2nd bullet, not the 3rd one', '/approve',
                     'Great! please apply', 'fill', 'Yes', 'yes', '', 'attach', 'consent', 'submit', '/quit']
        with (patch('builtins.input', side_effect=responses), patch.object(agent, 'ROOT', Path(tmp)),
              patch.object(two_site_server, 'OUTPUT', Path(tmp) / 'submitted')):
            args = argparse.Namespace(two_sites=True, multi_job=False, site_url=url, second_site_url='',
                                      instruction=user.read('') + '\n' + user.read(''), model='qwen3:8b',
                                      pause_after_action=False, headless=True, max_turns=12)
            agent.run_application(args, user)
        events = [json.loads(line) for line in next(Path(tmp).rglob('trace.jsonl')).read_text(encoding='utf8').splitlines()]
        def data(kind):
            return [e['data'] for e in events if e['type'] == kind]
        assert not data('error') and not data('action_not_executed')
        assert [p['action'] for p in data('permission_decision') if p['granted']] == [
            'resume_profile', 'sponsorship', 'upload', 'consent', 'submit']
        assert len(data('model_response')) == 4
        review, = data('final_review')
        assert review['fields']['work_sponsorship'] == 'yes' and not review['fields']['desired_salary']
        assert 'internal application. Presented work to non-technical people every week.' in review['fields']['work_history']
        assert review['sha256'] == data('upload_verification')[0]['attached_sha256']
        receipt, = data('submission_verified')
        assert receipt['site'] == 'site-b' and receipt['reference']
        print('PASS: one application request, approved edits, separate permissions and verified receipt.')


if __name__ == '__main__':
    main()
