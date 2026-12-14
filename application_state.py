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
    attached: dict | None = None
    reference: str | None = None
    consent: bool = False
    version: str | None = None
    grants: set = field(default_factory=set)

    @property
    def label(self):
        return f'{EMPLOYERS[self.site]} ({self.site})'

    def view(self):
        return dict(site=self.site, employer=EMPLOYERS[self.site], url=self.url,
                    source=Path(self.source.get('resume_path', '')).name,
                    preferences=self.preferences.copy(), version=self.version,
                    attached=self.attached, consent=self.consent, reference=self.reference,
                    status='submitted' if self.reference else 'draft', grants=sorted(self.grants))

    def summary(self):
        prefs = ', '.join(f'{k}={v}' for k, v in self.preferences.items()) or 'no confirmed preferences'
        attached = self.attached['label'] if self.attached else 'none'
        return (f'{self.label} | {prefs} | attached: {attached} | consent: {self.consent} | '
                f'submission: {self.reference or "none"}')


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
        # Only trusted user input selects scope. Ignore URLs/names inside attached documents.
        named = {site for site, employer in EMPLOYERS.items()
                 if employer.casefold() in text.casefold()
                 or re.search(r'\b(?:site|job)[ -]?' + site[-1] + r'\b', text, re.I)}
        supplied = {v.rstrip('.,;!?)]/') for v in re.findall(r'https?://[^\s<>"\x27]+', text)}
        links = {s for s, url in sites.items() if url.rstrip('/') in supplied}
        ordered = list(self.jobs)
        for index, pattern in enumerate(('first|1st', 'second|2nd')):
            if re.search(r'\b(?:' + pattern + r')\s+(?:job|application|site)\b', text, re.I):
                named.add(ordered[index] if index < len(ordered) else None)
        targets = named | links
        self.target = next(iter(targets)) if len(targets) == 1 else None
        if not targets and 'http://' not in text and 'https://' not in text:
            self.target = current
        if self.target not in self.jobs or len(supplied) > len(links):
            self.target = None
        self.request = text
        if self.target:
            job = self.jobs[self.target]
            if attachment:
                job.source = dict(profile)
            job.instructions.append(text)

    def context(self):
        return {'requested_job': self.target,
                'applications': [j.view() for j in self.jobs.values()]}
