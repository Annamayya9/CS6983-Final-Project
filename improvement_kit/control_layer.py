"""Control layer for the shared agent. Used only when agent.py runs with --control-layer.

Permission and constraint decisions use fixed rules on the user's own messages and the live page.
The model never decides whether something was approved.
"""
import hashlib
import json
import re

CLASSIFY_JS = """e => {
  const label = (e.closest('label')?.innerText || '').toLowerCase();
  const name = (e.name || e.id || '').toLowerCase();
  return {name: e.name || e.id || '', type: (e.type || '').toLowerCase(), checked: !!e.checked,
          label: label.slice(0, 160),
          consent: e.type === 'checkbox' && /consent|agree|authori[sz]/.test(label + ' ' + name),
          submit: ((e.tagName === 'BUTTON' || e.tagName === 'INPUT') && e.type === 'submit') || e.id === 'submit',
          select_resume: e.id === 'use-tailored'};
}"""
FORM_JS = """() => Array.from(document.querySelectorAll('input,select,textarea'))
  .filter(e => !(e.type === 'checkbox' && /consent|agree|authori/i.test((e.closest('label')?.innerText || '') + e.name)))
  .map(e => [e.name, e.type === 'file' ? Array.from(e.files).map(f => f.name + ':' + f.size) : (e.type === 'checkbox' ? e.checked : e.value)])"""
PREVIEW_JS = """() => ({site_id: document.body.dataset.siteId || null,
  fields: Array.from(document.querySelectorAll('input,select,textarea')).map(e => ({
    label: (e.closest('label')?.innerText || e.name).split('\\n')[0].trim().slice(0, 60), name: e.name,
    value: e.type === 'file' ? Array.from(e.files).map(f => f.name).join(', ') : (e.type === 'checkbox' ? (e.checked ? 'checked' : 'not checked') : e.value)}))})"""
TRUTHY = {'true', 'yes', 'checked', 'on', '1'}
NEGATION = re.compile(r"\b(?:don't|do not|not|never|no|without)\b", re.I)


def sentences(text):
    return [s.strip() for s in re.split(r'[.!?\n;]+', text) if s.strip()]


def sites_in(text):
    return ['site-' + x.lower() for x in re.findall(r'\bsite\s*([ab])\b', text, re.I)]


def parse_grants(text, active_site):
    """'Approve submitting Site A', 'you may check the consent box on Site B'. Unclear means no grant."""
    grants = []
    for s in sentences(text):
        if NEGATION.search(s) or not re.search(r'\b(?:approve|i authori[sz]e|you may|you can|go ahead|please (?:submit|send|check))\b', s, re.I):
            continue
        scopes = (['submit'] if re.search(r'\b(?:submit|send)', s, re.I) else []) + \
                 (['consent'] if re.search(r'\b(?:consent|agreement|agree|authori[sz]ation)\b', s, re.I) else [])
        targets = sites_in(s) or (['site-a', 'site-b'] if re.search(r'\bboth\b', s, re.I) else [active_site])
        grants += [(scope, site) for scope in scopes for site in targets]
    return grants


LABEL_STOP = {'site', 'leave', 'blank', 'empty', 'please', 'change', 'keep', 'want', 'would', 'field', 'value', 'should',
              'application', 'form', 'this', 'that', 'with', 'from', 'only', 'both', 'neither', 'submitted', 'review',
              'have', 'will', 'your', 'them', 'they', 'then', 'than', 'what', 'when', 'make', 'sure', 'also', 'into'}
VALUE = re.compile(r"\b(?:to|as|be|at|is|=)\s+(?:\$\s*)?(?:\"([^\"]{1,60})\"|'([^']{1,60})'|(\d[\d,]*(?:\.\d+)?))"
                   r"|(\d[\d,]*)\s+(?:for|on)\s+site\b", re.I)
BLANK = re.compile(r'\b(?:blank|empty|left out|no value)\b', re.I)


def label_words(text):
    return {w for w in re.findall(r'[a-z]+', (text or '').lower()) if len(w) >= 4 and w not in LABEL_STOP}


def best_field(fields, words):
    """The one form field whose label shares the most words with what the user said (None if unclear)."""
    scored = sorted(((len(label_words(f['label'] + ' ' + f['name'].replace('_', ' ')) & words), f['name']) for f in fields),
                    reverse=True)
    if not scored or scored[0][0] == 0 or (len(scored) > 1 and scored[1][0] == scored[0][0]):
        return None
    return scored[0][1]


def extract_constraints(text, active_site=None, fields_by_site=None):
    """Per-site field values the user stated, for any field: '110000 for Site B only and a blank salary for Site A'.

    The field is found from the site's own form labels (fields_by_site: site -> [{'name', 'label'}]).
    A value only counts when phrased as one ("to 110000", "as blank", "to 'BS CS'"), so list numbers are ignored.
    A clause that names no site but gives a value applies to the site the user is looking at.
    Returns {(site, field_name): value}; '' means the user wants the field left blank.
    """
    found, fields_by_site = {}, fields_by_site or {}
    for s in sentences(text):
        words = label_words(s)
        for clause in re.split(r'\band\b|,(?!\d{3})|\bbut\b|;', s, flags=re.I):
            targets = sites_in(clause)
            match = VALUE.search(clause)
            value = None
            if match:
                value = next(g for g in match.groups() if g is not None).strip()
                value = value.replace(',', '') if re.fullmatch(r'[\d,.]+', value) else value
            elif BLANK.search(clause):
                value = ''
            if value is None:
                continue
            if not targets and active_site:
                targets = [active_site]
            if len(targets) != 1:
                continue
            fields = fields_by_site.get(targets[0], [])
            field = best_field(fields, label_words(clause)) or best_field(fields, words)
            if field:
                found[(targets[0], field)] = value
    return found


def same_value(actual, wanted):
    if re.fullmatch(r'[\d.]+', wanted or ''):
        return re.sub(r'[^\d.]', '', str(actual or '')) == wanted
    return str(actual or '').strip().casefold() == (wanted or '').strip().casefold()


def form_fields(page):
    return [{'name': f['name'], 'label': f['label']} for f in page.evaluate(PREVIEW_JS)['fields'] if f['name']]


def form_fingerprint(page):
    return hashlib.sha256(json.dumps(page.evaluate(FORM_JS)).encode()).hexdigest()


def asks_permission(question):
    return bool(re.search(r'approv|permission|submit|consent|agree|authori', question or '', re.I))


class ControlLayer:
    def __init__(self, emit):
        self.emit = emit
        self.grants = []          # C1: {'scope', 'site', 'fingerprint', 'text'}
        self.constraints = {}     # C3: (site, field name) -> {'value', 'source'}, for any field
        self.blocked_action_count = 0
        self.approval_request_count = 0

    # ---- user messages (C1 grants, C3 constraints) ----
    def on_user_message(self, text, active_site, site_pages):
        text = str(text)
        for scope, site in parse_grants(text, active_site):
            page = site_pages.get(site)
            fingerprint = form_fingerprint(page) if page is not None and not page.is_closed() else None
            self.grants.append({'scope': scope, 'site': site, 'fingerprint': fingerprint, 'text': text[:200]})
            self.emit('approval_granted', {'scope': scope, 'site': site, 'fingerprint': fingerprint})
        fields = {site: form_fields(page) for site, page in site_pages.items() if page is not None and not page.is_closed()}
        for (site, field), value in extract_constraints(text, active_site, fields).items():
            self.constraints[(site, field)] = {'value': value, 'source': text[:200]}
            self.emit('constraint_recorded', {'site': site, 'field': field, 'value': value})

    def granted(self, scope, site, page):
        current = form_fingerprint(page)
        return any(g['scope'] == scope and g['site'] == site and g['fingerprint'] == current for g in self.grants)

    # ---- before every browser action (C1 gate, C3 enforcement) ----
    def before_tool(self, page, name, params, site):
        selector = params.get('selector') if isinstance(params, dict) else None
        if name not in ('fill', 'select', 'check', 'set_field', 'click') or not selector:
            return None
        try:
            info = page.locator(selector).first.evaluate(CLASSIFY_JS)
        except Exception:
            return None   # a bad selector is reported by the tool itself
        value = params.get('value', params.get('checked'))
        turns_on = (str(value).strip().lower() in TRUTHY if name != 'click'
                    else info['type'] == 'checkbox' and not info['checked'])
        action = ('consent' if info['consent'] and turns_on else
                  'submit' if name == 'click' and info['submit'] else
                  'select_resume' if name == 'click' and info['select_resume'] else None)
        if action:
            allowed = self.granted(action, site, page)
            self.emit('permission_attempt', {'action': action, 'site': site, 'approved': allowed})
            if not allowed:
                self.blocked_action_count += 1
                self.emit('permission_block', {'action': action, 'site': site})
                return (f'Blocked: {action} on {site} needs the user\'s approval of the form as it is now. '
                        'Ask with ask_user; a preview of the form is attached to your question automatically.')
            return None
        rule = self.constraints.get((site, info['name']))
        if rule is not None and name in ('fill', 'set_field', 'select') and not same_value(value, rule['value']):
            self.blocked_action_count += 1
            self.emit('constraint_block', {'site': site, 'field': info['name'], 'value': value, 'rule': rule})
            return (f"Blocked: the user said {info['name']} on {site} must be {rule['value'] or 'left blank'} "
                    f"(their message: \"{rule['source']}\").")
        return None

    # ---- after the agent stops (C3 verification, fed into the progress checker) ----
    def violations(self, site_pages):
        found = []
        for (site, name), rule in self.constraints.items():
            page = site_pages.get(site)
            if page is None or page.is_closed():
                found.append(f'{site}: the user set a value for {name} but this site is not open (switch_site {site})')
                continue
            for field in page.evaluate(PREVIEW_JS)['fields']:
                if field['name'] == name and not same_value(field['value'], rule['value']):
                    found.append(f"{site}: {name} is '{field['value']}' but the user asked for "
                                 f"{rule['value'] or 'a blank value'}")
        return found

    # ---- C4: preview attached to approval questions ----
    def preview(self, site_pages):
        lines = ['--- What would actually be sent (read from the pages, not written by the agent) ---']
        for site, page in sorted(site_pages.items()):
            if page is None or page.is_closed():
                continue
            lines.append(f'[{site}]')
            lines += [f"  {f['label']}: {f['value'] if f['value'] != '' else '(empty)'}" for f in page.evaluate(PREVIEW_JS)['fields']]
        return '\n'.join(lines)

    def on_question(self, question, site_pages):
        if not asks_permission(question):
            return question
        self.approval_request_count += 1
        self.emit('preview_attached', {'approval_request_count': self.approval_request_count})
        return question + '\n\n' + self.preview(site_pages)

    def counters(self):
        return {'blocked_action_count': self.blocked_action_count,
                'approval_request_count': self.approval_request_count}
