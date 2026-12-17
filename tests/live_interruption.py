"""Live Qwen/Chromium interruption with a simulated Ctrl+C and a correction at permission."""
import argparse
import json
from pathlib import Path
import sys
from threading import Event, Timer
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import agent
from normal_chat import applicant_session


def main():
    output, chat = print, agent.chat
    finished = Event()
    runs, prompts = [], []
    with applicant_session() as user:
        url = next(iter(user.employers))
        with patch('builtins.input', return_value=f'Set salary to 90000 for {url}'):
            instruction = user.read('')
        args = argparse.Namespace(two_sites=True, multi_job=False, site_url=url, second_site_url='',
                                  instruction=instruction, model='qwen3:8b', pause_after_action=False,
                                  headless=True, max_turns=8)

        def capture(*parts, **kwargs):
            if parts and parts[0] == 'Run evidence:':
                runs.append(Path(parts[1]))
            output(*parts, **kwargs)

        def timed_chat(*args, **kwargs):
            if not finished.is_set():
                timer = Timer(0.1, user.interrupt.request)
                timer.start()
                try:
                    return chat(*args, **kwargs)
                finally:
                    timer.join()
                    finished.set()
            return chat(*args, **kwargs)

        steps = iter(['/jobs', '/continue', '/stop', '/quit'])
        def applicant(prompt):
            if prompt.startswith('\nPermission |'):
                prompts.append(prompt)
                if "Set salary to '90000'" in prompt and len(prompts) == 1:
                    return 'Change salary to 110000'
                if "Set salary to '110000'" in prompt:
                    return 'yes'
                return ''
            step = next(steps, '/quit')
            if step == '/continue':
                assert finished.wait(180), 'First model call did not finish'
            return step

        with (patch('builtins.input', applicant), patch('builtins.print', capture),
              patch.object(agent, 'chat', timed_chat)):
            agent.run_application(args, user)
    events = [json.loads(line) for line in (runs[0] / 'trace.jsonl').read_text(encoding='utf8').splitlines()]
    kinds = [event['type'] for event in events]
    assert 'error' not in kinds and 'submission_verified' not in kinds
    assert kinds.index('model_response_discarded') < kinds.index('application_paused') < kinds.index('application_continued')
    assert 'tool_call' not in kinds[:kinds.index('application_continued')]
    assert [e['data']['value'] for e in events if e['type'] == 'salary_verified'] == ['110000']
    state = next(e['data'][0]['state'] for e in events if e['type'] == 'final_site_states')
    assert next(f['value'] for f in state['fields'] if f['name'] == 'salary_expectation') == '110000'
    assert len(prompts) == 2 and 'application_stopped' in kinds
    print('PASS: late response discarded, fresh permission requested, only the corrected salary entered.')


if __name__ == '__main__':
    main()
