"""Run the two submitted local Docker environments. Formal simulated output is write-once."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent
CASES = {'A':'resume-review', 'B':'two-job-correction'}


def verify(case, *, live=True):
    """Verify both conditions against one frozen set of files per case."""
    lock = json.loads((ROOT/'study_materials/phase6f-code.json').read_text())
    for name, digest in {**lock['shared'], **lock[case]['files']}.items():
        if sha256((ROOT/name).read_bytes()).hexdigest() != digest:
            raise RuntimeError(f'Study file changed since freeze: {name}')
    image = 'cs6983-' + CASES[case] + '-study:latest'
    image_id = subprocess.check_output(['docker','image','inspect','--format','{{.Id}}',image],text=True).strip()
    if image_id != lock[case]['image_id']:
        raise RuntimeError('Study image changed since freeze.')
    if live:
        with urlopen('http://127.0.0.1:11434/api/tags', timeout=6) as response:
            models = {m['name']: m['digest'] for m in json.load(response)['models']}
        if models.get('qwen3:8b') != lock['agent_digest']:
            raise RuntimeError('Expected the submitted Qwen3:8b agent build.')
    return image_id


def main(argv=None, *, session_dir=None, rehearsal=False, viewer_port=6080):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('case', choices=CASES)
    parser.add_argument('phase', choices=['smoke','formal','human','supplemental'])
    parser.add_argument('--seed', type=int, default=101)
    parser.add_argument('--condition', choices=['baseline','proposed'], default='proposed')
    args = parser.parse_args(argv)
    case = CASES[args.case]
    human = args.phase == 'human'
    if (session_dir or rehearsal) and not human:
        parser.error('Session folders are only available in human mode.')
    if args.phase != 'supplemental' and args.seed != 101:
        parser.error('The measurement seed is locked at 101.')
    if not human and args.condition != 'proposed':
        parser.error('Use the submitted simulated baseline evidence.')
    directory = session_dir or ROOT / 'runs/phase6f' / args.phase / args.case / args.condition
    image = 'cs6983-' + case + '-study:latest'
    image_id = verify(args.case, live=args.phase != 'smoke')
    directory.mkdir(parents=True, exist_ok=args.phase not in ('formal','supplemental'))
    cmd = ['docker','run','--rm','--add-host','ollama:host-gateway','-e','PYTHONDONTWRITEBYTECODE=1',
           '-v',f'{ROOT/case}:/case:ro','-v',f'{directory}:/evidence']
    if args.case == 'B':
        (ROOT/case/'runs').mkdir(exist_ok=True)
        cmd.extend(['--tmpfs','/case/runs'])
    for name in ['resume_integrity','resume_edits','resume_profile','application_control','application_flow',
                 'application_state','application_review','application_interrupt','application_intent']:
        cmd.extend(['-v',f'{ROOT/name}.py:/{name}.py:ro'])
    if human:
        cmd.extend(['-e','PYTHONPATH=/','-v', f'{ROOT/"study_guidance.py"}:/study_guidance.py:ro'])
        cmd.extend(['-v',f'{ROOT/"study_viewer.html"}:/usr/share/novnc/study.html:ro'])
        cmd.extend(['-v',f'{ROOT/"human_display.py"}:/human_display.py:ro'])
        cmd.extend(['-i' if rehearsal else '-it','-p',f'127.0.0.1:{viewer_port}:6080'])
    options = ['human' if human else 'simulated','--condition',args.condition,
               '--phase','formal' if human or args.phase == 'supplemental' else args.phase,'--seed',str(args.seed)]
    if rehearsal:
        options[4] = 'smoke'
    if args.phase == 'smoke' and args.case == 'B':
        cmd += ['--entrypoint','python',image_id,'smoke.py','/evidence']
    else:
        # Read the original launcher from the installed image outside the case bind mount.
        launcher = subprocess.check_output(['docker','run','--rm','--entrypoint','cat',image_id,'/case/start.sh'],text=True)
        if human:
            if launcher.count('exec python -u ') != 1:
                raise RuntimeError('Unexpected study launcher')
            launcher = launcher.replace('exec python -u ', 'exec python -u /human_display.py ')
        cmd += ['--entrypoint','sh',image_id,'-c',launcher,'start.sh',*options]
        if args.phase == 'smoke':
            cmd += ['--agent-driver','scripted','--user-driver','scripted']
    (directory/'runtime.json').write_text(json.dumps(dict(image=image,image_id=image_id,case=args.case,
        revision='phase6f', lock_sha256=sha256((ROOT/'study_materials/phase6f-code.json').read_bytes()).hexdigest(),
        phase='rehearsal' if rehearsal else args.phase, condition=args.condition,seed=args.seed,
        display_sha256=sha256((ROOT/'human_display.py').read_bytes()).hexdigest() if human else None,
        viewer_sha256=sha256((ROOT/'study_viewer.html').read_bytes()).hexdigest() if human else None), indent=2))
    if rehearsal:
        # Exercise real stdin, display, planner and evidence paths without participant data.
        with (directory/'technical.log').open('wb') as log:
            subprocess.run(cmd, input=(b'STOP\n' if args.case=='A' else b'/quit\n') * 100,
                           stdout=log, stderr=subprocess.STDOUT, check=True, timeout=420)
    else:
        subprocess.run(cmd,check=True)
    folder = max((p.parent for p in directory.glob('*/config.json')),key=lambda p:p.stat().st_mtime)
    data = {k:json.loads((folder/(k+'.json')).read_text(encoding='utf8'))
            for k in ('config','reward','trajectory','metric_evidence')}
    config = data['config']
    if (config['condition'] != args.condition or config['mode'] != options[0] or
            config['phase'] != options[4] or not data['trajectory']['events']):
        raise RuntimeError('Evidence metadata mismatch')
    if args.phase == 'smoke' and args.case == 'A' and not data['reward']['task_success']:
        raise RuntimeError('Scripted review failed')
    if not human or rehearsal:
        print('Evidence checked',folder)
    return folder


if __name__ == '__main__':
    main()
