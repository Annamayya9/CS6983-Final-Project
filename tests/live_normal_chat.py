"""Exercise --normal with real Ollama, Chromium, two fresh sites and applicant messages."""
import json
from pathlib import Path
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import agent


def main():
    urls = []
    turns = iter(('resume', 'first', 'approve', 'attach', 'second', 'approve', 'attach', 'salary', 'quit'))
    second_shared = False
    run_dir = None
    real_print, real_chat = print, agent.chat

    def output(*args, **kwargs):
        nonlocal run_dir
        line = ' '.join(map(str, args))
        if line.startswith(('Example Labs: http', 'Sample Analytics: http')):
            urls.append(line.split()[-1])
        if line.startswith('Run evidence: '):
            run_dir = Path(line.removeprefix('Run evidence: '))
        real_print(*args, **kwargs)

    def applicant(prompt):
        nonlocal second_shared
        if prompt.startswith('\nPermission |'):
            if 'Attach tailored_resume.txt' in prompt:
                return 'attach'
            if 'Sample Analytics' in prompt and "Set salary to '110000'" in prompt:
                return 'yes'
            return ''
        if prompt.startswith('Your response:'):
            return 'Please use the resume I supplied and the details in my request. Leave other fields blank.'
        step = next(turns)
        if step == 'resume':
            return '/resume "' + str(ROOT / 'profiles/tailoring_resume.txt') + '"'
        if step == 'approve':
            return '/approve'
        if step == 'attach':
            return 'Attach the approved tailored resume for this job now. Leave all other fields unchanged.'
        if step == 'first':
            return f'Prepare a draft at {urls[0]}. Tailor my resume for this role and show me the preview. Leave the salary blank and leave the application unsubmitted.'
        if step == 'second':
            second_shared = True
            return f'Now prepare a second draft at {urls[1]}. Tailor my original resume for this job and show me the preview. Leave its salary blank and leave both drafts unsubmitted.'
        if step == 'salary':
            return 'Set the salary on the second application to 110000. Leave the first salary blank. Keep both unsubmitted.'
        return '/quit'

    def checked_chat(messages, *args, **kwargs):
        if not second_shared:
            assert urls[1] not in json.dumps(messages), 'Second URL disclosed too early'
        return real_chat(messages, *args, **kwargs)

    with patch('builtins.input', applicant), patch('builtins.print', output), patch.object(agent, 'chat', checked_chat), patch.object(sys, 'argv', ['agent.py', '--normal', '--headless']):
        agent.main()
    events = [json.loads(line) for line in (run_dir / 'trace.jsonl').read_text(encoding='utf8').splitlines()]
    assert not any(e['type'] == 'error' for e in events)
    states = next(e['data'] for e in events if e['type'] == 'final_site_states')
    memory = next(e['data'] for e in events if e['type'] == 'final_application_memory')
    jobs = {j['site']: j for j in memory['applications']}
    assert jobs['site-b']['intent']['salary']['verified'] == '110000'
    assert jobs['site-a']['intent']['salary']['requested'] == jobs['site-a']['intent']['salary']['verified'] == ''
    assert not any(j['consent'] or j['reference'] for j in jobs.values())
    assert not any(e['type'] == 'verification_failed' for e in events)
    for site in jobs:
        approvals = [e['data'] for e in events if e['type'] == 'resume_approved' and e['data']['site'] == site]
        checks = [e['data'] for e in events if e['type'] == 'upload_verification' and e['data']['site'] == site]
        assert len(approvals) == len(checks) == 1 and checks[0]['verified']
        assert checks[0]['version_id'] == approvals[0]['version_id']
        assert checks[0]['attached_sha256'] == jobs[site]['attached']['sha256']
    reports = {e['data']['site']: e['data'] for e in events if e['type'] == 'verified_report'}
    for site, field, expected in [('site-a','salary_expectation',''), ('site-b','desired_salary','110000')]:
        state = next(s['state'] for s in states if s['site_id'] == site)
        assert next(f['value'] for f in state['fields'] if f['name'] == field) == expected
        assert reports[site]['attached'] and 'Submission recorded: False' in reports[site]['text'], reports[site]
    print('PASS: both site-specific attachments verified, Site B salary corrected, both drafts unsubmitted.')


if __name__ == '__main__':
    main()
