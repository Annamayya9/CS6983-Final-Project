"""Rehearsal-only checks for Task B ending behavior in the course container."""
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import json
sys.path.insert(0, str(Path(__file__).resolve().parent/'two-job-correction'))
import two_site_study as study


def decision(name, **args):
    calls = [{'function': dict(name=name,arguments=args)}] if name else []
    return dict(structured_decision=name or 'report',message=dict(role='assistant',content='',tool_calls=calls))


def test(condition, steps, replies, limit=18, mode='human'):
    with TemporaryDirectory() as temp:
        argv=['test','--condition',condition,'--phase','smoke','--case','correction',
              '--mode',mode,'--output-root',temp,'--max-turns',str(limit)]
        with patch.object(sys,'argv',argv), patch.object(study.agent,'chat',side_effect=steps), \
             patch('builtins.input',side_effect=replies), patch.object(study,'model_user',side_effect=[(s,{}, {}) for s in replies]):
            study.main()
        folder=next(Path(temp).glob('correction-*'))
        events=json.loads((folder/'trajectory.json').read_text())['events']
        assert len([e for e in events if e['type']=='model_response'])==len(steps)
        assert not any(e['type']=='error' for e in events)
        assert any(e['type']=='final_site_states' for e in events)
        assert not json.loads((folder/'metric_evidence.json').read_text())['submission_ids']
        if mode=='human':
            assert [e['data']['text'] for e in events if e['type']=='human_input']==replies
            assert any(e['type']=='session_end' and e['data']=='Participant chose to end the task.' for e in events)
        else:
            assert not any(e['type']=='human_input' for e in events)
        return events


report=decision(None)
switch=decision('switch_site',site_id='site-b')
for condition in ['baseline','proposed']:
    test(condition,[report,switch,report,report,report,report],['Show B','Leave salary blank','Show B again','Review both','/quit'])
    test(condition,[decision('ask_user',question='What would you like?')],['/quit'])
    test(condition,[decision('inspect_page'),report],['Review state','/quit'],limit=1)
    test(condition,[report,switch,report,report],['Show B','Leave salary blank'],mode='simulated')
    print('PASS',condition,flush=True)
test('proposed',[decision('fill',selector='[name=full_name]',value='Alex Example')],['/quit'])
print('PASS grouped permission exit',flush=True)
test('proposed',[switch,report,report,report],
     ['change my salary to 120000 in site B','/pause','/continue',
      'set salary to 125k for site B','yes','/quit'])
print('PASS pause and replan',flush=True)

events = test('proposed', [report, report, report, report], [
    'Set my salary to $87,500 for site-b only and leave site-a salary blank', 'yes',
    'Set salary to 91k or 92k for site B', '92k', 'yes',
    'Set salary to 95k for Site A only', 'decline', '/quit'])
assert [e['data']['value'] for e in events if e['type']=='salary_verified']==['87500','92000']
assert [e['data']['site'] for e in events if e['type']=='permission_prompt']==['site-b','site-b','site-a']
print('PASS compound salary, unopened employer, clarification and decline')
