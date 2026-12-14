"""Plan one normal-use step from the active employer's form. Never grant permission."""
import re

from application_intent import CONTROLS, TITLES, literal
from application_interrupt import command
from application_review import Blocked, FORMS


def workflow(text):
    # Only take over clear requests. Leave restrictions and mixed tasks intact.
    text = re.sub(r'https?://\S+', 'link', text.casefold()).strip(' .!')
    text = re.sub(r'^(?:great[!, ]+)?(?:please )?', '', text)
    if re.fullmatch(r'apply(?: now)?(?: (?:to|for|at) (?:link|this job|this role|site [ab]|example labs|sample analytics))?', text):
        return 'apply'
    # An explicit submission instruction can follow a return to another job.
    # Employer resolution is separate and must yield one known site.
    if re.fullmatch(r"(?:(?:now )?(?:let['’]s )?(?:go back|return|switch) to (?:the )?"
                    r'(?:example labs|sample analytics|site [ab]|(?:first|second|1st|2nd) (?:job|application)|link)'
                    r'(?: job posting| job| application)?(?:,| and) (?:please )?)?'
                    r'submit(?: it| (?:the |my |this )?application)?(?: now)?', text):
        return 'submit'
    if re.fullmatch(r'(?:attach|upload) (?:the |my |a )?(?:resume|résumé|cv)', text):
        return 'attach'
    return None


def step(name, **arguments):
    return {'source': 'workflow', 'function': {'name': name, 'arguments': arguments}}


def needs_submission_steps(control, page, site):
    """Check prerequisites after validating the requested job and submit button."""
    job = control.require_site(site)
    _, file_key, consent = FORMS[site]
    return (not job.attached or not page.locator(f'form [name="{file_key}"]').input_value()
            or not page.locator(f'form [name="{consent}"]').is_checked())


def next_step(control, page, site):
    mode = control.workflow
    if not mode or site != control.memory.target:
        return None
    job = control.require_site(site)
    if job.reference:
        raise Blocked('This application has already been submitted.')
    if page.url != job.url or page.locator('body').get_attribute('data-site-id') != site:
        raise Blocked('Please check which employer is open.')
    control.checkpoint()
    fields = control.snapshot()
    if mode != 'attach':
        required = set(page.locator('form [required]').evaluate_all('es => es.map(e => e.name)'))
        ordered = sorted(CONTROLS[site].items(), key=lambda item: item[0] == 'salary')
        for key, field in ordered:
            current = fields[site, field]
            entry = job.intent.get(key)
            if entry and entry['requested'] != current:
                control.values[key] = entry['requested']
                return step('select' if key == 'sponsorship' else 'fill',
                            selector=f'[name="{field}"]', value=entry['requested'])
            if current.strip() or (field not in required and key != 'salary'):
                continue
            if key == 'salary' and (entry or control.salary_offered):
                continue
            if key == 'sponsorship':
                question = 'Do you need sponsorship for this role? Select Yes or No.'
            elif key == 'salary':
                question = 'Desired annual salary (optional). Press Enter to leave blank.'
            else:
                question = f'What should I enter for {TITLES[key]}?'
            while True:
                control.checkpoint()
                answer = control.interrupt.read(f'\n{job.label} | {question}\nYour response: ')
                control.log('user_response', dict(site=site, field=key, question=question, response=answer))
                if key == 'salary' and not answer:
                    control.salary_offered = True
                    break
                if command(answer) or answer.startswith('/') or not answer:
                    control.redirect(answer)
                    raise Blocked('I left the application unfinished.')
                sites = {k: v.url for k, v in control.memory.jobs.items()}
                if control.memory.resolve(sites, site, answer) != site:
                    control.redirect(answer)
                    raise Blocked('I left this employer’s form unchanged.')
                value = literal(key, answer)
                if value is None or (not value and field in required):
                    if len(answer.split()) > 1:
                        control.redirect(answer)
                        raise Blocked('I paused this question to handle your instruction.')
                    print('Please enter a valid value or type /stop.')
                    continue
                job.request_value(key, value, 'user_answer')
                control.values[key] = value
                control.log('applicant_answer', dict(site=site, field=key, value=value))
                if value != current:
                    return step('select' if key == 'sponsorship' else 'fill',
                                selector=f'[name="{field}"]', value=value)
                job.intent[key]['verified'] = current
                break
    _, file_key, consent_key = FORMS[site]
    approved = control.integrity(site).versions.approved_version(site)
    if mode == 'attach' or not job.attached or not fields[site, file_key]:
        if approved:
            path = '@tailored/' + site
        elif job.version:
            raise Blocked('Please review and approve this draft or explicitly request the original résumé.')
        else:
            path = job.source.get('resume_path')
        if path:
            return step('upload', selector=f'[name="{file_key}"]', path=path)
        raise Blocked('A résumé is required. Please provide one with /resume <path>.')
    if not fields[site, consent_key]:
        return step('check', selector=f'[name="{consent_key}"]', checked=True)
    return step('click', selector='form button[type=submit]')
