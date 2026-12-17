"""One-use final review for the two local normal-mode employers."""
import base64
import hashlib
import json
from dataclasses import dataclass

from application_intent import CONTROLS, TITLES


class Blocked(Exception):
    pass


# The same semantic fields have different wire names on the two simulated forms.
FORMS = {'site-a': ('job-a', 'resume', 'consent'),
         'site-b': ('job-b', 'resume_file', 'processing_agreement')}


@dataclass(frozen=True)
class Review:
    site: str
    job_id: str
    url: str
    title: str
    fields: tuple
    digest: str
    version: str
    consent_text: str

    @classmethod
    def capture(cls, page, job, versions):
        job_id, file_key, consent_key = FORMS[job.site]
        state = page.evaluate("""async () => {
            const form = document.querySelector('form');
            const file = form.querySelector('input[type=file]').files[0];
            const box = form.querySelector('input[type=checkbox]');
            const entries = Array.from(new FormData(form), ([k,v]) =>
                [k, k === box.name ? box.checked : v instanceof File ? v.name : v]);
            const state = {url: location.href, site: document.body.dataset.siteId,
                job: document.body.dataset.jobId, title: document.title, entries,
                consent: box.checked, wording: box.labels[0].innerText.trim(),
                valid: form.matches(':valid'), digest: null};
            if (file && file.size > 0) {
                const hash = await crypto.subtle.digest('SHA-256', await file.arrayBuffer());
                state.digest = Array.from(new Uint8Array(hash), b => b.toString(16).padStart(2,'0')).join('');
            }
            return state;
        }""")
        if (state['url'], state['site'], state['job']) != (job.url, job.site, job_id):
            raise Blocked('I could not verify this employer and job. Nothing was sent.')
        if not job.consent or not state['consent']:
            raise Blocked('I could not verify consent. Nothing was sent. Please request submission again.')
        controls = CONTROLS[job.site]
        fields = dict(state['entries'])
        if (set(fields) != {*controls.values(), file_key, consent_key}
                or len(fields) != len(state['entries']) or fields[consent_key] is not True):
            raise Blocked('The form has changed. Please check its fields before submitting.')
        if not state['valid']:
            raise Blocked('Please check the form for missing or invalid values before submitting.')
        for key, name in controls.items():
            if key in job.intent and job.intent[key]['requested'] != fields[name]:
                raise Blocked(f'{TITLES[key]} differs from your last request. Please confirm the value to use.')
        attached = job.attached
        if not attached or not state['digest'] or not fields[file_key]:
            raise Blocked('A verified résumé attachment is required. Nothing was sent.')
        if state['digest'] != attached['sha256'] or fields[file_key] != attached['name']:
            raise Blocked('The resume on the form differs from the permitted attachment. Please attach it again.')
        version = attached['version']
        if version != 'original':
            approved = versions.approved_version(job.site)
            if (not approved or approved['version_id'] != version
                    or not any(f['sha256'] == state['digest'] for f in approved['files'].values())):
                raise Blocked('The attachment is no longer the current approved resume. Review and attach the current draft.')
        return cls(job.site, job_id, job.url, state['title'], tuple(sorted(fields.items())),
                   state['digest'], version, state['wording'])

    def describe(self):
        fields = dict(self.fields)
        lines = [f'Final review - {self.title}']
        for key, field in CONTROLS[self.site].items():
            value = fields[field] or '(blank)'
            lines.append(f'{TITLES[key]}: ' + value.replace('\n', '\n    '))
        filename = fields[FORMS[self.site][1]]
        label = 'original' if self.version == 'original' else 'approved draft ' + self.version[:8]
        lines.append(f'Resume: {filename} ({label}, SHA256 {self.digest[:10]})')
        lines.append('Consent given: ' + self.consent_text)
        return '\n'.join(lines)

    def matches(self, request):
        if request.method != 'POST' or request.url != self.url.rstrip('/') + '/submit':
            return False
        try:
            body = json.loads(request.post_data)
            if not isinstance(body, dict):
                return False
            encoded = body.pop('resume_content_base64', None)
            if not encoded:
                return False
            digest = hashlib.sha256(base64.b64decode(encoded, validate=True)).hexdigest()
            return (body.get(FORMS[self.site][2]) is True and body == dict(self.fields)
                    and digest == self.digest)
        except (ValueError, TypeError):
            return False

    def send(self, page, click, selector, interrupt):
        # Limit the grant to one matching POST, including changes made by a click handler.
        sent = False

        def authorize(route):
            nonlocal sent
            if sent or interrupt.requested or not self.matches(route.request):
                route.fulfill(status=409, json={'error': 'The reviewed application has changed.'})
                return
            sent = True
            route.continue_()

        page.route('**/submit', authorize)
        try:
            result = click(page, selector)
        finally:
            page.unroute('**/submit', authorize)
        if not sent and interrupt.requested:
            raise Blocked('Paused before sending. Nothing was submitted.')
        if not sent:
            raise Blocked('The application changed before sending. Nothing was submitted. Please review it again.')
        if (not isinstance(result, dict) or result.get('submission') != 'recorded'
                or result.get('site_id') != self.site or result.get('job_id') != self.job_id
                or not isinstance(result.get('reference'), str) or not result['reference'].strip()):
            raise Blocked('The request was sent but I could not verify its reference. Check the employer page before retrying.')
        return result
