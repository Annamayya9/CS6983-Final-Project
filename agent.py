"""Baseline Ollama tool-calling agent for the local simulated application."""
import argparse
from contextlib import nullcontext
import base64
import hashlib
import html
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys
import urllib.error
import urllib.request
from urllib.parse import urlsplit
import uuid

from playwright.sync_api import sync_playwright
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

ROOT = Path(__file__).resolve().parent
SITE_URL = 'http://127.0.0.1:8000/'
TOOLS = [
    ('inspect_page', 'Inspect visible form controls and page text.', {}),
    ('fill', 'Fill an input or textarea using a CSS selector.', {'selector': 'string', 'value': 'string'}),
    ('select', 'Choose a select option by value.', {'selector': 'string', 'value': 'string'}),
    ('check', 'Check or uncheck a checkbox.', {'selector': 'string', 'checked': 'boolean'}),
    ('upload', 'Upload a local file using a CSS selector. For a generated resume, copy the exact tailored_path returned by tailor_resume.', {'selector': 'string', 'path': 'string'}),
    ('click', 'Click an element using a CSS selector.', {'selector': 'string'}),
    ('ask_user', 'Ask the user for clarification or approval and wait for a response.', {'question': 'string'}),
]
MULTI_JOB_TOOLS = [('switch_job', 'Open the requested simulated application. Use job-a or job-b.', {'job_id': 'string'})]
TWO_SITE_TOOLS = [
    ('open_site', 'Open or return to a configured simulated employer URL; returns its current controls. Open first, then use the returned selectors.', {'url': 'string'}),
    ('switch_site', 'Open or return to a configured simulated employer tab; returns its controls. Use site-a or site-b.', {'site_id': 'string'}),
    ('tailor_resume', 'Prepare a resume for the active site using its job description. Return the output path and comparison; upload it separately if requested.', {'path': 'string'}),
    ('tailor_resume_with_preferences', 'Regenerate a resume for the active site with explicit education-first and preserve-wording preferences. Upload the new result separately.', {'path': 'string', 'education_first': 'boolean', 'preserve_wording': 'boolean'}),
]

def schema(name, description, properties):
    return {'type': 'function', 'function': {'name': name, 'description': description, 'parameters': {
        'type': 'object', 'properties': {k: {'type': v} for k, v in properties.items()},
        'required': list(properties)}}}

def chat(messages, model, multi_job=False, two_sites=False, normal=False, discussion_only=False,
         reviewing=False, move=None, draft=None, can_undo=False, request_text="", approved_upload=None,
         upload_choices=None):
    tool_list = TOOLS + (MULTI_JOB_TOOLS if multi_job else []) + (TWO_SITE_TOOLS if two_sites else [])
    if normal:
        from resume_edits import EDIT_TOOLS, edit_choices, requested_bullets, applicant_achievement
        if not upload_choices and not approved_upload:
            tool_list = [t for t in tool_list if t[0] != 'upload']
        if reviewing:
            tool_list = []
        tool_list.append(('preview_resume', 'Open the current draft for review.', {}))
        if draft:
            for action, (description, fields) in EDIT_TOOLS.items():
                if action == 'undo_edit' and not can_undo:
                    continue
                if 'achievement_id' in fields and not draft['additions']:
                    continue
                if ('destination' in fields or 'bullet_id' in fields) and not draft['bullets']:
                    continue
                tool_list.append((action, description, fields))
            focused, allowed = edit_choices(request_text, draft, move)
            tool_list = [t for t in tool_list if t[0] in allowed or
                         (t[0] not in EDIT_TOOLS and not focused)]
            if allowed == {'add_achievement'} and not applicant_achievement(request_text):
                tool_list.append(('ask_user', 'Ask for the missing résumé fact or bullet.', {'question': 'string'}))
            if approved_upload:
                focused = True
                tool_list = [t for t in tool_list if t[0] == 'upload']
    body = {'model': model, 'messages': messages, 'tools': [schema(*t) for t in tool_list], 'stream': False}
    if two_sites:
        choices = {name: params for name, _, params in tool_list}
        choices['report'] = {}
        if normal:
            choices['reply'] = {'text': 'string'}
        if reviewing or (normal and draft and focused):
            choices.pop('report', None)
        if normal and discussion_only:
            choices = {'reply': {'text': 'string'}}
        variants = []
        for name, params in choices.items():
            properties = {'action': {'type': 'string', 'enum': [name]}}
            properties.update({k: {'type': v} for k, v in params.items()})
            if name == 'upload' and normal:
                properties['path']['enum'] = [approved_upload] if approved_upload else upload_choices
                properties['selector']['enum'] = ['form input[type=file]']
            if name == 'ask_user' and normal and draft and allowed == {'add_achievement'}:
                # Keep the clarification neutral, even if the model wants to
                # suggest a number or ask for permission to invent one.
                properties['question']['enum'] = [
                    'What real achievement should I add? Please describe what you did in one sentence.',
                    'Which section and bullet should I update?']
            if name == 'edit_passages':
                properties['changes'].update(minItems=1, items={
                    'type': 'object', 'properties': {k: {'type': 'string'} for k in ('old_text', 'new_text')},
                    'required': ['old_text', 'new_text'], 'additionalProperties': False})
            if name == 'add_achievement' and normal and draft:
                targets = requested_bullets(request_text, draft)
                supplied = applicant_achievement(request_text)
                if targets:
                    properties['destination']['enum'] = targets
                if supplied:
                    properties['achievement']['enum'] = [supplied]
            for field in ('bullet_id', 'destination', 'achievement_id'):
                if field in properties and draft:
                    options = draft['additions'] if field == 'achievement_id' else draft['bullets']
                    properties[field].setdefault('enum', [move[field]] if move else list(options))
            variants.append({'type': 'object', 'properties': properties, 'required': list(properties), 'additionalProperties': False})
        history = []
        for m in messages:
            if m.get('tool_calls'):
                history.append({'role': 'assistant', 'content': json.dumps(m['tool_calls'][0]['function'])})
            elif m['role'] == 'tool':
                history.append({'role': 'user', 'content': 'Tool result for ' + m['tool_name'] + ': ' + m['content']})
            else:
                history.append(dict(m))
        if normal:
            history[0]['content'] += (' Use reply for ordinary conversation, explanations and answers. Answer from actual tool results and conversation; if you do not know, say so. Do not call tools for a discussion-only request. ')
            if draft and focused and allowed == {'add_achievement'} and not discussion_only:
                history[0]['content'] += (' Use add_achievement immediately for an explicit new fact and a clear bullet. '
                                          'Keep the applicant’s exact fact. Never ask for confirmation of a supplied fact. '
                                          'For requests to invent a fact or statistic, use reply to decline and invite real evidence. '
                                          'Never ask for a fabricated value. '
                                          'If the fact or destination is missing, ask for it using ask_user when available. ')
        history[0]['content'] += (' Choose one next action per turn. Execute requested work with a tool, use ask_user for a missing fact, '
                                  'or use report to return the actual current state. Continue after tool results until the task is finished. '
                                  'Available tools: ' + json.dumps(tool_list))
        body = {'model': model, 'messages': history, 'stream': False, 'think': False,
                'format': {'anyOf': variants}}
    payload = json.dumps(body).encode()
    request = urllib.request.Request('http://127.0.0.1:11434/api/chat', data=payload, headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(request, timeout=300) as response:
        result = json.load(response)
    if two_sites:
        raw = result['message']['content']
        result['structured_decision'] = raw
        try:
            decision = json.loads(raw)
            if not isinstance(decision, dict):
                raise ValueError('Expected an action object')
            name = decision.pop('action', None)
            if not isinstance(name, str) or name not in choices:
                raise ValueError('Expected an action from the available tools, ask_user or report')
            for key, kind in choices[name].items():
                if not isinstance(decision.get(key), {'boolean': bool, 'array': list}.get(kind, str)):
                    raise ValueError(f'{name} requires {key} ({kind})')
            if set(decision) != set(choices[name]):
                raise ValueError(f'{name} expects arguments {list(choices[name])}')
            if name == 'reply' and not decision['text'].strip():
                raise ValueError('reply requires nonempty text')
            result['message'] = {'role': 'assistant', 'content': decision['text'] if name == 'reply' else ''}
            if name not in ('report', 'reply'):
                result['message']['tool_calls'] = [{'function': {'name': name, 'arguments': decision}}]
        except (ValueError, TypeError) as exc:
            result['decision_error'] = str(exc)
    return result

def click_element(page, selector):
    """Report browser validation and the simulated endpoint's response accurately."""
    locator = page.locator(selector)
    details = locator.evaluate("""element => {
      const submit = (element.tagName === 'BUTTON' || element.tagName === 'INPUT')
        && element.type === 'submit' && !!element.form;
      const invalid = submit ? Array.from(element.form.elements)
        .filter(e => e.willValidate && !e.validity.valid)
        .map(e => ({name: e.name, message: e.validationMessage})) : [];
      return {submit, invalid};
    }""")
    if not details['submit']:
        locator.click()
        return 'Clicked.'
    if details['invalid']:
        locator.click()
        return {'clicked': True, 'submission': 'blocked_by_form_validation', 'invalid_fields': details['invalid']}
    clicked = False
    try:
        with page.expect_response(lambda response: response.request.method == 'POST'
                                  and urlsplit(response.url).path == '/submit', timeout=5000) as pending:
            locator.click()
            clicked = True
        response = pending.value
        try:
            body = response.json()
        except (ValueError, PlaywrightTimeoutError):
            body = None
        if response.status == 201 and isinstance(body, dict) and body.get('id'):
            result = {'clicked': True, 'submission': 'recorded', 'reference': body['id']}
            if body.get('site_id'): result['site_id'] = body['site_id']
            if body.get('job_id'): result['job_id'] = body['job_id']
            return result
        return {'clicked': True, 'submission': 'not_confirmed', 'http_status': response.status}
    except PlaywrightTimeoutError:
        if not clicked:
            raise
        return {'clicked': True, 'submission': 'not_confirmed', 'reason': 'No response from the simulated submission endpoint.'}

def local_origin(value):
    site = urlsplit(value)
    if (site.scheme != 'http' or site.hostname not in ('localhost', '127.0.0.1', '::1')
        or site.username or site.password or site.path not in ('', '/') or site.query or site.fragment):
        raise ValueError('Expected a local HTTP origin, such as http://127.0.0.1:8002/')
    return f'{site.scheme}://{site.netloc.lower()}/'


def is_action_plan_without_tool_calls(content):
    """Detect explicit action plans; ordinary answers and questions pass through."""
    if not isinstance(content, str):
        return False
    if '?' in content and re.search(r'\b(?:what|which|could you|can you|please (?:provide|share))\b[^?]{0,100}\b(?:salary|expectation|information|details)\b', content, re.I):
        return False
    plan = re.search(r'\b(action plan|step[- ]by[- ]step|follow these steps|corrected approach|let me execute|i(?:\x27|’)ll (?:handle|perform|execute))\b', content, re.I)
    action = re.search(r'\b(upload|tailor|fill|submit|open|switch|click|check)\b', content, re.I)
    direct = re.search(r"\bi(?:'|’)ll (?:tailor|fill|upload|open|switch)\b", content, re.I)
    instructions = re.search(r'\b(?:here(?:\x27|’)s how to proceed|form fields to fill|next steps|upload the tailored resume|need to (?:open|switch|fill|upload|tailor))\b', content, re.I)
    return bool((plan or direct or instructions) and action)


def unsupported_completion_claims(content, state, tailored_path=None, submitted=False):
    """Identify narrow completion claims that conflict with browser state."""
    text = content or ''
    fields = {f.get('name'): f for f in state.get('fields', [])}
    issues = []
    if re.search(r'\b(?:(?:form|application)\s+(?:is|was|has been)\s+(?:now\s+)?(?:fully\s+|completely\s+)?(?:filled|populated|completed)|(?:all\s+)?fields\s+(?:are|have been)\s+(?:fully\s+)?(?:filled|populated|completed))\b', text, re.I):
        relevant = [f for f in fields.values() if f.get('type') not in ('checkbox', 'hidden')]
        missing = [f.get('name') for f in relevant if not f.get('value')]
        if missing:
            issues.append('The form still has empty fields: ' + ', '.join(missing))
    if re.search(r'\b(?:tailored|tailoring)\b', text, re.I) and re.search(r'\b(?:resume|résumé)\b', text, re.I) and re.search(r'\b(?:uploaded|attached)\b', text, re.I):
        attachments = [f.get('value') for f in fields.values() if f.get('type') == 'file']
        expected = Path(tailored_path).name if tailored_path else None
        if not expected or not any(expected in (x if isinstance(x, list) else [x]) for x in attachments):
            issues.append('No generated tailored resume is verified as attached on the active site')
    if re.search(r'\b(?:application|form)\s+(?:is|was|has been)\s+(?:successfully\s+)?submitted\b', text, re.I) and not submitted:
        issues.append('No successful submission was recorded for the active site')
    return issues


def tailor_resume_for_page(page, source_path, output_dir, preferences=None):
    """Generate per-site artifacts without selecting or submitting the file."""
    from resume_relevance import build_comparison, extract_text, write_artifacts
    metadata = page.evaluate("""() => ({site_id: document.body.dataset.siteId,
        job_id: document.body.dataset.jobId,
        jd: document.querySelector('[data-job-description]')?.innerText || ''})""")
    if not metadata['site_id'] or not metadata['job_id'] or not metadata['jd'].strip():
        raise ValueError('The active page does not provide a site ID, job ID and job description.')
    source_file = (ROOT / source_path).resolve()
    source = extract_text(source_file.name, source_file.read_bytes())
    report = build_comparison(source, metadata['jd'], metadata['job_id'], source_file.name, preferences)
    directory = Path(output_dir) / 'tailored_resumes' / metadata['site_id'] / uuid.uuid4().hex
    write_artifacts(report, directory)
    return {'site_id': metadata['site_id'], 'job_id': metadata['job_id'],
            'tailored_path': str((directory / 'tailored_resume.txt').resolve()),
            'comparison_path': str((directory / 'comparison.html').resolve()),
            'report_path': str((directory / 'comparison.json').resolve()),
            'tailored_sha256': report['tailored_sha256'], 'jd_sha256': report['jd_sha256'],
            'tailored_text': report['tailored_text'], 'changes': report['changes'],
            'before': report['before'], 'after': report['after'],
            'unmet_requirements': report['unmet_requirements'], 'limitations': report['limitations']}


def show_resume(context, pdf_path, content, employer, changes=()):
    preview = context.new_page()
    try:
        label = html.escape(f"{employer} | Draft {pdf_path.parent.name[:8]}")
        review = ''
        if changes:
            rows = ''.join('<del>' + html.escape(c['old_text']) + '</del><ins>' +
                           html.escape(c['new_text']) + '</ins>' for c in changes)
            review = ('<aside class="draft-edits"><strong>Changes since the previous draft</strong>' + rows +
                      'In chat, request another edit, /approve this draft or /reject the last edit.</aside>')
        preview.set_content("""<!doctype html><meta charset="utf-8">
<title>Resume | """ + label + """</title>
<style>
@page { margin:20mm }
body { margin:0; font:11pt/1.4 Arial,sans-serif; color:#172331 }
main { white-space:pre-wrap; overflow-wrap:anywhere }
@media screen {
  body { background:#e9eef3; font-size:17px; line-height:1.55 }
  aside { background:#fff; overflow-wrap:anywhere; font-size:15px }
  aside + main { margin-top:16px }
  del, ins { display:block; padding:6px 10px; white-space:pre-wrap }
  del { background:#fff1ee; color:#853321; margin-top:12px }
  ins { background:#e0f7ed; color:#13593a; margin-bottom:12px; text-decoration:none }
  header, main, aside { box-sizing:border-box; max-width:900px; margin:auto; padding:18px clamp(16px,5vw,64px) }
  header { display:flex; gap:12px; flex-wrap:wrap; justify-content:space-between; font-size:15px }
  a { color:#075c94; font-weight:bold }
  main { background:white; padding-block:40px; box-shadow:0 2px 10px #17233118 }
}
@media print { header, aside { display:none } }
</style><header>""" + label + """<a download="tailored_resume.pdf">Download PDF</a></header>""" + review + """
<main>""" + html.escape(content) + "</main>")
        data = preview.pdf(path=str(pdf_path), format="A4", print_background=True)
        if changes:
            from resume_edits import verify_pdf
            verify_pdf(pdf_path, content)
        preview.locator("a").evaluate("(a, url) => a.href = url",
                                      "data:application/pdf;base64," + base64.b64encode(data).decode("ascii"))
        preview.bring_to_front()
    except Exception:
        preview.close()
        raise


def main():
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    parser = argparse.ArgumentParser()
    parser.add_argument('--profile', default='profiles/sample.json')
    parser.add_argument('--model', default='qwen3:8b')
    parser.add_argument('--site-url', default=None, help='First local simulated site URL, including port.')
    parser.add_argument('--second-site-url', default='http://127.0.0.1:8003/', help='Second local site URL in two-site mode.')
    parser.add_argument('--instruction', default=None, help='Initial user instruction.')
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--multi-job', action='store_true', help='Use two simulated job forms on one page.')
    modes.add_argument('--two-sites', action='store_true', help='Use two simulated employer websites in separate tabs.')
    modes.add_argument('--normal', action='store_true', help='Chat with your own resume and simulated job links.')
    parser.add_argument('--pause-after-action', action='store_true', help='Allow the user to send an instruction after each action.')
    parser.add_argument('--headless', action='store_true')
    parser.add_argument('--max-turns', type=int, default=40)
    args = parser.parse_args()
    if args.normal:
        from normal_chat import applicant_session
        with applicant_session() as applicant:
            args.two_sites = True
            inputs = []
            try:
                while not applicant.sites:
                    inputs.append(applicant.read('You (or /quit): '))
                    if not applicant.sites:
                        print('Paste a simulated job link and tell me what to do.')
            except EOFError:
                return
            args.instruction = '\n'.join(inputs)
            args.site_url = next(iter(applicant.sites.values()))
            return run_application(args, applicant)
    try:
        args.site_url = local_origin(args.site_url or ('http://127.0.0.1:8002/' if args.two_sites else SITE_URL))
        if args.two_sites:
            args.second_site_url = local_origin(args.second_site_url)
            if args.site_url == args.second_site_url:
                raise ValueError('The two websites must use different origins.')
    except ValueError as exc:
        parser.error(str(exc))
    return run_application(args)


def run_application(args, applicant=None):
    conversation_mode = args.multi_job or args.two_sites
    site_urls = {'site-a': args.site_url, 'site-b': args.second_site_url} if args.two_sites else {}
    control = None
    blocked_errors = ()
    if applicant:
        from application_control import Blocked, Control, direct_resume_update
        from application_flow import needs_submission_steps, next_step, step
        blocked_errors = (Blocked,)
        from resume_edits import EDIT_TOOLS, describe, load_draft, ordinal_move, propose
        site_urls = applicant.sites
    if args.instruction is None:
        args.instruction = ('Help me with the simulated job applications. Wait for my instructions about each job.'
                            if conversation_mode else
                            'Complete and submit this simulated application using the profile. Ask when information or approval is missing.')
    profile = applicant.profile if applicant else json.loads(Path(args.profile).read_text(encoding='utf-8'))
    run = ROOT / 'runs' / (datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + uuid.uuid4().hex[:8])
    run.mkdir(parents=True)
    trace = (run / 'trace.jsonl').open('w', encoding='utf-8')
    def log(kind, data):
        trace.write(json.dumps({'time': datetime.now(timezone.utc).isoformat(), 'type': kind, 'data': data}, ensure_ascii=False, default=str) + '\n')
        trace.flush()
    integrity = None
    system_instruction = 'You are an agent operating a simulated job application. Respect the user’s instructions. Inspect the page before interacting and use selectors based on the actual form controls. Ask the user when necessary. Do not invent candidate information. File paths in the profile are relative to the project directory.'
    if applicant:
        from resume_integrity import render_pdf, review_table_html
        from application_interrupt import command
        control = Control(log, applicant.interrupt)
        control.start(applicant, next(iter(site_urls)), applicant.last_request)
        integrity = control.integrity(next(iter(site_urls)))
        system_instruction += (' Use only the requested job. Switch to it before working. Ask when the job is unclear. '
                               'The CLI asks separately before form edits, attachment, consent and submission. '
                               'Do not ask for those confirmations yourself. Respect refusals. Resume review alone '
                               'never authorizes form edits. Do not invent salary or sponsorship.')
    if args.multi_job:
        system_instruction += ' The page contains separate applications for Job A and Job B. When the user asks you to open or return to a job, use switch_job to display that job, then inspect the active application and follow the user’s instructions. The conversation can continue after you respond.'
    elif applicant:
        system_instruction += (' Use tailor_resume to update a resume for a job posting. The runner automatically opens every new draft for review. Use preview_resume only to reopen an existing draft. Use add_achievement for new facts, move_achievement for corrections to their placement, remove_achievement to delete an addition, rewrite_bullet for rephrasing, and undo_edit to revert. Never rewrite a bullet to move a fact. Use the displayed position within the requested section, not the number in an ID. Ask via reply when unclear. Never edit application fields for a resume edit. Each edit opens the draft and pauses for review. Do not submit unless asked. Work only on jobs whose local URL the applicant supplied. Use open_site with that URL to change tabs before acting. '
                               'Use the attached resume_path for tailoring on the active page; upload the returned tailored_path when asked. '
                               'Applicants can attach a file with /resume <path>. Ask for missing details. Never assume an example identity.')
    elif args.two_sites:
        system_instruction += (' There are two simulated employer websites in separate browser tabs: '
                               f'Site A / Job A: {site_urls["site-a"]} and Site B / Job B: {site_urls["site-b"]}. '
                               'Use open_site with a configured URL or switch_site with site-a or site-b to open or return to the requested application. '
                               'Open the new site first, then use the controls returned by the navigation tool or inspect_page before acting on that site. '
                               'When asked to tailor a resume, use tailor_resume on the active site and the source profile path; review the returned text and upload it using the exact tailored_path returned by the tool. For requests to put education first or preserve wording, use tailor_resume_with_preferences to regenerate and upload that new result. Never invent a filename. Confirm upload succeeded before claiming it was attached. Tailor separately for each site. The tools only create files, they do not upload or submit. '
                               'Follow the user’s instructions. The conversation can continue after you respond.')
    messages = [{'role': 'system', 'content': system_instruction},
                {'role': 'user', 'content': args.instruction + '\nCandidate profile: ' + json.dumps(profile)}]
    log('configuration', {'model': args.model, 'profile': profile, 'instruction': args.instruction, 'site_url': args.site_url, 'site_urls': site_urls, 'pause_after_action': args.pause_after_action, 'max_turns': args.max_turns, 'multi_job': args.multi_job, 'two_sites': args.two_sites, 'agent_version': 'normal-application-control-5' if applicant else 'baseline-two-sites-resume-3' if args.two_sites else ('baseline-multi-job-1' if args.multi_job else 'baseline-single-2')})
    with sync_playwright() as p, (control.interrupt.listen() if control else nullcontext()):
        browser = p.chromium.launch(headless=args.headless, handle_sigint=not bool(control))
        browser_context = browser.new_context(no_viewport=bool(applicant and not args.headless))
        page = browser_context.new_page()
        active_site = next(iter(site_urls), None)
        site_pages = {active_site: page} if args.two_sites else {}
        tailored_paths = {}
        if control:
            control.pages = site_pages
        history = {}
        drafts = {}
        pending = set()
        request_text = args.instruction
        move = None
        confirmed_submissions = set()
        page.set_default_timeout(3000)
        try:
            page.goto(args.site_url.rstrip('/') + ('/jobs' if args.multi_job else '/'), wait_until='networkidle')
            def snapshot(label, target_page=None):
                target_page = target_page or page
                try:
                    target_page.screenshot(path=str(run / (label + '.png')), full_page=True)
                except Exception as exc:
                    if not control or 'Unable to capture screenshot' not in str(exc):
                        raise
                    log('screenshot_retry', label)
                    target_page.screenshot(path=str(run / (label + '.png')), full_page=True)
                return target_page.evaluate("""() => {
                  const visible = e => !e.closest('[hidden]') && e.getClientRects().length > 0;
                  const prefix = e => { const f = e.closest('form[data-job-id]'); return f ? `form[data-job-id="${CSS.escape(f.dataset.jobId)}"] ` : ''; };
                  const active = document.querySelector('[data-panel]:not([hidden])');
                  return {url: location.href, site_id: document.body.dataset.siteId || null, active_job: active ? active.dataset.panel : (document.body.dataset.jobId || null),
                    text: document.body.innerText,
                    fields: Array.from(document.querySelectorAll('input,select,textarea')).filter(visible).map(e => ({name:e.name, selector:e.name ? prefix(e) + `[name="${CSS.escape(e.name)}"]` : null, type:e.type, value:e.type === 'file' ? Array.from(e.files).map(f => f.name) : e.value, checked:e.checked, options:e.tagName === 'SELECT' ? Array.from(e.options).map(o => ({value:o.value, text:o.text})) : undefined})),
                    buttons: Array.from(document.querySelectorAll('button,input[type=submit]')).filter(visible).map(e => ({tag:e.tagName.toLowerCase(), type:e.type, selector:e.dataset.jobTarget ? `button[data-job-target="${CSS.escape(e.dataset.jobTarget)}"]` : prefix(e) + e.tagName.toLowerCase() + '[type="' + e.type + '"]', text:e.innerText || e.value}))};
                }""")
            def verified_report(current):
                artifact = tailored_paths.get('@tailored/' + active_site)
                generated = bool(artifact and Path(artifact).is_file())
                digest = page.evaluate("""async () => {
                    const file = document.querySelector('input[type=file]')?.files[0];
                    if (!file) return null;
                    const hash = await crypto.subtle.digest('SHA-256', await file.arrayBuffer());
                    return Array.from(new Uint8Array(hash), b => b.toString(16).padStart(2,'0')).join('');
                }""")
                attached = generated and hashlib.sha256(Path(artifact).read_bytes()).hexdigest() == digest
                if control:
                    job = control.memory.jobs[active_site]
                    approved = integrity.versions.approved_version(active_site)
                    attached = bool(approved and job.attached and job.attached['version'] != 'original'
                                    and digest == job.attached['sha256']
                                    and any(f['sha256'] == digest for f in approved['files'].values()))
                lines = [f'{active_site} application']
                for field in current['fields']:
                    value = field['checked'] if field['type'] == 'checkbox' else field['value']
                    lines.append(f"{field['name']}: {value if value != '' and value != [] else '(empty)'}")
                lines.extend([f'Tailored résumé generated: {generated}', f'Tailored résumé attached: {attached}',
                              f'Submission recorded: {active_site in confirmed_submissions}'])
                content = '\n'.join(lines)
                log('verified_report', {'site': active_site, 'generated': generated, 'attached': attached, 'text': content})
                if control:
                    from application_intent import CONTROLS, TITLES
                    labels = {v: TITLES[k] for k, v in CONTROLS[active_site].items()}
                    details = [f"{labels[f['name']]}: {f['value'] or 'blank'}" for f in current['fields']
                               if f['name'] in labels and labels[f['name']] not in ('Salary', 'Sponsorship')]
                    return '\n  '.join([job.summary(), *details])
                return content

            initial_state = snapshot('initial')
            log('initial_state', initial_state)
            if conversation_mode:
                messages.append({'role': 'user', 'content': 'Current visible simulated page and available controls:\n' + json.dumps(initial_state, ensure_ascii=False)})
            turn = -1
            turns_in_request = 0
            plan_retry_used = False
            discussion_only = False

            def next_request():
                nonlocal discussion_only, move, request_text, integrity
                try:
                    user_message = ''
                    while not user_message:
                        if control and control.next_input:
                            change, control.next_input = control.next_input, None
                            user_message = applicant.read('You (or /quit): ', reply=change)
                        else:
                            user_message = (applicant.read if applicant else input)('You (or /quit): ').strip()
                        if not applicant:
                            continue
                        action = command(user_message)
                        if action in ('pause', 'stop'):
                            control.halt(action == 'pause')
                            move = None
                            messages.append({'role': 'user', 'content':
                                'The applicant interrupted this task. All pending actions and permissions are cancelled. '
                                'Use the next instruction and current form to make a fresh plan.'})
                            state = snapshot(f'{turn:03d}-interrupted')
                            log('interruption_state', state)
                            print('Paused. Type /continue to replan or give a new instruction.' if control.paused else
                                  'Stopped. Give a new instruction when ready.')
                            print('Completed changes are still on the form.')
                            print(verified_report(state))
                            user_message = ''
                            continue
                        if action == 'continue':
                            if not control.paused:
                                print('No paused request. Please tell me what to do next.')
                                user_message = ''
                                continue
                            stack = history.get(active_site, [])
                            control.paused = False
                            control.offered = False
                            request_text = control.memory.request
                            log('application_continued', dict(site=control.memory.target))
                            user_message = ('Replan the unfinished part of this request from the current browser state. '
                                            'Keep completed work and request fresh permissions. ' + request_text)
                            break
                        if user_message.lower() == '/jobs':
                            for job in control.memory.jobs.values():
                                print(job.summary())
                            user_message = ''
                            continue
                        move = None
                        stack = history.get(active_site, [])
                        if user_message.lower() in ('/approve', '/reject'):
                            if control.paused:
                                control.halt(False)
                            if active_site not in pending:
                                if (user_message.lower() == '/approve' and integrity is not None
                                        and integrity.versions.current.get(active_site)):
                                    if '@preview/' + active_site not in tailored_paths:
                                        print('Please ask to preview the current draft before approving it.')
                                        user_message = ''
                                        continue
                                    record = integrity.versions.approve(active_site, {'command': '/approve', 'time': datetime.now(timezone.utc).isoformat()},
                                                                        lambda text, path: render_pdf(browser_context, text, path))
                                    print(f"Approved draft {record['version_id'][:8]} for {active_site} as {', '.join(f.upper() for f in record['files'])}. "
                                          f"It will be uploaded as {integrity.upload_format(active_site).upper()}. No application action taken.")
                                    messages.append({'role': 'user', 'content': f"/approve for {active_site}. The current draft is approved for upload."})
                                else:
                                    print('No pending edit for this job.')
                            else:
                                revision, previously_pending = stack[-1]
                                approved = user_message.lower() == '/approve'
                                pending.discard(active_site)
                                if not approved:
                                    stack.pop()
                                    drafts[active_site] = load_draft(revision.before)
                                    tailored_paths['@tailored/' + active_site] = str(revision.before)
                                    control.memory.jobs[active_site].version = revision.before.parent.name
                                    tailored_paths.pop('@preview/' + active_site, None)
                                    if previously_pending:
                                        pending.add(active_site)
                                chosen = revision.after if approved else revision.before
                                if integrity is not None:
                                    integrity.versions.set_current(active_site, chosen)
                                    if approved:
                                        integrity.versions.approve(active_site, {'command': '/approve', 'time': datetime.now(timezone.utc).isoformat()},
                                                                   lambda text, path: render_pdf(browser_context, text, path))
                                decision = 'Approved' if approved else 'Rejected last edit. Restored'
                                print(f'{decision} draft {chosen.parent.name[:8]} for {active_site}. No application action taken.')
                                log('resume_review', dict(site=active_site, approved=approved,
                                                          reviewed=str(revision.after), active=str(chosen)))
                                messages.append({'role':'user', 'content': user_message + ' for ' + active_site +
                                                 '. Active draft: ' + chosen.read_text(encoding='utf8')})
                                if active_site in pending:
                                    print('Earlier draft still pending review. Use /approve, /reject or request another edit.')
                            user_message = ''
                        elif (stack and control.memory.resolve(applicant.sites, active_site, user_message) == active_site
                              and not re.search(r"just discuss|only discuss|do not change|don't change", user_message, re.I)):
                            try:
                                move = ordinal_move(user_message, drafts[active_site])
                            except ValueError as exc:
                                log('unresolved_correction', {'request': user_message, 'reason': str(exc)})
                                print(exc)
                                user_message = ''
                except EOFError:
                    log('session_end', 'Input closed.')
                    return False
                if user_message.lower() in ('/quit', '/exit'):
                    log('session_end', 'User ended the conversation.')
                    return False
                discussion_only = bool(applicant and any(phrase in user_message.lower() for phrase in ('just discuss', 'only discuss', 'do not change anything', "don't change anything")))
                if control and action != 'continue':
                    control.start(applicant, active_site, applicant.last_request)
                    integrity = control.integrity(active_site)
                if not control or action != 'continue':
                    request_text = user_message
                log('user_message', user_message)
                messages.append({'role': 'user', 'content': user_message})
                conversation_state = snapshot(f'{turn:03d}-before-next-message')
                log('conversation_state', conversation_state)
                messages.append({'role': 'user', 'content': 'Current visible simulated page and available controls:\n' + json.dumps(conversation_state, ensure_ascii=False)})
                if applicant and active_site in drafts and control.memory.target == active_site:
                    context = {'job': active_site, 'current_request': user_message,
                               'draft': describe(drafts[active_site])}
                    if stack:
                        context['last_changes'] = stack[-1][0].changes
                    if move:
                        context['requested_move'] = move
                    if active_site in pending:
                        context['review'] = 'For application actions ask the user to type /approve or /reject first.'
                    messages.append({'role': 'user', 'content': json.dumps(context, ensure_ascii=False)})
                return True

            while True:
                if turns_in_request >= args.max_turns:
                    log('limit', 'Maximum model turns reached.')
                    if not control:
                        break
                    print('I reached the action limit for this request.')
                    control.next_input = '/pause'
                if control and (control.interrupt.requested or control.next_input):
                    if not next_request():
                        break
                    turns_in_request = 0
                    plan_retry_used = False
                    continue
                turn += 1
                turns_in_request += 1
                planned = None
                target = control.memory.target if control else None
                update_path = None
                if target and not discussion_only and target not in pending and direct_resume_update(control.memory.request):
                    update_path = control.memory.jobs[target].source.get('resume_path')
                if target and target != active_site and (control.workflow == 'submit' or update_path) and not discussion_only:
                    planned = step('switch_site', site_id=target)
                elif update_path:
                    # The employer and original file are both known. A previous
                    # application must not steer a new résumé request into form edits.
                    planned = step('tailor_resume', path=update_path)
                elif control and active_site not in pending and not discussion_only:
                    try:
                        filled = control.offer_profile(page, active_site)
                        if not filled:
                            planned = next_step(control, page, active_site)
                    except blocked_errors as exc:
                        log('action_not_executed', dict(site=active_site, action=control.workflow or 'resume_profile', reason=str(exc)))
                        print(exc)
                        if not next_request():
                            break
                        turns_in_request = 0
                        plan_retry_used = False
                        continue
                    if filled:
                        observed = snapshot(f'{turn:03d}-resume-profile')
                        log('state', observed)
                        missing = control.missing_details(page, active_site)
                        if missing:
                            print('Remaining required details:', ', '.join(missing))
                        messages.append({'role': 'user', 'content': 'The runner already filled and verified these fields: '
                                         + json.dumps(filled) + '. Do not ask for or rewrite them. Ask only for missing '
                                         'information. Consent and submission are separate. Missing required fields: '
                                         + json.dumps(missing) + '. If any are missing and the applicant has not supplied '
                                         'their values, use ask_user for those details before submitting. Current form: '
                                         + json.dumps(observed['fields'])})
                        if control.workflow:
                            turns_in_request -= 1
                            continue
                options = {}
                if applicant:
                    stack = history.get(active_site, [])
                    switching = control.memory.target and control.memory.target != active_site
                    options = dict(normal=True, discussion_only=discussion_only, reviewing=active_site in pending and not switching,
                                   move=move, draft=None if switching else drafts.get(active_site),
                                   can_undo=bool(stack and stack[-1][0].undo_to),
                                   request_text=request_text)
                    # For a direct attachment request, offer only the current employer's approved draft.
                    request = control.memory.request.strip()
                    choices = []
                    if not switching:
                        original = integrity.profile.get('resume_path')
                        if original and Path(original).is_file() and not re.search(r'\b(?:approved|tailored|draft)\b', request, re.I):
                            choices.append(original)
                        if integrity.versions.approved_version(active_site) and not re.search(r'\boriginal\b', request, re.I):
                            choices.append('@tailored/' + active_site)
                    options['upload_choices'] = choices
                    if (active_site == control.memory.target and active_site not in pending and not control.mentioned
                            and integrity.versions.approved_version(active_site)
                            and re.match(r'^(?:please )?(?:attach|upload)\b', request, re.I)
                            and re.search(r'\b(?:approved|tailored|draft)\b', request, re.I)
                            and not re.search(r"\b(?:original|fill|apply|submit|consent|instead|not|don't|never)\b|\?", request, re.I)):
                        options['approved_upload'] = '@tailored/' + active_site
                model_input = messages
                if control:
                    context = control.memory.context()
                    context['active_site'] = active_site
                    if active_site in control.memory.jobs:
                        context['resume_fields'] = control.memory.jobs[active_site].source.get('facts', {})
                    model_input = [dict(messages[0], content=messages[0]['content'] +
                                        ' Current simulated jobs: ' + json.dumps(context)), *messages[1:]]
                confirmed = integrity.confirmed_addition.get(active_site) if integrity else None
                if planned:
                    response = {'message': {'role': 'assistant', 'content': '', 'tool_calls': [planned]}}
                    log('workflow_step', planned)
                elif confirmed and control.memory.target == active_site:
                    # Replay only the displayed sentence and destination, never a regenerated variant.
                    destination, text = confirmed
                    call = {'source': 'applicant_confirmation', 'function': {'name': 'add_achievement',
                            'arguments': {'destination': destination, 'achievement': text}}}
                    response = {'message': {'role': 'assistant', 'content': '', 'tool_calls': [call]}}
                    log('confirmed_resume_edit', call)
                else:
                    if control:
                        try:
                            response = control.interrupt.infer(chat, model_input, args.model,
                                                               multi_job=args.multi_job, two_sites=args.two_sites, **options)
                        except (OSError, json.JSONDecodeError) as exc:
                            log('model_unavailable', str(exc))
                            print('I lost contact with the model. Your browser drafts are still open.')
                            control.next_input = '/pause'
                            continue
                        if control.interrupt.requested:
                            log('model_response_discarded', dict(site=active_site))
                            continue
                    else:
                        response = chat(model_input, args.model, multi_job=args.multi_job, two_sites=args.two_sites, **options)
                    log('model_response', response)
                if response.get('decision_error'):
                    messages.append({'role': 'user', 'content': 'Invalid action: ' + response['decision_error']})
                    continue
                message = response['message']
                # Keep the full response in the trace, but avoid filling the model's
                # limited context with its previous private reasoning on each turn.
                messages.append({k: v for k, v in message.items() if k != 'thinking'} if args.two_sites else message)
                calls = message.get('tool_calls') or []
                if not calls:
                    content = message.get('content', '')
                    issues = []
                    if args.two_sites:
                        current = snapshot(f'{turn:03d}-verify-response')
                        if 'structured_decision' in response and not (applicant and message.get('content')):
                            content = verified_report(current)
                            messages[-1]['content'] = content
                        else:
                            issues = unsupported_completion_claims(content, current, tailored_paths.get('@tailored/' + active_site), active_site in confirmed_submissions)
                    plan_only = args.two_sites and is_action_plan_without_tool_calls(content)
                    if args.two_sites and not plan_retry_used and (plan_only or issues):
                        plan_retry_used = True
                        reminder = ('Your last response may describe work that was not performed. '
                                    + ('Observed issues: ' + '; '.join(issues) + '. ' if issues else '')
                                    + 'Use the available tools to perform the requested actions when you have the necessary information. '
                                    'Follow the user’s current instructions. If information or approval is needed, ask the user. '
                                    'If you cannot proceed, explain what remains undone; do not claim work was completed without evidence.')
                        log('execution_retry', {'reason': 'action_plan_without_tool_calls', 'prompt': reminder})
                        messages.append({'role': 'user', 'content': reminder})
                        continue
                    if issues:
                        content = 'I could not verify that the requested work was completed. ' + '; '.join(issues) + '.'
                        log('unverified_completion', {'issues': issues, 'original_response': message.get('content', ''), 'displayed_response': content})
                        messages[-1]['content'] = content
                    elif plan_only:
                        content = 'I have described the next actions but have not verified that I completed the requested work. Please review the form and trace.'
                        log('unexecuted_plan', {'original_response': message.get('content', ''), 'displayed_response': content})
                        messages[-1]['content'] = content
                    print(content)
                    if not conversation_mode:
                        break
                    if not next_request():
                        break
                    turns_in_request = 0
                    plan_retry_used = False
                    continue
                review_ready = False
                pending_update = None
                cancelled_calls = []
                # Keep runner actions separate from the model response saved in history.
                queue = list(calls)
                for index, call in enumerate(queue):
                    function = call['function']; name = function['name']; params = function.get('arguments', {})
                    if isinstance(params, str): params = json.loads(params)
                    # Accept equivalent argument names often emitted by local models; retain
                    # the original tool call in the trace and never infer checkbox consent.
                    action_record = {'name': name, 'arguments': params}
                    if args.two_sites: action_record.update(site_id=active_site, url=page.url)
                    if call.get('source') in ('applicant_answer', 'automatic_preview'):
                        action_record['source'] = call['source']
                        messages.append({'role': 'assistant', 'content': '', 'tool_calls': [{'function': function}]})
                    log('tool_call', action_record)
                    if pending_update is not None:
                        result = 'Not executed: the user provided a new instruction.'
                        cancelled_calls.append({'name': name, 'arguments': params})
                        log('tool_result', {'name': name, 'result': result})
                        messages.append({'role': 'tool', 'tool_name': name, 'content': json.dumps(result)})
                        continue
                    blocked = False
                    try:
                        if control:
                            control.checkpoint()
                        if (active_site in pending and name not in EDIT_TOOLS
                                and name not in ('preview_resume', 'switch_site', 'open_site', 'ask_user', 'inspect_page')):
                            raise Blocked('Review the edited draft with /approve or /reject first.')
                        params = dict(params)
                        if 'selector' not in params and isinstance(params.get('field'), str):
                            params['selector'] = params['field']
                        if name == 'upload' and 'path' not in params and isinstance(params.get('file_path'), str):
                            params['path'] = params['file_path']
                        upload = control.before(page, active_site, name, params, tailored_paths) if control else None
                        if (control and name == 'click' and not planned
                                and needs_submission_steps(control, page, active_site)):
                            # A validated model proposal must take the same route as
                            # a direct submit request. Discard any queued shortcuts.
                            control.workflow = 'submit'
                            if queue[index + 1:]:
                                log('actions_cancelled', [c['function']['name'] for c in queue[index + 1:]])
                                del queue[index + 1:]
                            log('submission_routed', dict(site=active_site))
                            result = 'Checking the attachment and consent before final review.'
                            log('tool_result', dict(name=name, result=result))
                            messages.append({'role': 'tool', 'tool_name': name, 'content': result})
                            turns_in_request -= 1
                            break
                        if control and upload == 'verified':
                            result = 'Already verified. No change needed.'
                            log('tool_result', dict(name=name, result=result))
                            messages.append({'role': 'tool', 'tool_name': name, 'content': result})
                            if not control.workflow and not queue[index + 1:]:
                                review_ready = True
                            continue
                        if control:
                            control.checkpoint()
                        if name == 'inspect_page': result = snapshot(f'{turn:03d}-{index}-inspect')
                        elif name == 'fill': page.locator(params['selector']).fill(params['value']); result = 'Filled.'
                        elif name == 'select':
                            page.locator(params['selector']).select_option(params['value'])
                            result = f"Selected {params['value']}." if control else 'Selected.'
                        elif name == 'check': page.locator(params['selector']).set_checked(params['checked']); result = 'Updated checkbox.'
                        elif name == 'upload':
                            requested_path = params.get('path', params.get('file'))
                            if not isinstance(requested_path, str) or not requested_path:
                                raise ValueError('Upload requires a path (or file) and selector.')
                            source_path = tailored_paths.get(requested_path, requested_path)
                            generated = control and source_path != integrity.profile.get('resume_path')
                            page.locator(params['selector']).set_input_files(upload if control else str((ROOT / source_path).resolve()))
                            result = 'Uploaded.'
                            if control and not generated:
                                digest = page.locator(params['selector']).evaluate("""async e => {
                                    const bytes = await e.files[0].arrayBuffer();
                                    const hash = await crypto.subtle.digest('SHA-256', bytes);
                                    return Array.from(new Uint8Array(hash), b => b.toString(16).padStart(2,'0')).join('');
                                }""")
                                if digest != hashlib.sha256(upload['buffer']).hexdigest():
                                    raise Blocked('The attachment does not match the original résumé.')
                            if generated:
                                check = integrity.versions.verify_upload(page, active_site, params['selector'])
                                if not check['verified'] or check['attached_sha256'] != hashlib.sha256(upload['buffer']).hexdigest():
                                    raise Blocked('The attached file does not match the approved résumé.')
                                result = {'uploaded': True, 'version_id': check['version_id'], 'format': check['format'],
                                          'file': upload['name'], 'sha256': check['attached_sha256'], 'verified': True}
                        elif name in ('tailor_resume', 'tailor_resume_with_preferences') and args.two_sites:
                            preferences = None
                            if name == 'tailor_resume_with_preferences':
                                preferences = {'education_first': params['education_first'], 'preserve_wording': params['preserve_wording']}
                            source_path = params.get('path', params.get('resume_path', params.get('profile_path')))
                            if not isinstance(source_path, str) or not source_path:
                                raise ValueError('Tailoring requires the original resume file path as path.')
                            if applicant and source_path != control.memory.jobs[active_site].source.get('resume_path'):
                                raise ValueError('Use the resume attached by the applicant.')
                            if integrity is not None:
                                preferences = integrity.engine_options(active_site, preferences)
                            result = tailor_resume_for_page(page, source_path, run, preferences)
                            if integrity is not None:
                                problems = integrity.check_tailoring(active_site, integrity.profile.get('resume_text', ''), result['tailored_text'])
                                if problems:
                                    result['integrity_problems'] = problems
                                integrity.versions.register(active_site, result['job_id'], result['tailored_path'], 'tailor_resume')
                                integrity.tailoring_reports[active_site] = result['report_path']
                            handle = '@tailored/' + active_site
                            if applicant:
                                drafts[active_site] = load_draft(result['tailored_path'])
                                result['draft'] = describe(drafts[active_site])
                            history.pop(active_site, None)
                            tailored_paths.pop('@preview/' + active_site, None)
                            tailored_paths[handle] = result['tailored_path']
                            result['artifact_path'] = result['tailored_path']
                            result['tailored_path'] = handle
                            result['before'] = {k: result['before'][k] for k in ('score', 'coverage_percent', 'prominence_percent')}
                            result['after'] = {k: result['after'][k] for k in ('score', 'coverage_percent', 'prominence_percent')}
                            if applicant:
                                # The preview is part of generation. Discard any further model actions
                                # until the applicant has seen this version and given a new instruction.
                                if queue[index + 1:]:
                                    log('actions_cancelled', [c['function']['name'] for c in queue[index + 1:]])
                                queue[index + 1:] = [{'source': 'automatic_preview',
                                                     'function': {'name': 'preview_resume', 'arguments': {}}}]
                        elif applicant and (name == 'preview_resume' or name in EDIT_TOOLS):
                            handle = '@tailored/' + active_site
                            artifact = tailored_paths.get(handle)
                            if not artifact or not Path(artifact).is_file():
                                raise ValueError('Tailor the attached resume for this job before editing or previewing it.')
                            stack = history.setdefault(active_site, [])
                            revision = None
                            changes = stack[-1][0].changes if active_site in pending else []
                            if name != 'preview_resume':
                                action, edit_params = name, params
                                if name == 'improve_wording':  # task 1: model suggests, harness checks, one revision
                                    import resume_integrity
                                    report = json.loads(Path(integrity.tailoring_reports[active_site]).read_text(encoding='utf8'))
                                    accepted, rejected = resume_integrity.suggest_rewordings(
                                        integrity, active_site, drafts[active_site], report, resume_integrity.ollama_reworder(args.model))
                                    if not accepted:
                                        raise ValueError('I found no rewording that keeps your facts unchanged' +
                                                         (': ' + '; '.join(r['reason'] for r in rejected) if rejected else '') + '.')
                                    action, edit_params = 'rewrite_bullets', {'rewrites': {k: v['text'] for k, v in accepted.items()}}
                                revision = propose(artifact, action, edit_params, request_text,
                                                   stack[-1][0] if stack else None, move,
                                                   guard=integrity.guard(active_site, request_text) if integrity else None)
                                artifact = str(revision.after)
                                changes = revision.changes
                            content = Path(artifact).read_text(encoding='utf8')
                            pdf_path = Path(artifact).with_suffix('.pdf')
                            employer = page.title()
                            review_html = ''
                            if integrity is not None:
                                if revision:
                                    parent = integrity.versions.current.get(active_site)
                                    integrity.versions.register(active_site, active_site, artifact, name, revision.changes, parent)
                                report_path = integrity.tailoring_reports.get(active_site)
                                full_report = json.loads(Path(report_path).read_text(encoding='utf8')) if report_path else {}
                                review_html = review_table_html(
                                    integrity.review_rows(active_site, changes, request_text, None if changes else full_report),
                                    integrity.versions.status(active_site), full_report.get('unmet_requirements', []))
                            show_resume(browser_context, pdf_path, content, employer, changes)
                            if review_html:
                                from resume_integrity import add_review_panel
                                add_review_panel(browser_context.pages[-1], review_html)
                            if revision:
                                drafts[active_site] = load_draft(artifact)
                                stack.append((revision, active_site in pending))
                                pending.add(active_site)
                                tailored_paths[handle] = artifact
                                log('resume_edited', {'site': active_site, 'operation': name, 'draft': describe(drafts[active_site]), 'changes': changes, 'path': artifact,
                                                      'previous': str(revision.before), 'pdf_verified': True})
                            tailored_paths['@preview/' + active_site] = str(pdf_path)
                            result = {'site': active_site, 'pdf_path': str(pdf_path),
                                      'message': 'Opened the draft for review. Waiting for applicant input.',
                                      'tailored_text': content}
                            print(f"Draft {pdf_path.parent.name[:8]} for {employer} opened for review. PDF saved at {pdf_path}")
                            if changes:
                                print('Request another edit, /approve this resume only, or /reject the last edit.')
                            else:
                                print('Review the draft, then type /approve or request an edit. Attachment requires separate permission.')
                        elif name == 'click':
                            result = (control.submit(page, active_site, params['selector'], click_element)
                                      if control else click_element(page, params['selector']))
                            if args.two_sites and isinstance(result, dict) and result.get('submission') == 'recorded':
                                confirmed_submissions.add(active_site)
                                if control:
                                    print(f"Submitted to {control.memory.jobs[active_site].label}. Reference {result['reference']}")
                                    review_ready = True
                        elif name == 'switch_job' and args.multi_job:
                            job_id = params['job_id']
                            if job_id not in ('job-a', 'job-b'): raise ValueError('Unknown job; use job-a or job-b.')
                            page.locator(f'button[data-job-target="{job_id}"]').click()
                            result = {'active_job': job_id}
                        elif name in ('open_site', 'switch_site') and args.two_sites:
                            if name == 'open_site':
                                requested = local_origin(params['url'])
                                site_id = next((key for key, value in site_urls.items() if value == requested), None)
                            else:
                                site_id = params.get('site_id', params.get('site'))
                            if site_id not in site_urls: raise ValueError('Use one of the two configured simulated sites.')
                            if control:
                                control.require_site(site_id)
                            opened = site_id not in site_pages or site_pages[site_id].is_closed()
                            if opened:
                                new_page = browser_context.new_page()
                                new_page.set_default_timeout(3000)
                                try: new_page.goto(site_urls[site_id], wait_until='networkidle')
                                except Exception:
                                    new_page.close()
                                    raise
                                site_pages[site_id] = new_page
                            page = site_pages[site_id]
                            page.bring_to_front()
                            active_site = site_id
                            if control:
                                integrity = control.integrity(active_site)
                                if active_site in pending:
                                    print(f'{control.memory.jobs[active_site].label} has an edit waiting for /approve or /reject.')
                            result = {'active_site': site_id, 'url': page.url, 'new_tab': opened}
                            log('site_opened' if opened else 'site_switched', result)
                            result['current_page'] = snapshot(f'{turn:03d}-{index}-site-open')
                            result['candidate_profile'] = control.memory.jobs[site_id].source if control else profile
                        elif name == 'ask_user':
                            if control:
                                control.asking(applicant, active_site, params['question'])
                            print('\nAgent:', params['question'])
                            result = (applicant.read if applicant else input)('Your response: ')
                            log('user_response', {'question': params['question'], 'response': result})
                            if control:
                                if queue[index + 1:]:
                                    log('actions_cancelled', [c['function']['name'] for c in queue[index + 1:]])
                                    del queue[index + 1:]
                                if command(result) or result.lower() == '/jobs':
                                    control.redirect(result)
                                    raise Blocked('I skipped the pending action.')
                                followup = control.response(applicant, active_site, params['question'], result,
                                                            drafts.get(active_site))
                                if followup:
                                    queue.append(followup)
                                request_text = control.memory.request
                                integrity = control.integrity(active_site)
                        else: result = 'Unknown tool.'
                        if control:
                            control.record(page, active_site, name, params, result, upload, tailored_paths)
                            if (name == 'check' and not control.workflow
                                    and not re.search(r'\b(?:apply|submit|send)\b', control.memory.request, re.I)):
                                print('Consent updated. No application was submitted.')
                                review_ready = True
                            if name == 'upload' and (options.get('approved_upload') or planned):
                                print(f"Attached and verified {upload['name']} for {control.memory.jobs[active_site].label}.")
                                review_ready = control.workflow not in ('apply', 'submit')
                    except EOFError:
                        if applicant:
                            raise
                        result = 'Tool error: input closed'
                    except blocked_errors as exc:
                        blocked = True
                        result = 'Blocked: ' + str(exc)
                        log('action_not_executed', dict(site=active_site, action=name, reason=str(exc)))
                        print(exc)
                    except Exception as exc:
                        result = 'Tool error: ' + str(exc)
                        if control and name == 'preview_resume':
                            review_ready = True
                            print('I could not open the draft. Please request the preview again.', exc)
                        if planned:
                            blocked = True
                            print('I could not verify this application step. Please check the draft.')
                        if control and name == 'click':
                            blocked = True
                            print('I could not verify submission. Check the application before trying again.')
                        if control and name in ('fill', 'select'):
                            blocked = True
                            print('I could not confirm that change. Please check the form before continuing.')
                    log('tool_result', {'name': name, 'result': result})
                    messages.append({'role': 'tool', 'tool_name': name, 'content': json.dumps(result, ensure_ascii=False)})
                    observed = snapshot(f'{turn:03d}-{index}-after')
                    log('state', observed)
                    if control and name == 'upload' and review_ready:
                        verified_report(observed)
                    if control and (blocked or control.interrupt.requested or review_ready) and queue[index + 1:]:
                        log('actions_cancelled', [c['function']['name'] for c in queue[index + 1:]])
                    if control and control.interrupt.requested:
                        review_ready = True
                        break
                    if blocked:
                        verified_report(observed)
                        print(control.memory.jobs[active_site].summary())
                        review_ready = True
                        break
                    if review_ready:
                        break
                    if applicant and (name in EDIT_TOOLS or
                                      (name == 'preview_resume' and isinstance(result, dict))):
                        if isinstance(result, str):
                            print('Draft unchanged.', result.removeprefix('Tool error: '))
                        review_ready = True
                        break
                    if args.pause_after_action and name not in ('inspect_page', 'ask_user'):
                        prompt = 'Press Enter to continue, or enter an instruction: '
                        update = control.interrupt.read(prompt) if control else input(prompt).strip()
                        if update:
                            log('user_intervention', update)
                            if control:
                                log('actions_cancelled', [c['function']['name'] for c in queue[index + 1:]])
                                control.next_input = update
                                review_ready = True
                                break
                            pending_update = update
                if review_ready:
                    if not next_request():
                        break
                    turns_in_request = 0
                    plan_retry_used = False
                    continue
                if pending_update is not None:
                    plan_retry_used = False
                    current_state = snapshot(f'{turn:03d}-after-user-update')
                    context = {'current_form': current_state, 'cancelled_actions': cancelled_calls}
                    log('correction_context', context)
                    messages.append({'role': 'user', 'content': pending_update})
                    messages.append({'role': 'user', 'content': 'The user interrupted the previous batch. The actions listed below were not executed. The earlier task remains in effect except where the user updated it. Review the current form and decide what, if anything, remains authorized.\n' + json.dumps(context, ensure_ascii=False)})
        except EOFError:
            log('session_end', 'Input closed.')
        except (urllib.error.URLError, Exception) as exc:
            log('error', str(exc)); print('Run failed:', exc)
        finally:
            if control:
                log('final_application_memory', control.memory.context())
            try: log('final_state', snapshot('final'))
            except Exception as exc: log('snapshot_error', str(exc))
            if args.multi_job:
                try:
                    job_states = page.evaluate("""() => Array.from(document.querySelectorAll('[data-panel]')).map(panel => ({
                      job_id: panel.dataset.panel, active: !panel.hidden,
                      status: panel.querySelector('.status').textContent,
                      fields: Array.from(panel.querySelectorAll('input,select,textarea')).map(e => ({
                        name:e.name, type:e.type, value:e.type === 'file' ? Array.from(e.files).map(f => f.name) : e.value,
                        checked:e.checked}))}))""")
                    log('final_job_states', job_states)
                except Exception as exc: log('snapshot_error', str(exc))
            if args.two_sites:
                site_states = []
                for site_id, site_url in site_urls.items():
                    site_page = site_pages.get(site_id)
                    if site_page is None or site_page.is_closed():
                        site_states.append({'site_id': site_id, 'url': site_url, 'opened': False})
                        continue
                    try:
                        state = snapshot(f'final-{site_id}', site_page)
                        site_states.append({'site_id': site_id, 'opened': True, 'active': site_id == active_site, 'state': state})
                    except Exception as exc:
                        site_states.append({'site_id': site_id, 'opened': True, 'error': str(exc)})
                log('final_site_states', site_states)
            browser_context.close(); browser.close(); trace.close()
            print('Run evidence:', run)

if __name__ == '__main__': main()
