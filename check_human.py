"""Technical rehearsals only. Never write to human session folders."""
import json
from datetime import datetime, timezone
from threading import Event, Thread
from urllib.request import urlopen
from phase6_study import ROOT, main


def probe(stop, ready):
    while not stop.wait(.5):
        try:
            with urlopen('http://127.0.0.1:6080/study.html', timeout=1) as response:
                if b'Application viewer' in response.read():
                    ready.set()
                    return
        except OSError:
            pass


if __name__ == '__main__':
    root = ROOT/'runs/phase6c/rehearsals'/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    for case,condition in [('A','baseline'),('B','proposed'),('A','proposed'),('B','baseline')]:
        stop, ready = Event(), Event()
        watcher = Thread(target=probe,args=(stop,ready),daemon=True)
        watcher.start()
        try:
            folder = main([case,'human','--condition',condition],
                          session_dir=root/case/condition,rehearsal=True)
            events = json.loads((folder/'trajectory.json').read_text(encoding='utf8'))['events']
            terminal = (folder.parent/'technical.log').read_text(encoding='utf8')
            assert not any(marker in terminal for marker in
                           ('USER VIEW', 'PERSON TASK CARD', 'Current visible page:', 'HTTP/1.1',
                            'visible_browser_observation', 'Fill these empty fields from your profile? {'))
            if case == 'A':
                assert any(e['type']=='user_observation' and e['data']['visible_browser_observation']
                           and e['data']['question'] in terminal for e in events)
            else:
                assert any(e['type']=='initial_state' and e['data']['fields'] for e in events)
            assert ready.is_set(), 'noVNC unavailable'
            assert not any(e['type'] in ('runtime_error','error') for e in events)
            assert any(e['type']=='human_input' if case=='B' else e['actor']=='user' and
                       e['data'].get('content')=='STOP' for e in events), 'No text channel event'
            assert not (folder/'survey.json').exists()
            print('PASS',case,condition,flush=True)
        finally:
            stop.set()
            watcher.join()
