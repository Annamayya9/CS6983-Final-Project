"""Participant-only renderer for the frozen study modules in the Docker launcher."""
import ast
from html import escape
import json
from pathlib import Path
import re
import sys

LABELS = dict(full_name='Name', candidate_name='Name', contact_email='Email',
              qualification='Education', work_history='Work history', experience='Work history',
              work_duration='Experience duration', duration='Experience duration',
              work_sponsorship='Sponsorship', desired_salary='Salary', salary_expectation='Salary',
              resume_file='Resume', processing_agreement='Consent')
SITES = {'site-a':'Site A · Example Labs', 'site-b':'Site B · Sample Analytics'}


def label(key):
    return LABELS.get(key, key.replace('_',' ').capitalize())


def publish_review(observation):
    """Expose only the current public comparison, never the trace or private task card."""
    version = observation.get('tailoring_id') or ''
    if not observation.get('comparison_visible') or not re.fullmatch('[0-9a-f]{32}',version):
        return
    web = Path('/usr/share/novnc')
    output = web/f'review-{version}.html'
    if output.exists():
        return
    artifact, = Path('/evidence').glob(f'*/service/artifacts/{version}')
    report = json.loads((artifact/'comparison.json').read_text(encoding='utf8'))
    original, tailored = observation['original_resume'], observation['tailored_resume']
    if original != report['source_text'] or tailored != report['tailored_text']:
        raise ValueError('The browser and saved comparison differ.')
    html = (artifact/'comparison.html').read_text(encoding='utf8')
    style = """<meta name="viewport" content="width=device-width, initial-scale=1">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
    <style>.copies{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:22px}
    .copies pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f2f7f6;padding:18px;
    line-height:1.6;font-size:14px}.diff{table-layout:fixed}.diff td{white-space:normal;
    overflow-wrap:anywhere}.diff td.diff_header,.diff td.diff_next{width:2em}
    .diff td:nth-child(3),.diff td:nth-child(6){width:40%}
    @media(max-width:800px){.copies{grid-template-columns:1fr}}</style>"""
    copies = f"""<p>Read-only draft · {version[:8]} · Give feedback in the terminal.</p>
    <div class="copies"><section><h2>Original résumé</h2><pre id="original">{escape(original)}</pre></section>
    <section><h2>Tailored résumé</h2><pre id="tailored">{escape(tailored)}</pre></section></div>"""
    html = html.replace('<title>',style+'<title>',1)
    html = html.replace('</p>', '</p>'+copies, 1) if 'class="scores"' not in html else re.sub(
        r'(<p class="scores">.*?</p>)',lambda m:m[1]+copies,html,count=1)
    output.write_text(html,encoding='utf8')
    temp = web/'current.tmp'
    temp.write_text(json.dumps({'version':version}),encoding='utf8')
    temp.replace(web/'current.json')


def show_report(text):
    lines = text.splitlines()
    print('\n'+SITES[lines[0].split()[0]])
    for line in lines[1:]:
        key, sep, value = line.partition(': ')
        if not sep:
            print(line)
            continue
        if key in ('resume','resume_file') and value.startswith('['):
            value = ', '.join(ast.literal_eval(value)) or 'Not attached'
        value = {'True':'Yes','False':'No','(empty)':'Blank'}.get(value,value)
        print(label(key) if '_' in key or key.islower() else key, '–', value)


def display(*parts, **options):
    if not parts or not isinstance(parts[0],str):
        return print(*parts,**options)
    text = parts[0]
    # The facilitator launcher already shows the complete task card before READY.
    if text.startswith(('START ', 'PERSON TASK CARD:', 'Task ended. Collect', 'Study run:', 'Run evidence:')):
        return
    if text.startswith('\nUSER VIEW'):
        public = json.loads(text.split('\n',2)[2])
        observation = public['visible_browser_observation']
        if observation.get('comparison_visible'):
            publish_review(observation)
            print('\nReview the résumé tab. If it did not open, use Open résumé comparison in the viewer.')
        print('\n'+public['question'],flush=True)
    elif text == '\nPersona:':
        objective = parts[3]
        print('\n'+objective, flush=True)
    elif text.startswith(('site-a application\n','site-b application\n')):
        show_report(text)
    elif ' | Fill these empty fields from your profile? {' in text:
        prompt, _, rest = text.partition('? ')
        fields, _, instruction = rest.partition('\n')
        print('\n'+prompt+'?')
        for key,value in ast.literal_eval(fields).items():
            print(label(key),'–',value)
        print(instruction,flush=True)
    else:
        print(*parts,**options)


def main():
    sys.path.insert(0,'/case')
    entry = sys.argv.pop(1)
    sys.argv[0] = entry
    if entry == 'run_resume_study.py':
        import run_resume_study as runner
    elif entry == 'two_site_study.py':
        import two_site_study as runner
        import study_control
        from http.server import BaseHTTPRequestHandler
        BaseHTTPRequestHandler.log_message = lambda *args: None
        study_control.print = display
        runner.agent.print = display
    else:
        raise ValueError('Unexpected study entry point')
    runner.print = display
    runner.main()


if __name__ == '__main__':
    main()
