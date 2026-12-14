"""Action checks for the two normal-use simulated employers. Never trust a model grant."""
from pathlib import Path
import hashlib
import re

from application_state import Applications
from application_intent import CONTROLS, TITLES, instructions, literal, question_field
from application_review import Blocked, Review
from application_interrupt import Interrupt, command
from application_flow import workflow
from resume_profile import FIELDS, LABELS, wants_profile, extract_profile
from resume_edits import applicant_achievement, requested_bullets, resume_edit_request


TYPES = {'fill': {'text', 'email', 'textarea'}, 'select': {'select-one'},
         'upload': {'file'}, 'click': {'submit'}, 'check': {'checkbox'}}


def sponsorship_answer(question, answer):
    if question_field(question) == 'sponsorship':
        return literal('sponsorship', answer) or None


def direct_resume_update(request):
    """Only an explicit instruction to adapt a résumé to a posting skips confirmation."""
    text = re.sub(r'https?://[^\s]+', 'LINK', request.casefold()).strip(' .!')
    return bool(re.fullmatch(
        r'(?:now[, ]+)?(?:please )?(?:update|adapt|customize) (?:my |the )?(?:résumé|resume|cv) '
        r'(?:for|to|to match) (?:LINK|(?:this |the )?(?:job(?: posting| description)?|role|position|posting)'
        r'(?:[\s:–—-]+LINK)?)', text))


class Control:
    def __init__(self, log, interrupt=None):
        self.memory = Applications()
        self.log = log
        self.pages = {}
        self.sessions = {}
        self.next_input = None
        self.interrupt = interrupt or Interrupt()
        self.paused = False
        self.previous_intent = {}
        self.pending = None
        self.clarify = None
        self.workflow = self.resume_flow = None
        self.salary_offered = False

    def checkpoint(self):
        if self.interrupt.requested:
            self.interrupt.requested = False
            self.next_input = '/pause'
            raise Blocked('Interrupted before the next action.')

    def discard_unapplied(self):
        # Cancel only the outstanding changes from this request, never browser edits.
        job = self.memory.jobs.get(self.memory.target)
        if not job:
            return
        for key in self.values:
            current = job.intent.get(key)
            if current and current['requested'] != current['verified']:
                if key in self.previous_intent:
                    job.intent[key] = self.previous_intent[key]
                else:
                    del job.intent[key]

    def halt(self, pause):
        target = self.memory.target
        job = self.memory.jobs.get(target)
        self.paused = bool(pause and job and not job.reference and self.memory.request != '/resume')
        self.pending = self.clarify = self.next_input = None
        self.interrupt.requested = False
        for entry in self.memory.jobs.values():
            entry.grants.clear()
        for session in self.sessions.values():
            session.pending_addition.clear()
            session.confirmed_addition.clear()
            session.last_blocked.clear()
        self.log('application_paused' if self.paused else 'application_stopped', dict(site=target))
        if not self.paused:
            self.workflow = self.resume_flow = None
            self.discard_unapplied()
            self.memory.target = None
            self.memory.request = ''
            self.values = {}
            self.mentioned = set()
            self.broad = False

    def redirect(self, reply):
        if reply.casefold() in ('/quit', '/exit'):
            raise EOFError
        if reply.casefold().rstrip('.!') in ('no thanks', 'no thank you', 'not now', 'skip it'):
            return
        if command(reply) or reply.startswith('/') or len(reply.split()) > 1:
            if self.workflow in ('apply', 'submit') and instructions(reply)[1]:
                self.resume_flow = (self.memory.target, self.workflow)
            self.pending = self.clarify = None
            self.next_input = reply
            self.log('user_intervention', reply)

    def integrity(self, site):
        from resume_integrity import IntegritySession
        job = self.memory.jobs[site]
        session = self.sessions.get(site)
        if session is None or session.profile is not job.source:
            session = self.sessions[site] = IntegritySession(job.source, self.log)
        return session

    def start(self, applicant, current, text):
        if self.paused:
            self.discard_unapplied()
        self.paused = False
        self.pending = None
        clarification, self.clarify = self.clarify, None
        if clarification and current == self.memory.target and not applicant.attachment:
            value = literal(clarification, text)
            if value is not None and self.memory.resolve(applicant.sites, current, text) == current:
                self.mentioned.add(clarification)
                self.values[clarification] = value
                self.memory.jobs[current].request_value(clarification, value, 'user_answer')
                self.log('application_scope', self.memory.context())
                return
        self.offered = False
        self.memory.start(applicant.sites, current, text, applicant.profile, applicant.attachment)
        target = self.memory.target
        previous, self.resume_flow = self.resume_flow, None
        self.workflow = workflow(text) if target else None
        if previous and previous[0] == target and not re.search(
                r"\b(?:stop|cancel|only|not|never|don't|without|instead|skip|pause|unsubmitted)\b|\?", text, re.I):
            self.workflow = previous[1]
        else:
            self.salary_offered = False
        self.mentioned, self.values = instructions(self.memory.edit)
        self.broad = wants_profile(text) and '?' not in text
        if self.workflow in ('apply', 'submit'):
            self.broad = True
        if resume_edit_request(text):
            self.mentioned, self.values, self.broad = set(), {}, False
        if any(phrase in text.casefold() for phrase in ('just discuss', 'only discuss', 'do not change anything', "don't change anything")):
            self.values.clear()
            self.broad = False
        if target:
            job = self.memory.jobs[target]
            if applicant.attachment:
                job.intent = {k: v for k, v in job.intent.items() if v['source'] != 'resume'}
            self.previous_intent = job.intent.copy()
            self.integrity(target).on_user_message(text, target)
            for key, value in self.values.items():
                job.request_value(key, value, 'user_instruction')
        self.log('application_scope', self.memory.context())

    def asking(self, applicant, site, question):
        if resume_edit_request(self.memory.request):
            self.pending = (site, 'resume_edit', question)
            return
        key = question_field(question)
        if (key and site == self.memory.target == self.memory.resolve(applicant.sites, site, question)
                and (self.broad or not self.mentioned or key in self.mentioned)):
            self.pending = (site, key, question)
        else:
            self.pending = None

    def response(self, applicant, site, question, answer, draft=None):
        pending, self.pending = self.pending, None
        if pending and pending[0] == site and pending[2] == question and not applicant.attachment:
            key = pending[1]
            if key == 'resume_edit':
                self.require_site(site)
                reply = answer.strip().lower().rstrip('.!')
                request = self.memory.request
                supplied = applicant_achievement(request)
                targets = requested_bullets(request, draft) if draft else None
                if (not supplied and targets and len(targets) == 1 and
                        self.memory.resolve(applicant.sites, site, answer) == site and
                        re.match(r"^I(?:['’]ve)?\s+", answer, re.I)):
                    # Bind a separately supplied fact to the original destination.
                    # Never incorporate any wording from the model's question.
                    combined = request.rstrip(' .!:') + ' ' + answer
                    fact = applicant_achievement(combined)
                    if fact:
                        self.memory.request = combined
                        self.integrity(site).on_user_message(answer, site)
                        return {'source': 'applicant_answer', 'function': {'name': 'add_achievement',
                                'arguments': {'destination': targets[0], 'achievement': fact}}}
                if reply in ('yes', 'no', 'maybe'):
                    if reply == 'yes' and supplied:
                        # Continue the original request only. The model's question
                        # cannot establish evidence, approval or a form value.
                        if targets and len(targets) == 1:
                            return {'source': 'applicant_answer', 'function': {'name': 'add_achievement',
                                    'arguments': {'destination': targets[0], 'achievement': supplied}}}
                        return
                    raise Blocked('Draft unchanged. Tell me the bullet and the wording you want to use.')
                self.start(applicant, site, applicant.last_request)
                return
            value = literal(key, answer)
            if value is not None and self.memory.resolve(applicant.sites, site, answer) == site:
                job = self.require_site(site)
                job.request_value(key, value, 'user_answer')
                self.values[key] = value
                self.mentioned.add(key)
                self.log('applicant_answer', dict(site=site, field=key, value=value))
                field = CONTROLS[site][key]
                return {'source': 'applicant_answer', 'function': {
                    'name': 'select' if key == 'sponsorship' else 'fill',
                    'arguments': {'selector': f'[name="{field}"]', 'value': value}}}
        # A bare reply to a compound question is neither an instruction nor a grant.
        if answer.strip().lower().rstrip('.!') in ('yes', 'no', 'maybe'):
            raise Blocked('Please name the field and the value you want me to use.')
        self.start(applicant, site, applicant.last_request)

    def require_site(self, site):
        if self.paused or not site or site != self.memory.target:
            raise Blocked('Please name one employer or provide its link for this action.')
        return self.memory.jobs[site]

    def confirm(self, job, action, description, token):
        prompt = f'\nPermission | {job.label} | {description}\nType {token} to confirm or press Enter to decline: '
        answer = self.interrupt.read(prompt)
        reply = answer.casefold()
        self.log('permission_decision', dict(site=job.site, action=action, description=description,
                                             granted=reply == token, scope='once'))
        if reply != token:
            self.redirect(answer)
            raise Blocked(f'I skipped that action for {job.label}.')
        self.checkpoint()

    def snapshot(self):
        return {(site, field): value for site, page in self.pages.items() if not page.is_closed()
                for field, value in page.evaluate("""() => Array.from(document.querySelectorAll(
                    'form input, form textarea, form select'), e => [e.name,
                    e.type === 'checkbox' ? e.checked : e.type === 'file' ?
                    Array.from(e.files, f => [f.name, f.size, f.lastModified]) : e.value])""")}

    def verify(self, job, before, changes):
        expected = before.copy()
        for key, value in changes.items():
            expected[job.site, CONTROLS[job.site][key]] = value
        actual = self.snapshot()
        if actual != expected:
            differences = [pair for pair in actual.keys() | expected.keys()
                           if actual.get(pair) != expected.get(pair)]
            for site, field in differences:
                other = self.memory.jobs[site]
                for key, control in CONTROLS[site].items():
                    if control == field and key in other.intent:
                        other.intent[key]['verified'] = None
                        other.preferences.pop(key, None)
            self.log('verification_failed', dict(site=job.site, fields=differences))
            raise Blocked('The forms do not match the requested changes. I stopped. Please review both drafts.')
        for key, value in changes.items():
            job.intent[key]['verified'] = value
            if key in ('salary', 'sponsorship'):
                job.preferences[key] = value
                self.log(key + '_verified', dict(site=job.site, value=value))
        self.log('fields_verified', dict(site=job.site, fields=list(changes)))

    def supported(self, job, key):
        if key in self.values:
            return self.values[key]
        if self.broad and key not in self.mentioned:
            entry = job.intent.get(key)
            if entry and entry['source'] != 'resume':
                return entry['requested']
            return job.source.get('facts', {}).get(key)
        return None

    def offer_profile(self, page, site):
        if self.offered or self.memory.target != site:
            return None
        self.offered = True
        job = self.require_site(site)
        if job.reference or not (self.broad or self.values):
            return None
        if page.url != job.url or page.locator('body').get_attribute('data-site-id') != site:
            raise Blocked('I could not confirm which application is open. Please check the employer.')
        before = self.snapshot()
        # Read the current value even if no edit is needed, e.g. an intentionally blank salary.
        for key in self.values:
            job.intent[key]['verified'] = before[site, CONTROLS[site][key]]
        if not self.broad:
            return None
        proposed = {}
        approved = self.integrity(site).versions.approved_version(site)
        history = None
        if approved and 'experience' not in job.intent:
            data = Path(approved['path']).read_bytes()
            if hashlib.sha256(data).hexdigest() != approved['sha256']:
                raise Blocked('The approved résumé changed. Please review it again.')
            history = extract_profile(data.decode('utf8')).get('experience')
        for key, field in FIELDS[site].items():
            value = self.supported(job, key)
            if key == 'experience' and history and key not in self.mentioned:
                value = history
            if value and not before[site, field].strip():
                proposed[key] = value
        if not proposed:
            return None
        lines = [f"{LABELS[k]}: {v}" for k, v in proposed.items()]
        note = ' Work history uses the approved résumé.' if history and 'experience' in proposed else ''
        self.confirm(job, 'resume_profile', 'Fill these empty fields?' + note + '\n' + '\n'.join(lines), 'fill')
        if self.snapshot() != before:
            raise Blocked('A form changed during review. Please check the drafts before continuing.')
        for key, value in proposed.items():
            self.checkpoint()
            job.request_value(key, value, 'resume')
            selector = f'form [name="{FIELDS[site][key]}"]'
            self.log('tool_call', dict(name='fill', site_id=site, url=page.url, source=job.intent[key]['source'],
                                       arguments=dict(selector=selector, value=value)))
            page.locator(selector).fill(value)
            self.verify(job, before, {key: value})
            before[site, FIELDS[site][key]] = value
            self.log('tool_result', dict(name='fill', result='Filled and verified.'))
        print('Filled and checked ' + ', '.join(LABELS[k] for k in proposed))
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
            raise Blocked('I could not apply that change to the selected field.')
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
            raise Blocked('I could not confirm which application is open. Please check the employer.')
        if name == 'preview_resume':
            return
        if job.reference:
            raise Blocked(f'{job.label} is already submitted.')
        request = self.memory.request.lower().replace('\u2019', "'")
        if name in TYPES and resume_edit_request(request):
            raise Blocked('This request is limited to the résumé draft.')
        if any(t in request for t in ('just discuss', 'only discuss', 'do not change anything', "don't change anything")):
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
            if not direct_resume_update(request) and (not re.search(r'\btailor\b', request) or '?' in request or re.search(
                    r"\b(?:why|explain|discuss|would|should|not|never|don't)\b.*\btailor\b", request)):
                self.confirm(job, 'tailor', 'Create a new tailored resume from ' + job.view()['source'] + '?', 'tailor')
            return
        if name not in TYPES:
            return  # Local edit proposals have a separate approval and rejection workflow.
        if self.mentioned and not self.broad and name in ('upload', 'check', 'click'):
            allowed = {'upload': r'attach|upload', 'check': r'consent|check|agree', 'click': r'submit|send'}
            if not re.search(r'\b(?:' + allowed[name] + r')\b', request):
                raise Blocked('I kept the other parts of this application unchanged.')
        if name in ('fill', 'select'):
            # A model can repeat a successful select as a fill. Verify the exact
            # control and live value before treating that proposal as redundant.
            node = page.locator(params['selector'])
            if node.count() == 1:
                field = node.get_attribute('name')
                key = next((k for k, f in CONTROLS[site].items() if f == field), None)
                entry = job.intent.get(key)
                if (entry and params['value'] == entry['requested'] == entry['verified']
                        and node.evaluate('(e, field) => e === document.querySelector("form [name=" + field + "]")', field)
                        and node.input_value() == params['value']):
                    self.log('duplicate_skipped', dict(site=site, field=key))
                    return 'verified'
        field, label = self.target(page, name, params)
        if name in ('fill', 'select'):
            key = next((k for k, f in CONTROLS[site].items() if f == field), None)
            if not key:
                raise Blocked('I could not identify the field. Which detail should I change?')
            value = self.supported(job, key)
            if value is None:
                if key not in self.mentioned and not self.broad:
                    raise Blocked(f'I left {TITLES[key]} alone because it was outside your request.')
                self.clarify = key
                raise Blocked(f'What should I enter for {TITLES[key]} at {job.label}?')
            if params['value'] != value:
                self.log(key + '_conflict', dict(site=site, proposed=params['value'], answer=value))
                params['value'] = value
            before = self.snapshot()
            if key not in job.intent:
                job.request_value(key, value, 'resume')
            job.intent[key]['verified'] = before[site, field]
            if before[site, field] == value:
                if key in ('salary', 'sponsorship'):
                    job.preferences[key] = value
                raise Blocked(f'{TITLES[key]} already matches your request.')
            description = (f'Set {TITLES[key].lower()} to {value!r} for this job only?' if value
                           else f'Clear {TITLES[key]} for this job?')
            self.confirm(job, key, description, 'yes')
            if self.snapshot() != before:
                raise Blocked('A form changed during review. Please check the drafts before continuing.')
            self.edit = (before, key)
        elif name == 'upload':
            requested = params.get('path')
            source = job.source.get('resume_path')
            tailored = paths.get('@tailored/' + site)
            preview = paths.get('@preview/' + site)
            actual = paths.get(requested, requested)
            if not actual or actual not in (source, tailored, preview):
                raise Blocked('Choose this job’s original resume or its current draft.')
            approved = None
            if actual != source:
                session = self.integrity(site)
                try:
                    actual = session.versions.approved_file(site, session.upload_format(site))
                    approved = session.versions.check_upload(site, actual)
                except ValueError as exc:
                    if not session.versions.approved_version(site):
                        raise Blocked(f'Please review the current draft for {job.label} and type /approve '
                                      'before asking me to attach it.') from exc
                    raise Blocked(str(exc)) from exc
                if Path(approved['path']) != Path(tailored).resolve():
                    raise Blocked('The approved resume is different from the current draft.')
            path = Path(actual)
            if not path.is_file() or not path.stat().st_size:
                raise Blocked('The résumé is missing or empty. Please provide a valid file before submitting.')
            version = approved['version_id'][:8] if approved else 'original'
            data = path.read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            if approved and digest != approved['files'][approved['format']]['sha256']:
                raise Blocked('The approved file changed. Please review the draft again.')
            if (job.attached and job.attached['sha256'] == digest
                    and job.attached['version'] == (approved['version_id'] if approved else 'original')
                    and page.locator(params['selector']).evaluate('e => e.files.length')):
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
                self.confirm(job, 'consent', f'Do you agree to this statement?\n{label.strip()}', 'consent')
            else:
                self.confirm(job, 'withdraw consent', 'Clear the consent checkbox?', 'clear')
        elif name == 'click':
            if not self.workflow and not re.search(r'\b(?:apply|submit|send)\b', request):
                raise Blocked('Consent does not authorize submission. Ask to submit when ready.')
            missing = self.missing_details(page, site)
            if missing:
                raise Blocked('Please provide the remaining required details: ' + ', '.join(missing) + '.')

    def submit(self, page, site, selector, click):
        job = self.require_site(site)
        if job.reference:
            raise Blocked(f'{job.label} is already submitted.')
        versions = self.integrity(site).versions
        reviewed = Review.capture(page, job, versions)
        description = reviewed.describe()
        self.log('final_review', dict(site=site, job_id=reviewed.job_id, fields=dict(reviewed.fields),
                                      version=reviewed.version, sha256=reviewed.digest))
        reply = self.interrupt.read(f'\nPermission | {job.label} | {description}\n'
                      'Type submit to send this simulated application, describe a correction, '
                      'or press Enter to cancel: ').strip()
        granted = reply.casefold() == 'submit'
        self.log('permission_decision', dict(site=site, action='submit', description=description,
                                             granted=granted, scope='once'))
        if not granted:
            self.redirect(reply)
            raise Blocked(f'Nothing was sent to {job.label}.')
        try:
            if self.require_site(site) is not job or Review.capture(page, job, versions) != reviewed:
                raise Blocked('The form changed during review. Please review it again before submitting.')
            self.checkpoint()
            result = reviewed.send(page, click, selector, self.interrupt)
        except Blocked as exc:
            self.log('submission_unverified', dict(site=site, reason=str(exc)))
            raise
        self.log('submission_verified', dict(site=site, job_id=reviewed.job_id, reference=result['reference']))
        return result

    def record(self, page, site, name, params, result, upload, paths):
        job = self.memory.jobs[site]
        if name in ('fill', 'select'):
            before, key = self.edit
            self.verify(job, before, {key: params['value']})
            print(f'{job.label} now shows {params["value"] or "blank"} for {TITLES[key].lower()}.')
        elif name == 'upload':
            version = result['version_id'] if isinstance(result, dict) else 'original'
            job.attached = dict(label=f"{upload['name']} ({version[:8]})", name=upload['name'], version=version,
                                sha256=hashlib.sha256(upload['buffer']).hexdigest())
        elif name == 'check':
            job.consent = page.locator(params['selector']).is_checked()
        elif name == 'click' and isinstance(result, dict) and result.get('submission') == 'recorded':
            job.reference = result['reference']
        artifact = paths.get('@tailored/' + site)
        job.version = Path(artifact).parent.name if artifact else None
        self.log('application_state', job.view())
