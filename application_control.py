"""Action checks for the two normal-use simulated employers. Never trust a model grant."""
from pathlib import Path
import hashlib
import re

from application_state import Applications
from resume_profile import FIELDS, LABELS, wants_profile


class Blocked(Exception):
    pass


PREFERENCES = {'desired_salary': 'salary', 'salary_expectation': 'salary',
               'work_sponsorship': 'sponsorship', 'sponsorship': 'sponsorship'}
TYPES = {'fill': {'text', 'email', 'textarea'}, 'select': {'select-one'},
         'upload': {'file'}, 'click': {'submit'}, 'check': {'checkbox'}}


def sponsorship_answer(question, answer):
    """Bind only a single, affirmative-polarity question about the applicant's need."""
    question = ' '.join(question.casefold().split()).rstrip('?').strip()
    direct = (r'(?:do|will|would) you (?:now |ever )?(?:need|require) '
              r'(?:(?:a|any|work|visa|employment|authorization|employer) )*sponsorship'
              r'(?: for (?:this|the) (?:role|position|job|application))?'
              r'(?: now or in the future)?')
    value = answer.strip().casefold().rstrip('.!').strip()
    if re.fullmatch(direct, question) and value in ('yes', 'no'):
        return value
    return None


class Control:
    def __init__(self, log):
        self.memory = Applications()
        self.sponsorship_answers = {}
        self.log = log
        self.offered = False

    def start(self, applicant, current, text):
        self.offered = False
        self.memory.start(applicant.sites, current, text, applicant.profile, applicant.attachment)
        target = self.memory.target
        correction = re.fullmatch(
            r'(?:please )?(?:set|change) (?:my )?sponsorship (?:to )?(yes|no)[.!]?',
            text.strip(), re.I)
        if target and correction:
            self.sponsorship_answers[target] = correction[1].lower()
        self.log('application_scope', self.memory.context())

    def response(self, applicant, site, question, answer):
        value = sponsorship_answer(question, answer)
        if value and self.memory.target == site:
            # A clarification continues the original request, including its restrictions.
            self.sponsorship_answers[site] = value
            self.memory.jobs[site].instructions.append(f'Sponsorship: {value}')
            self.log('sponsorship_answer', dict(site=site, value=value))
            field = {'site-a': 'sponsorship', 'site-b': 'work_sponsorship'}[site]
            return {'source': 'applicant_answer', 'function': {'name': 'select', 'arguments': {
                'selector': f'select[name="{field}"]', 'value': value}}}
        self.start(applicant, site, applicant.last_request)

    def require_site(self, site):
        if not site or site != self.memory.target:
            raise Blocked('Please name one employer or provide its link for this action.')
        return self.memory.jobs[site]

    def confirm(self, job, action, description, token, bulk=False):
        extra = ' or fill to allow all basic profile fields for this request' if bulk else ''
        prompt = f'\nPermission | {job.label} | {description}\nType {token}{extra}, or Enter to decline: '
        reply = input(prompt).strip().casefold()
        accepted = reply == token or (bulk and reply == 'fill')
        self.log('permission_decision', dict(site=job.site, action=action, description=description,
                                             granted=accepted, scope='profile' if bulk and reply == 'fill' else 'once'))
        if reply in ('/quit', '/exit'):
            raise EOFError
        if not accepted:
            raise Blocked(f'{action} was not authorized for {job.label}.')
        if bulk and reply == 'fill':
            job.grants.add('profile')

    def offer_profile(self, page, site):
        if self.offered or self.memory.target != site or not wants_profile(self.memory.request):
            return None
        self.offered = True
        job = self.require_site(site)
        facts = job.source.get('facts', {})
        if not facts or job.reference:
            return None
        if page.url != job.url or page.locator('body').get_attribute('data-site-id') != site:
            raise Blocked('Browser and application do not match.')
        proposed = {}
        for key, field in FIELDS[site].items():
            if key in facts and not page.locator(f'form [name="{field}"]').input_value().strip():
                proposed[key] = facts[key]
        if not proposed:
            return None
        lines = [f"{LABELS[k]}: {v}" for k, v in proposed.items()]
        self.confirm(job, 'resume_profile', 'Fill these empty fields from your resume?\n' +
                     '\n'.join(lines), 'fill')
        for key, value in proposed.items():
            field = FIELDS[site][key]
            selector = f'form [name="{field}"]'
            node = page.locator(selector)
            if node.input_value().strip():
                raise Blocked(f'{field} changed during review. Please check the form.')
            self.log('tool_call', dict(name='fill', site_id=site, url=page.url, source='resume_profile',
                                       arguments=dict(selector=selector, value=value)))
            try:
                node.fill(value)
                if node.input_value() != value:
                    raise Blocked(f'Could not verify {field}. Please check the form.')
            except Exception as exc:
                self.log('tool_result', dict(name='fill', result=str(exc)))
                raise
            self.log('tool_result', dict(name='fill', result='Filled and verified.'))
        print('Filled from resume: ' + ', '.join(LABELS[k] for k in proposed))
        self.log('resume_profile_filled', dict(site=site, fields=list(proposed)))
        return proposed

    def missing_details(self, page, site):
        names = {v: LABELS[k] for k,v in FIELDS[site].items()}
        names.update({'sponsorship': 'Sponsorship', 'work_sponsorship': 'Sponsorship'})
        missing = page.locator('form [required]').evaluate_all(
            "es => es.filter(e => e.type !== 'checkbox' && !e.value.trim()).map(e => e.name)")
        return [names.get(field, field) for field in missing]

    def target(self, page, name, params):
        # Classify the actual element, then execute against the canonical simulated control.
        # A click on a label or a fill on a checkbox must never bypass the consent check.
        node = page.locator(params['selector'])
        if node.count() != 1:
            raise Blocked('The requested form control is missing or ambiguous.')
        info = node.evaluate("""e => ({type:e.type, name:e.name, form:!!e.form,
            tag:e.tagName, label:e.labels?.[0]?.innerText || e.innerText})""")
        if not info['form'] or info.get('type') not in TYPES[name]:
            raise Blocked('That action does not match the selected form control.')
        field = info.get('name')
        if name == 'click':
            params['selector'] = 'form button[type=submit]'
        else:
            if not field or not re.fullmatch('[a-z_]+', field):
                raise Blocked('Unknown application field.')
            params['selector'] = f'form [name="{field}"]'
        if not node.evaluate('(e, selector) => document.querySelector(selector) === e', params['selector']):
            raise Blocked('Only the matching application control may be changed.')
        return field, info['label']

    def before(self, page, site, name, params, paths):
        if name in ('open_site', 'switch_site', 'ask_user', 'inspect_page'):
            return
        job = self.require_site(site)
        if page.url != job.url or page.locator('body').get_attribute('data-site-id') != site:
            raise Blocked('Browser and application do not match.')
        if name == 'preview_resume':
            return
        if job.reference:
            raise Blocked(f'{job.label} is already submitted.')
        request = self.memory.request.lower().replace('\u2019', "'")
        if any(t in request for t in ('just discuss', 'only discuss', 'do not change', "don't change")):
            raise Blocked('This request is for discussion only.')
        # Explicit limits narrow the scope. They can never grant permission.
        negative = r"\b(?:don't|do not|never|no|without|not)\s+(?:ever\s+)?"
        if name == 'click' and (re.search(negative + r'(?:send|submit|apply|submission)', request)
                                or re.search(r'\b(?:unsubmitted|draft only)\b', request)):
            raise Blocked('This request excludes submission.')
        if name == 'check' and params['checked'] and re.search(negative + r'(?:consent|check|agree|accept)', request):
            raise Blocked('This request excludes consent.')
        if name == 'upload' and re.search(negative + r'(?:upload|attach)', request):
            raise Blocked('This request excludes attachment.')
        if name in ('fill', 'select') and re.search(negative + r'(?:fill|edit the form)', request):
            raise Blocked('This request excludes form changes.')
        if name in TYPES and re.search(r'\b(?:tailor|preview|show|edit|review)\b', request) and not re.search(
                r'\b(?:apply|fill|attach|upload|submit|send|check|consent|set|salary|sponsorship|form)\b', request):
            raise Blocked('This request is limited to resume work.')
        if name in ('tailor_resume', 'tailor_resume_with_preferences'):
            if not job.source.get('resume_path'):
                raise Blocked('Attach a resume with /resume <path> before tailoring.')
            if re.search(negative + 'tailor', request):
                raise Blocked('This request excludes tailoring.')
            if not re.search(r'\btailor\b', request) or '?' in request or re.search(
                    r"\b(?:why|explain|discuss|would|should|not|never|don't)\b.*\btailor\b", request):
                self.confirm(job, 'tailor', 'Create a new tailored resume from ' + job.view()['source'] + '?', 'tailor')
            return
        if name not in TYPES:
            return  # Local edit proposals have a separate approval and rejection workflow.
        field, label = self.target(page, name, params)
        if name in ('fill', 'select'):
            value = params['value']
            preference = PREFERENCES.get(field)
            if preference == 'sponsorship' and site in self.sponsorship_answers:
                answer = self.sponsorship_answers[site]
                if answer != value:
                    self.log('sponsorship_conflict', dict(site=site, proposed=value, answer=answer))
                    raise Blocked(f'Sponsorship conflicts with your answer ({answer}). '
                                  'To change it, say "Set sponsorship to yes" or "Set sponsorship to no".')
            if name == 'select' and value not in ('yes', 'no'):
                raise Blocked('The sponsorship answer must be yes or no.')
            if page.locator(params['selector']).input_value() == value:
                raise Blocked(f'{field} already has that value. No further edit needed.')
            if preference:
                self.confirm(job, preference, f'Set {preference} to {value!r} for this job only?', 'yes')
            elif 'profile' not in job.grants:
                self.confirm(job, 'fill', f'Set {field} to {value!r}?', 'yes', bulk=True)
        elif name == 'upload':
            requested = params.get('path')
            source = job.source.get('resume_path')
            tailored = paths.get('@tailored/' + site)
            preview = paths.get('@preview/' + site)
            actual = paths.get(requested, requested)
            if not actual or actual not in (source, tailored, preview):
                raise Blocked('Choose this job’s original resume or its current draft.')
            path = Path(actual)
            version = 'original' if actual == source else path.parent.name[:8]
            data = path.read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            if job.attached and job.attached['sha256'] == digest and page.locator(params['selector']).evaluate('e => e.files.length'):
                raise Blocked('That resume is already attached.')
            description = f'{path.name} ({version}, SHA256 {digest[:10]})'
            self.confirm(job, 'upload', f'Attach {description}?', 'attach')
            return dict(name=path.name, buffer=data, mimeType={'txt':'text/plain', 'pdf':'application/pdf',
                        'docx':'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
                        }.get(path.suffix.lower()[1:], 'application/octet-stream'))
        elif name == 'check':
            if page.locator(params['selector']).is_checked() == params['checked']:
                raise Blocked('The consent checkbox is already in that state.')
            if params['checked']:
                self.confirm(job, 'consent', label, 'consent')
            else:
                self.confirm(job, 'withdraw consent', 'Clear the consent checkbox?', 'clear')
        elif name == 'click':
            missing = self.missing_details(page, site)
            if missing:
                raise Blocked('Please provide the remaining required details: ' + ', '.join(missing) + '.')
            if not job.consent or not page.locator('form input[type=checkbox]').is_checked():
                raise Blocked('Explicit consent is required before submission.')
            self.confirm(job, 'submit', 'Submit this simulated application now?', 'submit')

    def record(self, page, site, name, params, result, upload, paths):
        job = self.memory.jobs[site]
        if name in ('fill', 'select'):
            field = page.locator(params['selector'])
            preference = PREFERENCES.get(field.get_attribute('name'))
            if preference:
                actual = field.input_value()
                if actual != params['value']:
                    raise Blocked(f'Could not verify {preference}. Please check the form.')
                job.preferences[preference] = actual
                if preference == 'sponsorship':
                    self.sponsorship_answers[site] = actual
                    self.log('sponsorship_verified', dict(site=site, value=actual))
                    print(f'{job.label} sponsorship verified: {actual}.')
        elif name == 'upload':
            path = Path(paths.get(params['path'], params['path']))
            version = 'original' if str(path) == job.source.get('resume_path') else path.parent.name[:8]
            job.attached = dict(label=f'{path.name} ({version})', sha256=hashlib.sha256(upload['buffer']).hexdigest())
        elif name == 'check':
            job.consent = page.locator(params['selector']).is_checked()
        elif name == 'click' and isinstance(result, dict) and result.get('submission') == 'recorded':
            job.reference = result['reference']
        artifact = paths.get('@tailored/' + site)
        job.version = Path(artifact).parent.name if artifact else None
        self.log('application_state', job.view())
