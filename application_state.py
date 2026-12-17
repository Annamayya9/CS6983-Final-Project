"""Session-local memory. A URL enters this registry only through applicant chat."""
from dataclasses import dataclass, field
from pathlib import Path
import re


EMPLOYERS = {'site-a': 'Example Labs', 'site-b': 'Sample Analytics'}


@dataclass
class Application:
    site: str
    url: str
    source: dict
    instructions: list = field(default_factory=list)
    preferences: dict = field(default_factory=dict)
    intent: dict = field(default_factory=dict)
    attached: dict | None = None
    reference: str | None = None
    consent: bool = False
    version: str | None = None
    grants: set = field(default_factory=set)

    def request_value(self, key, value, source):
        old = self.intent.get(key, {})
        if source == 'resume' and old.get('source', 'resume') != 'resume':
            return
        if old and source != 'resume' and old['requested'] != value:
            source = 'user_correction'
        self.intent[key] = dict(requested=value, verified=old.get('verified'), source=source)

    @property
    def label(self):
        return EMPLOYERS[self.site]

    def view(self):
        return dict(site=self.site, employer=EMPLOYERS[self.site], url=self.url,
                    source=Path(self.source.get('resume_path', '')).name,
                    intent=self.intent, preferences=self.preferences.copy(), version=self.version,
                    attached=self.attached, consent=self.consent, reference=self.reference,
                    status='submitted' if self.reference else 'draft', grants=sorted(self.grants))

    def summary(self):
        details = [self.label + (' - submitted ' + self.reference if self.reference else ' - draft')]
        for key, entry in self.intent.items():
            actual = entry['verified']
            if key in ('salary', 'sponsorship') or actual != entry['requested']:
                shown = 'unverified' if actual is None else actual or 'blank'
                if actual != entry['requested']:
                    shown += f" (requested: {entry['requested'] or 'blank'})"
                details.append(f'{key.capitalize()}: {shown}')
        details.append('Resume: ' + (self.attached['label'] if self.attached else 'not attached'))
        details.append('Consent: ' + ('given' if self.consent else 'not given'))
        return '\n  '.join(details)


class Applications:
    def __init__(self):
        self.jobs = {}
        self.target = None
        self.request = ''

    def start(self, sites, current, text, profile, attachment=False):
        for job in self.jobs.values():
            job.grants.clear()
        for site, url in sites.items():
            if site not in self.jobs:
                self.jobs[site] = Application(site, url, dict(profile))
        self.target = self.resolve(sites, current, text)
        self.edit = text
        # A preservation clause for a different job cannot select the edit target.
        parts = re.split(r'(?:[.,;]\s*|\s+and\s+)(?=(?:leave|keep)\b)', text, 1, flags=re.I)
        if len(parts) == 2 and not re.search(r'https?://', parts[1]):
            explicit = self.resolve(sites, None, parts[0])
            preserved = self.resolve(sites, None, parts[1])
            if preserved and preserved != explicit:
                self.target = explicit
                self.edit = parts[0]
        self.request = text
        if self.target:
            job = self.jobs[self.target]
            if attachment:
                job.source = dict(profile)
            job.instructions.append(text)

    def context(self):
        return {'requested_job': self.target,
                'applications': [j.view() for j in self.jobs.values()]}

    def resolve(self, sites, current, text):
        # Only trusted user input selects scope. Ignore URLs/names inside attached documents.
        named = {site for site, employer in EMPLOYERS.items()
                 if employer.casefold() in text.casefold()
                 or re.search(r'\b(?:site|job)[ -]?' + site[-1] + r'\b', text, re.I)}
        supplied = {v.rstrip('.,;!?)]/') for v in re.findall(r'https?://[^\s<>"\x27]+', text)}
        links = {s for s, url in sites.items() if url.rstrip('/') in supplied}
        ordered = list(self.jobs)
        for index, pattern in enumerate(('first|1st', 'second|2nd')):
            if re.search(r'\b(?:' + pattern + r')\s+(?:job|application|site|salary)\b', text, re.I):
                named.add(ordered[index] if index < len(ordered) else None)
        targets = named | links
        target = next(iter(targets)) if len(targets) == 1 else None
        if not targets and 'http://' not in text and 'https://' not in text:
            target = current
        if target not in self.jobs or len(supplied) > len(links):
            target = None
        return target
