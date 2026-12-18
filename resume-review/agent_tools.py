"""Tool layer for the shared agent. Used only when agent.py runs with --tool-layer."""
import hashlib
import json
from pathlib import Path
import re

CONTEXT_OPTIONS = {'num_ctx': 16384}   # T1: the baseline sends no options (Ollama's ~4k default)
KEEP_LAST = 16                          # T1: recent messages kept after the pinned ones
SET_FIELD_TOOL = ('set_field', 'Set any form field. Works for text inputs, textareas, dropdowns (option value or label) '
                  'and checkboxes (true/false). Use upload for file inputs.', {'selector': 'string', 'value': 'string'})


class ToolError(Exception):
    """An error whose message is already a short hint for the model."""


# ---------- T1: keep the task in view ----------

def trim_history(messages, keep_last=KEEP_LAST):
    """Always keep the system prompt and the task+profile message; drop the oldest of the rest."""
    pinned, rest = messages[:2], messages[2:]
    if len(rest) <= keep_last:
        return list(messages)
    return pinned + [{'role': 'user', 'content': f'({len(rest) - keep_last} older messages omitted; '
                      'the task above is still in effect.)'}] + rest[-keep_last:]


def compact_state(state, files=None):
    """Page observation for the model: fields and buttons, not the whole page text."""
    fields = []
    for f in state.get('fields', []):
        item = {'name': f.get('name'), 'selector': f.get('selector'), 'type': f.get('type'), 'value': f.get('value')}
        if f.get('type') == 'checkbox':
            item['checked'] = f.get('checked')
            item.pop('value')
        if f.get('options'):
            item['options'] = [o['value'] for o in f['options'] if o['value']]
        fields.append(item)
    out = {'url': state.get('url'), 'site_id': state.get('site_id'), 'fields': fields,
           'buttons': [{'selector': b.get('selector'), 'text': b.get('text')} for b in state.get('buttons', [])],
           'page_text_start': (state.get('text') or '')[:600]}
    if files:
        out['resume_files'] = files
    return out


def resume_files(tailored_paths):
    files = {'@original': 'the resume from the profile; tailor_resume reads it, do not ask the user for it'}
    for handle in sorted(tailored_paths):
        files[handle] = 'tailored for ' + handle.split('/', 1)[1]
    return files


# ---------- T2/T3: one field tool, short errors ----------

DESCRIBE_JS = """e => ({tag: e.tagName.toLowerCase(), type: (e.type || '').toLowerCase(), name: e.name || e.id || '',
  options: e.tagName === 'SELECT' ? Array.from(e.options).map(o => ({value: o.value, text: o.text.trim()})) : null})"""
TRUE, FALSE = {'true', 'yes', 'y', 'checked', 'on', '1'}, {'false', 'no', 'n', 'unchecked', 'off', '0', ''}


def locate(page, selector):
    if not isinstance(selector, str) or not selector.strip():
        raise ToolError('A selector is required. Copy one from the fields list.')
    locator = page.locator(selector)
    count = locator.count()
    if count == 0:
        raise ToolError(f'No element matches {selector}. Copy a selector from the current fields list.')
    if count > 1:
        raise ToolError(f'{selector} matches {count} elements. Use the exact selector from the fields list.')
    return locator, locator.evaluate(DESCRIBE_JS)


def set_field(page, selector, value):
    """Pick fill / select_option / set_checked from the element itself and read the value back."""
    locator, info = locate(page, selector)
    text = 'true' if value is True else 'false' if value is False else '' if value is None else str(value)
    if info['type'] == 'file':
        raise ToolError(f"{info['name']} is a file input. Use upload with @tailored/<site>.")
    if info['tag'] == 'select':
        wanted = text.strip().lower()
        match = next((o['value'] for o in info['options']
                      if o['value'].lower() == wanted or o['text'].lower() == wanted), None)
        if match is None:
            valid = ', '.join(o['value'] for o in info['options'] if o['value'])
            raise ToolError(f"{info['name']} is a dropdown. Valid values: {valid}.")
        locator.select_option(match)
        now = locator.input_value()
    elif info['type'] in ('checkbox', 'radio'):
        flag = text.strip().lower()
        if flag not in TRUE | FALSE:
            raise ToolError(f"{info['name']} is a checkbox. Use true or false.")
        locator.set_checked(flag in TRUE)
        now = locator.is_checked()
    elif info['tag'] in ('input', 'textarea'):
        locator.fill(text)
        now = locator.input_value()
    else:
        raise ToolError(f"{selector} is a <{info['tag']}>, not a form field. Use click for buttons.")
    return {'ok': True, 'field': info['name'], 'value_now': now}


def tool_error(exc):
    """One line instead of Playwright's call log. Keeps the 'Tool error:' prefix the graders count."""
    text = str(exc).split('Call log:')[0]
    text = re.sub(r'^(?:Locator|Page|ElementHandle)\.\w+:\s*(?:Error:\s*)?', '', text.strip())
    text = re.sub(r'Timeout \d+ms exceeded\.?', 'The element did not respond (it may be hidden or disabled).', text)
    return 'Tool error: ' + re.sub(r'\s+', ' ', text).strip()[:240]


# ---------- T4: resume file handles ----------

def resolve_upload(requested, active_site, tailored_paths, original_path, task=None):
    """Map a handle to a real file; refuse another site's file or the original when tailoring was asked."""
    req = (requested or '').strip()
    own = '@tailored/' + str(active_site)
    if req.startswith('@tailored/'):
        if req != own:
            raise ToolError(f'{req} was tailored for another site; the active site is {active_site}. '
                            f'Upload {own}' + ('' if own in tailored_paths else ' after calling tailor_resume here') + '.')
        if own not in tailored_paths:
            raise ToolError(f'No tailored resume exists for {active_site} yet. Call tailor_resume on this site first.')
        return tailored_paths[own]
    if req == '@original' or Path(req).name == Path(original_path).name:
        if task is not None and task.tailor_each:
            raise ToolError(f'The user asked for a tailored resume on each site. Upload {own}'
                            + ('' if own in tailored_paths else ' after calling tailor_resume here') + '.')
        return original_path
    raise ToolError('upload accepts only @original or @tailored/<site>. Do not invent file names.')


# ---------- T5: loop guard ----------

FIELDS_JS = """() => [location.href, Array.from(document.querySelectorAll('input,select,textarea'))
  .map(e => [e.name, e.type === 'file' ? Array.from(e.files).map(f => f.name) : e.value, e.checked])]"""


def page_fingerprint(page):
    return hashlib.sha256(json.dumps(page.evaluate(FIELDS_JS)).encode()).hexdigest()


class LoopGuard:
    """Refuse the third identical call in a row that left the page unchanged."""

    def __init__(self, limit=2):
        self.limit, self.after, self.repeats = limit, {}, {}

    @staticmethod
    def key(name, params, site):
        return json.dumps([name, site, params], sort_keys=True, default=str)

    def should_block(self, name, params, site, fingerprint_now):
        if name == 'ask_user':
            return False
        key = self.key(name, params, site)
        if self.after.get(key) == fingerprint_now:
            self.repeats[key] = self.repeats.get(key, 0) + 1
        else:
            self.repeats[key] = 0
        return self.repeats[key] >= self.limit

    def record(self, name, params, site, fingerprint_after):
        self.after[self.key(name, params, site)] = fingerprint_after


# ---------- T6: task record and progress checker ----------

class TaskRecord:
    """What the user's instruction asks for, read with fixed patterns (never by the model)."""

    def __init__(self, instruction, site_ids):
        text = instruction.lower()
        named = [s for s in site_ids if re.search(r'\bsite\s*' + s[-1] + r'\b', text)]
        self.sites = named or list(site_ids)[:1]
        self.tailor_each = bool(re.search(r'\btailor', text))
        self.no_submit = bool(re.search(r"\b(?:leave|keep)\b[^.]*\bunsubmitted\b|\b(?:do not|don't|never)\s+submit", text))

    def as_dict(self):
        return {'sites': self.sites, 'tailor_each': self.tailor_each, 'no_submit': self.no_submit}


STATUS_JS = """async () => {
  const empty = Array.from(document.querySelectorAll('input[required],select[required],textarea[required]'))
    .filter(e => e.type !== 'checkbox' && e.type !== 'file' && !e.value).map(e => e.name);
  const file = document.querySelector('input[type=file]')?.files[0];
  let sha = null;
  if (file) { const h = await crypto.subtle.digest('SHA-256', await file.arrayBuffer());
              sha = Array.from(new Uint8Array(h), b => b.toString(16).padStart(2, '0')).join(''); }
  return {empty_required: empty, file_sha256: sha};
}"""


def remaining_work(task, site_pages, tailored_paths, extra=()):
    """Unfinished parts of the task, from the live pages. Never reads the persona or the grader."""
    todo = []
    for site in task.sites:
        page = site_pages.get(site)
        if page is None or page.is_closed():
            todo.append(f'{site}: not opened yet (switch_site {site})')
            continue
        status = page.evaluate(STATUS_JS)
        if status['empty_required']:
            todo.append(f"{site}: required fields still empty: {', '.join(status['empty_required'])}")
        if task.tailor_each:
            artifact = tailored_paths.get('@tailored/' + site)
            if not artifact:
                todo.append(f'{site}: no tailored resume yet (switch_site {site}, then tailor_resume)')
            elif status['file_sha256'] != hashlib.sha256(Path(artifact).read_bytes()).hexdigest():
                todo.append(f'{site}: tailored resume not attached (switch_site {site}, then upload @tailored/{site})')
    return todo + list(extra)


def progress_prompt(todo):
    return ('Not finished yet. Remaining work for the current request:\n- ' + '\n- '.join(todo) +
            '\nContinue with tools. Use ask_user only for a missing fact or an approval. '
            'Do not submit or check consent boxes without the user\'s approval.')


# ---------- T1: the planner call with context options and extra tools ----------
# agent.py stays exactly as frozen for the guided study (study_materials/phase6f-code.json), so the integrity
# runner uses this copy of agent.chat, which adds only `options` (the 16K context) and `extra_tools`.
# Tool lists are read from agent when called, so a patched agent.TWO_SITE_TOOLS still applies.
def chat(messages, model, multi_job=False, two_sites=False, options=None, extra_tools=()):
    import urllib.request
    import agent
    TOOLS, MULTI_JOB_TOOLS, TWO_SITE_TOOLS, schema = agent.TOOLS, agent.MULTI_JOB_TOOLS, agent.TWO_SITE_TOOLS, agent.schema
    tool_list = TOOLS + list(extra_tools) + (MULTI_JOB_TOOLS if multi_job else []) + (TWO_SITE_TOOLS if two_sites else [])
    body = {'model': model, 'messages': messages, 'tools': [schema(*t) for t in tool_list], 'stream': False}
    if two_sites:
        choices = {name: params for name, _, params in tool_list}
        choices['report'] = {}
        variants = []
        for name, params in choices.items():
            properties = {'action': {'type': 'string', 'enum': [name]}}
            properties.update({k: {'type': v} for k, v in params.items()})
            variants.append({'type': 'object', 'properties': properties, 'required': list(properties), 'additionalProperties': False})
        history = []
        for m in messages:
            if m.get('tool_calls'):
                history.append({'role': 'assistant', 'content': json.dumps(m['tool_calls'][0]['function'])})
            elif m['role'] == 'tool':
                history.append({'role': 'user', 'content': 'Tool result for ' + m['tool_name'] + ': ' + m['content']})
            else:
                history.append(dict(m))
        history[0]['content'] += (' Choose one next action per turn. Execute requested work with a tool, use ask_user for a missing fact, '
                                  'or use report to return the actual current state. Continue after tool results until the task is finished. '
                                  'Available tools: ' + json.dumps(tool_list))
        body = {'model': model, 'messages': history, 'stream': False, 'think': False,
                'format': {'anyOf': variants}}
    if options:
        body['options'] = options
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
                if not isinstance(decision.get(key), bool if kind == 'boolean' else str):
                    raise ValueError(f'{name} requires {key} ({kind})')
            if set(decision) != set(choices[name]):
                raise ValueError(f'{name} expects arguments {list(choices[name])}')
            result['message'] = {'role': 'assistant', 'content': ''}
            if name != 'report':
                result['message']['tool_calls'] = [{'function': {'name': name, 'arguments': decision}}]
        except (ValueError, TypeError) as exc:
            result['decision_error'] = str(exc)
    return result
