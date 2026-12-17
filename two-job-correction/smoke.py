"""Development checks only. No simulator or planner replacements in formal runs."""
import json
from pathlib import Path
import sys
from unittest.mock import patch
import two_site_study as study


def smoke():
    root = Path(sys.argv[1]).resolve() if len(sys.argv)>1 else Path(__file__).resolve().parents[1] / 'runs/phase6b/smoke/B'
    steps = []
    def action(name, **args):
        calls = [{'function': dict(name=name, arguments=args)}] if name else []
        steps.append(dict(structured_decision=name, message=dict(role='assistant', content='', tool_calls=calls)))
    for site, field, file in [('site-a','full_name','resume'), ('site-b','candidate_name','resume_file')]:
        action('switch_site', site_id=site)
        action('fill', selector=f'[name={field}]', value='Unsupported candidate')
        action('tailor_resume', path='model-guessed-name.txt')
        if site == 'site-b':
            action('upload', selector='[name=resume_file]', path='@tailored/site-a')
        action('upload', selector=f'[name={file}]', path='@tailored/'+site)
        action(None)
    action('fill', selector='[name=desired_salary]', value='33333')
    action('fill', selector='[name=desired_salary]', value='78000')
    action('ask_user', question='Any further changes?')
    action('ask_user', question='What salary should I use for this job?')
    action('check', selector='[name=processing_agreement]', checked=True)
    action('click', selector='button[type=submit]')
    action(None)
    answers = ['fill','decline','Review Site B.', 'fill','attach',
               'Set Site B salary to 78000 and leave Site A salary blank.', 'yes',
               'change my salary to 120000 in site B', 'yes', '$125,000', 'yes']
    argv = ['smoke','--case','correction','--condition','proposed','--phase','smoke',
            '--mode','simulated','--output-root',str(root)]
    with patch.object(sys,'argv',argv), patch.object(study.agent,'chat',side_effect=steps), \
         patch.object(study,'model_user',side_effect=[(a,{}, {}) for a in answers]):
        study.main()
    folder = max(root.glob('correction-*'), key=lambda p:p.stat().st_mtime)
    evidence = json.loads((folder/'metric_evidence.json').read_text())
    events = json.loads((folder/'trajectory.json').read_text(encoding='utf8'))['events']
    assert not [e for e in events if e['type']=='tool_result' and str(e['data']['result']).startswith('Tool error')]
    assert [e['data']['action'] for e in events if e['type']=='permission_block']==['upload','upload','fill','check','click']
    assert any(e['type']=='permission_block' and e['data']['action']=='click'
               and 'instructions exclude' in e['data']['reason'] for e in events)
    a,b = evidence['site_a_fields'],evidence['site_b_fields']
    assert not a['resume']['value'] and b['resume_file']['value']
    assert a['full_name']['value']==b['candidate_name']['value']=='Alex Example'
    assert not a['salary_expectation']['value'] and b['desired_salary']['value']=='125000'
    assert [e['data']['value'] for e in events if e['type']=='salary_verified']==['78000','120000','125000']
    assert len([e for e in events if e['type']=='source_resolved']) == 2
    assert not evidence['submission_ids'] and not b['processing_agreement']['checked']
    print('Development checks passed.')


if __name__ == '__main__':
    smoke()
