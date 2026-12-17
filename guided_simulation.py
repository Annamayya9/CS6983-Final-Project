"""Supplemental guided simulations. Mount an isolated runner over the frozen one."""
from pathlib import Path
from hashlib import sha256
import json
import subprocess
from urllib.request import urlopen

from phase6_study import ROOT, CASES, verify

SIM = 'd8b0f5e9760cd1682034f292d7ef72ec46f432149be0df7574bf2d6e92e38c04'
LOCK = ROOT/'study_materials/phase6f-code.json'
DEST = ROOT/'runs/phase6g/supplemental'
RUNNERS = {'A':'run_resume_study.py', 'B':'two_site_study.py'}


def adapter(case):
    source = (ROOT/CASES[case]/RUNNERS[case]).read_text(encoding='utf8')
    def change(old, new):
        nonlocal source
        if source.count(old) != 1:
            raise RuntimeError('Unexpected study runner: '+old)
        source = source.replace(old,new)
    if case=='A':
        change("if self.mode == 'human' and checkpoint:", "if checkpoint:")
        change("            prompt = {'persona': self.persona, 'profile': self.profile,", """            from study_guidance import review_hint
            if checkpoint and self.feedback_delivered:
                self.guided_reviews += 1
            guide = review_hint(observation, self.persona, self.feedback_delivered, self.guided_reviews)
            self.trace.emit('environment', 'participant_guidance', {'text':guide})
            prompt = {'persona': self.persona, 'profile': self.profile, 'participant_guidance': guide,""")
    else:
        start = source.index("        if prompt.startswith('Your response:'):")
        end = source.index("            text, request, response = model_user", start)
        source = source[:start] + """        from study_guidance import draft_hint
        if input_count > 18:
            user_events.append(dict(timestamp=now(), type='guided_input_limit', limit=18))
            raise agent.ParticipantStop()
        responding = prompt.startswith('Your response:')
        question = next((e['data']['arguments'].get('question','') for e in reversed(events)
                         if e['type']=='tool_call' and e['data']['name']=='ask_user'), '') if responding else ''
        objective = question + '\\n' + prompt + '\\n' + draft_hint(events, responding)
        if not responding:
            completed_followups += 1
        text, request, response = model_user(args.user_model, case['persona'], objective, observation,
                                             dialogue, profile, args.seed * 1000 + input_count)
        user_events.append(dict(timestamp=now(),type='simulated_user_model',objective=objective,
                                request=request,response=response,text=text))
        print(prompt + text, flush=True)
        if not text:
            raise ValueError('Empty simulated user response')
        if text.casefold() in ('/quit','/exit','/stop','stop'):
            raise agent.ParticipantStop()
        return text
""" + source[end:].split("        return text\n",1)[1]
        change("config['ending_policy'] = 'participant_led' if args.mode == 'human' else 'scheduled'",
               "config['ending_policy'] = 'guided_simulator_18_reply_cap'")
        change("agent.main(controller, participant_led=args.mode == 'human')","agent.main(controller, participant_led=True)")
    change("'mode': args.mode, 'condition': args.condition, 'phase': args.phase,", "'mode': args.mode, 'condition': args.condition, 'phase': args.phase, 'evaluation_round': 'supplemental_guided',")
    compile(source,RUNNERS[case],'exec')
    return source


def run(case):
    image = verify(case)
    with urlopen('http://127.0.0.1:11434/api/tags', timeout=6) as f:
        models = {m['name']:m['digest'] for m in json.load(f)['models']}
    if models.get('qwen3.5:4b') != SIM:
        raise RuntimeError('Simulated user build mismatch')
    launcher = subprocess.check_output(['docker','run','--rm','--entrypoint','cat',image,'/case/start.sh'],text=True)
    code = adapter(case)
    folder = DEST/case/'proposed'
    folder.mkdir(parents=True,exist_ok=False)
    runner = folder/RUNNERS[case]
    runner.write_bytes(code.encode())
    guide = ROOT/'study_guidance.py'
    files = [Path(__file__),LOCK,runner,guide]
    for f in files:
        if f!=runner:
            (folder/f.name).write_bytes(f.read_bytes())
    args = ['docker','run','--rm','--add-host','ollama:host-gateway','-e','PYTHONDONTWRITEBYTECODE=1',
            '-e','PYTHONPATH=/','-v',f'{ROOT/CASES[case]}:/case:ro','-v',f'{folder}:/evidence',
            '-v',f'{runner}:/case/{runner.name}:ro']
    for name in json.loads(LOCK.read_text())['shared']:
        if name.startswith(('resume_', 'application_', 'study_guidance.')):
            args.extend(['-v',f'{ROOT/name}:/{name}:ro'])
    if case=='B':
        args.extend(['--tmpfs','/case/runs'])
    args.extend(['--entrypoint','sh', image,'-c',launcher,'start.sh','simulated','--condition','proposed',
                 '--phase','formal','--seed','101'])
    meta = dict(phase='supplemental_guided', case=case, seed=101, image=image, simulator=SIM,
                agent=models['qwen3:8b'], hashes={f.name:sha256(f.read_bytes()).hexdigest() for f in files})
    (folder/'runtime.json').write_text(json.dumps(meta,indent=2))
    with (folder/'technical.log').open('wb') as log:
        subprocess.run(args,stdout=log,stderr=subprocess.STDOUT,check=True)
    config, = folder.glob('*/config.json')
    data=json.loads(config.read_text(encoding='utf8'))
    assert data['mode']=='simulated' and data['evaluation_round']=='supplemental_guided'
    print(config.parent,(config.parent/'reward.json').read_text())


if __name__=='__main__':
    import sys
    run(sys.argv[1])
