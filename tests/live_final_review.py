"""Use real Qwen and Chromium to correct an application at final review, locally only."""
import argparse
import json
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import agent
from normal_chat import applicant_session
import two_site_server


def main():
    with tempfile.TemporaryDirectory() as tmp, applicant_session() as user:
        url = next(iter(user.employers))
        with patch('builtins.input', side_effect=[
            f'/resume "{ROOT / "profiles/sample_resume.pdf"}"',
            f'Fill the application at {url} from my resume. Leave it unsubmitted.',
        ]):
            instruction = user.read('') + '\n' + user.read('')
        args = argparse.Namespace(two_sites=True, multi_job=False, site_url=url, second_site_url='',
                                  instruction=instruction, model='qwen3:8b', pause_after_action=False,
                                  headless=True, max_turns=12)
        reviews = []
        steps = iter(['Set sponsorship to no.', 'Check the consent box for Example Labs.',
                      'Submit the application.', '/quit'])
        run = []
        display = print
        last_question = ''

        def output(*parts, **kwargs):
            nonlocal last_question
            if parts and parts[0] == '\nAgent:':
                last_question = parts[1]
            if parts and parts[0] == 'Run evidence:':
                run.append(Path(parts[1]))
            display(*parts, **kwargs)

        def applicant(prompt):
            if 'Desired annual salary (optional)' in prompt:
                return ''
            if prompt.startswith('\nPermission |'):
                if 'Final review' in prompt:
                    reviews.append(prompt)
                    display(prompt)
                    if len(reviews) == 1:
                        return 'Set salary to 110000'
                    return 'submit' if 'Salary: 110000' in prompt and 'Sponsorship: no' in prompt else ''
                if 'Fill these empty fields' in prompt:
                    return 'fill'
                if 'Type consent' in prompt:
                    return 'consent'
                if 'Type attach' in prompt:
                    return 'attach'
                if "Set sponsorship to 'no'" in prompt or "Set salary to '110000'" in prompt:
                    return 'yes'
                return ''
            if prompt.startswith('Your response:'):
                return 'Set sponsorship to no.' if 'sponsorship' in last_question.lower() else 'Leave other fields unchanged.'
            return next(steps, '/quit')

        with (patch.object(two_site_server, 'OUTPUT', Path(tmp)),
              patch('builtins.input', applicant), patch('builtins.print', output)):
            agent.run_application(args, user)
        events = [json.loads(line) for line in (run[0] / 'trace.jsonl').read_text(encoding='utf8').splitlines()]
        assert not any(e['type'] == 'error' for e in events)
        assert len(reviews) == 2 and 'Salary: (blank)' in reviews[0] and 'Salary: 110000' in reviews[1]
        receipts = [e['data'] for e in events if e['type'] == 'submission_verified']
        assert len(receipts) == len(list(Path(tmp).glob('*.json'))) == 1
        record = json.loads((Path(tmp) / (receipts[0]['reference'] + '.json')).read_text(encoding='utf8'))
        assert record['site_id'] == 'site-a' and record['application']['salary_expectation'] == '110000'
        print('PASS: the first review was corrected, only the second was submitted, and its reference matched.')


if __name__ == '__main__':
    main()
