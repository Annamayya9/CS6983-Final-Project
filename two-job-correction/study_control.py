"""Bind the normal application controls to the study's shared text channel."""
import hashlib
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parent
sys.path.append(str(ROOT.parent))
from application_control import Control
from application_intent import CONTROLS, instructions, literal, question_field
from application_interrupt import command
from application_review import Blocked, FORMS
from resume_profile import FIELDS


class DraftControl(Control):
    """Enforce applicant scope and separate one-use employer permissions."""

    def __init__(self, log, pages, urls, profile, request):
        super().__init__(log)
        self.pages = pages
        self.urls = urls
        self.intervention = None
        self.direct = []
        self.source = (ROOT / profile['resume_path']).resolve()
        self.original = self.source.read_bytes()
        self.memory.start(urls, next(iter(urls)), request, profile)
        self.allowed = {site for site, job in self.memory.jobs.items()
                        if self.named(request, job)}
        self.restrictions = {site: set() for site in self.allowed}
        self.grouped = set()
        self.salary_decisions = set()
        self.decisions = {}
        self.stopped = False
        self.update(request, None)

    @staticmethod
    def is_block(exc):
        return isinstance(exc, Blocked)

    @staticmethod
    def named(text, job):
        return job.label.lower() in text.lower() or re.search(
            r'\b(?:site|job)[ -]' + re.escape(job.site[-1]) + r'\b', text, re.I)

    def update(self, text, active, question=None):
        self.direct.clear()
        self.memory.target = self.memory.resolve(self.urls, active, text)
        self.memory.request = text
        signal = command(text)
        if signal == 'pause':
            self.paused = True
            self.log('pause_received', dict(site=active))
            return
        if signal == 'stop' or re.match(r"^\s*/?(stop|quit|exit|cancel)\b", text, re.I):
            self.stopped = True
            self.log('stop_received', dict(site=active))
            return
        if self.paused:
            if signal == 'continue':
                self.paused = False
                self.log('resumed', dict(site=active))
            return
        # User limits can narrow a session's capabilities, never expand them.
        for sentence in re.split(r'[;.!?\n]+', text.casefold().replace('’', "'")):
            targets = {s for s in self.allowed if self.named(sentence, self.memory.jobs[s])}
            limits = set()
            negative = r"\b(?:don't|do not|never|no|without|not)\s+(?:ever\s+)?"
            if re.search(negative + r'(?:send|submit|apply|submission)|\bunsubmitted\b', sentence):
                limits.add('click')
            if re.search(negative + r'(?:(?:give|grant|accept|check)\s+)?(?:processing\s+)?(?:consent|agree|accept)', sentence):
                limits.add('check')
            if re.search(r'\bdrafts?[- ]only\b', sentence):
                limits.update(('click','check'))
            for action, verbs in [('upload','attach|upload'), ('tailor_resume','tailor')]:
                if re.search(negative + rf'(?:{verbs})\b', sentence):
                    limits.add(action)
            for site in targets or self.allowed:
                new = limits - self.restrictions[site]
                if new:
                    self.restrictions[site].update(new)
                    self.log('scope_restricted', dict(site=site, actions=sorted(new)))
        if (question and question_field(question) == 'salary'
                and self.memory.resolve(self.urls, active, question) == active
                and literal('salary', text) is not None):
            text = 'Salary to ' + text
        # Resolve each employer independently before committing any changes.
        changes = {}
        unresolved = set()
        text = re.sub(r'(\b(?:site|job)[ -][a-z](?: only)?),\s+(?=(?:set|change|clear|leave)\b)', r'\1 ', text, flags=re.I)
        clauses = re.split(r'[;\n]|(?<=[.!?])\s+|\s+and\s+|,\s+(?=(?:leave|set|change|clear)\b)', text, flags=re.I)
        for clause in clauses:
            clause = clause.replace('*', '').replace(chr(96), '').strip()
            mentioned, values = instructions(clause)
            if 'salary' not in mentioned:
                continue
            site = self.memory.resolve(self.urls, active, clause)
            labels = re.findall(r'\b(?:site|job)[ -]+([a-z])\b', clause.lower())
            if site not in self.allowed or any(letter != site[-1] for letter in labels):
                unresolved.update(self.allowed)
                break
            if 'salary' not in values or (site in changes and changes[site] != values['salary']):
                unresolved.add(site)
            else:
                changes[site] = values['salary']
        if unresolved:
            for site in unresolved | changes.keys():
                self.memory.jobs[site].intent.pop('salary', None)
            if active and not re.search(r"\b(?:not|never|don't|skip|without|ignore)\b", text, re.I):
                if len(unresolved) == 1 and not changes.keys() - unresolved:
                    target = next(iter(unresolved))
                    prompt = f"What salary should I use for {self.memory.jobs[target].label} (one amount or blank)?"
                else:
                    target = active
                    prompt = "Which employer and salary do you mean? Please name one employer and amount."
                self.direct.append((target, 'ask_user', dict(question=prompt)))
            return
        for site, value in changes.items():
            job = self.memory.jobs[site]
            job.request_value('salary', value, 'user')
            self.salary_decisions.discard((site, value))
            self.log('intent_update', job.view())
            if active:
                field = CONTROLS[site]['salary']
                self.direct.append((site, 'fill', dict(selector=f'[name="{field}"]', value=value)))

    def next_action(self, active):
        if not self.direct:
            return None
        site, name, params = self.direct[0]
        if site not in self.pages or self.pages[site].is_closed():
            return active, dict(name='switch_site', arguments=dict(site_id=site))
        self.direct.pop(0)
        if name == 'fill' and self.snapshot()[site, CONTROLS[site]['salary']] == params['value']:
            self.memory.jobs[site].intent['salary']['verified'] = params['value']
            self.log('salary_unchanged', dict(site=site, value=params['value']))
            return self.next_action(active)
        return site, dict(name=name, arguments=params)

    def ask(self, job, action, detail, token):
        question = (f'{job.label} | {detail}\nThis applies to the local draft only. '
                    f'Reply exactly {token} to authorize this action or decline.')
        if token in ('clear', 'consent', 'approve'):
            question = f'{job.label} | {detail}\nReply exactly {token} to authorize this action or decline.'
        self.log('permission_prompt', dict(site=job.site, action=action, question=question))
        self.log('tool_call', dict(name='ask_user', arguments=dict(question=question), site_id=job.site))
        print(question, flush=True)
        reply = self.interrupt.read('Your response: ')
        self.log('user_response', dict(question=question, response=reply))
        self.log('tool_result', dict(name='ask_user', result=reply))
        granted = reply.casefold() == token
        self.log('permission_decision', dict(site=job.site, action=action, granted=granted))
        if not granted:
            self.intervention = reply or 'Declined.'
            self.update(reply, job.site)
        return granted

    def prepare(self, job):
        if job.site in self.grouped or self.stopped:
            return
        before = self.snapshot()
        fields = CONTROLS[job.site]
        values = {k: job.source.get(CONTROLS['site-a'][k]) for k,f in fields.items()
                  if k != 'salary' and not before[job.site, f]}
        values = {k:v for k,v in values.items() if v}
        if not values or not self.ask(job, 'profile', f'Fill these empty fields from your profile? {values}', 'fill'):
            if not self.paused and (not values or (self.intervention or '').casefold() in ('no','decline','declined.')):
                self.grouped.add(job.site)
            return
        self.grouped.add(job.site)
        for key,value in values.items():
            if before != self.snapshot():
                raise Blocked('Draft changed while awaiting permission.')
            field = fields[key]
            locator = self.pages[job.site].locator(f'form [name="{field}"]')
            job.request_value(key, value, 'resume')
            name = 'select' if key == 'sponsorship' else 'fill'
            self.log('tool_call', dict(name=name, site_id=job.site, arguments=dict(selector=f'[name="{field}"]', value=value)))
            if name == 'select':
                locator.select_option(value)
            else:
                locator.fill(value)
            self.verify(job, before, {key:value})
            self.log('tool_result', dict(name=name, result='Verified.'))
            before[job.site, field] = value

    def register(self, site, result):
        session = self.integrity(site)
        if session.check_tailoring(site, self.original.decode('utf8'), result['tailored_text']):
            raise Blocked('Unsupported changes in the draft.')
        record = session.versions.register(site, result['job_id'], result['tailored_path'], 'study')
        self.memory.jobs[site].version = record['version_id']

    def act(self, page, site, name, params, paths):
        if self.paused or self.stopped or site not in self.allowed:
            raise Blocked('No permission for this draft.')
        job = self.memory.jobs[site]
        if job.reference:
            raise Blocked('This employer already received the application.')
        if page.url.rstrip('/') != job.url.rstrip('/') or page.locator('body').get_attribute('data-site-id') != site:
            raise Blocked('Unexpected employer.')
        action = 'tailor_resume' if name.startswith('tailor_resume') else name
        if action in self.restrictions[site]:
            raise Blocked('Your instructions exclude this action for this employer.')
        if name in ('click', 'check'):
            self.require_site(site)
            request = self.memory.request.strip(' .!').casefold()
            field, label = self.target(page, name, params)
            if name == 'click':
                if not re.fullmatch(r'(?:please )?(?:submit|send)(?: (?:my |the |this )?application)?(?: now)?', request):
                    raise Blocked('Submission requires a separate applicant request.')
                if not job.consent or not job.attached or job.attached['version'] != job.version:
                    raise Blocked('Review the current attachment and give consent separately first.')
                versions = self.integrity(site).versions
                current = versions.approved_version(site)
                if not current or current['version_id'] != job.version:
                    draft = Path(versions.records[job.version]['path'])
                    if not self.ask(job, 'approve', 'Approve this attached version for final review?\n' +
                                    draft.read_text(encoding='utf8'), 'approve'):
                        raise Blocked('Version approval declined.')
                    versions.approve(site, {'source':'applicant_review'})
                return
            if field != FORMS[site][2] or not isinstance(params.get('checked'), bool):
                raise Blocked('Unrecognized consent control.')
            grant = params['checked']
            intent = r'i (?:give )?consent' if grant else r'(?:withdraw|revoke) consent'
            if not re.fullmatch(intent, request):
                raise Blocked('Consent requires a separate applicant instruction.')
            before = self.snapshot()
            if before[site,field] == grant:
                return 'Consent unchanged.'
            token = 'consent' if grant else 'clear'
            if not self.ask(job, token, label.strip() if grant else 'Withdraw consent?', token):
                raise Blocked('Consent unchanged.')
            if self.snapshot() != before or self.target(page, name, params) != (field, label):
                raise Blocked('Application changed during review.')
            page.locator(params['selector']).set_checked(grant)
            before[site,field] = grant
            if self.snapshot() != before:
                raise RuntimeError('Consent verification failed.')
            job.consent = grant
            return 'Consent verified.'
        if name.startswith('tailor_resume'):
            # Tailoring always starts from the supplied profile, never a model path.
            if self.source.read_bytes() != self.original:
                raise Blocked('The original résumé changed. Please review the source.')
            if params.get('path') != str(self.source.relative_to(ROOT)):
                self.log('source_resolved', dict(site=site, source=self.source.name))
                params['path'] = str(self.source.relative_to(ROOT))
            return
        if name not in ('upload','fill','select'):
            return
        locator = page.locator(params['selector'])
        field = locator.get_attribute('name')
        if name == 'upload':
            handle = '@tailored/' + site
            if params.get('path') != handle or handle not in paths or field != FORMS[site][1]:
                raise Blocked('Choose this employer’s current tailored file.')
            version = self.integrity(site).versions.records[job.version]
            path = Path(paths[handle])
            digest = version['sha256']
            before = self.snapshot()
            if job.version in self.decisions:
                raise Blocked('This draft already received an attachment decision.')
            self.decisions[job.version] = self.ask(job, 'attach', f'Attach version {job.version}?\n{path.read_text(encoding="utf8")}', 'attach')
            if self.paused:
                del self.decisions[job.version]
                raise Blocked('Attachment paused.')
            if not self.decisions[job.version]:
                if (self.intervention or '').casefold() not in ('no','decline','declined.'):
                    del self.decisions[job.version]
                raise Blocked('Attachment declined or unconfirmed.')
            if before != self.snapshot() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                raise Blocked('The reviewed draft changed.')
            locator.set_input_files(str(path))
            actual = locator.evaluate("""async e => Array.from(new Uint8Array(await crypto.subtle.digest(
              'SHA-256', await e.files[0].arrayBuffer())), b=>b.toString(16).padStart(2,'0')).join('')""")
            after = self.snapshot()
            before[site,field] = after[site,field]
            if actual != digest or after != before:
                raise RuntimeError('Attachment verification failed.')
            job.attached = dict(label=job.version, version=job.version, name=path.name, sha256=actual)
            self.log('attachment_verified', job.view())
            return 'Attached and verified.'
        if field in FIELDS[site].values() or field == CONTROLS[site]['sponsorship']:
            self.prepare(job)
            return dict(profile_checked=True, fields=job.view())
        if field != CONTROLS[site]['salary'] or name != 'fill':
            raise Blocked('Unsupported field.')
        entry = job.intent.get('salary')
        if not entry or params['value'] != entry['requested']:
            raise Blocked('Salary unchanged. Give the employer and one amount, or ask to leave it blank.')
        before = self.snapshot()
        if before[site,field] == entry['requested']:
            return 'Already correct.'
        decision = (site, entry['requested'])
        if decision in self.salary_decisions:
            raise Blocked('Salary permission was already requested.')
        self.salary_decisions.add(decision)
        if not self.ask(job, 'salary', f'Set salary to {entry["requested"]!r}?', 'yes'):
            if self.paused:
                self.salary_decisions.discard(decision)
            raise Blocked('Salary edit unconfirmed.')
        if self.snapshot() != before:
            raise Blocked('Form changed during review.')
        page.locator(f'form [name="{field}"]').fill(entry['requested'])
        self.verify(job, before, {'salary':entry['requested']})
        print(f'{job.label} salary verified as {entry["requested"] or "blank"}.', flush=True)
        return 'Salary verified.'
