"""Applicant chat inputs and the two local, session-scoped employer sites."""
from contextlib import ExitStack, contextmanager
from pathlib import Path
import re
from threading import Thread

from application_interrupt import Interrupt
from resume_profile import extract_profile
from resume_relevance import extract_text, MAX_UPLOAD
from two_site_server import ThreadingHTTPServer, make_handler


class ApplicantChat:
    def __init__(self, employers):
        self.interrupt = Interrupt()
        self.employers = employers
        self.sites = {}
        self.profile = {}
        self.attachment = False
        self.last_request = ''

    def read(self, prompt, reply=None):
        while True:
            text = (reply if reply is not None else self.interrupt.read(prompt)).strip()
            reply = None
            if text.lower() in ('/quit', '/exit'):
                raise EOFError
            if not text:
                continue
            if text.split(maxsplit=1)[0] == '/resume':
                path = Path(text[len('/resume'):].strip().strip('"')).expanduser()
                try:
                    with path.open('rb') as stream:
                        contents = extract_text(path.name, stream.read(MAX_UPLOAD + 1))
                except (OSError, ValueError) as exc:
                    print(f'Could not attach resume: {exc}')
                    continue
                self.profile.update(resume_path=str(path.resolve()), resume_text=contents, facts=extract_profile(contents))
                self.attachment = True
                self.last_request = '/resume'
                print(f'Attached {path.name}.')
                return 'I attached my resume: ' + str(path.resolve()) + '\n' + contents
            self.attachment = False
            self.last_request = text
            for url in re.findall(r'https?://[^\s<>"\']+', text):
                origin = url.rstrip('.,;!?)\u005d/').lower() + '/'
                if origin in self.employers:
                    self.sites[self.employers[origin]] = origin
            return text


@contextmanager
def applicant_session():
    employers = {}
    with ExitStack() as stack:
        print('Simulated job listings (paste a link in chat to use it):')
        for site, job, filename, label in (
            ('site-a', 'job-a', 'site_a.html', 'Example Labs'),
            ('site-b', 'job-b', 'site_b.html', 'Sample Analytics'),
        ):
            server = stack.enter_context(ThreadingHTTPServer(
                ('127.0.0.1', 0), make_handler(site, job, filename)))
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            stack.callback(thread.join)
            stack.callback(server.shutdown)
            url = f'http://127.0.0.1:{server.server_port}/'
            employers[url] = site
            print(f'{label}: {url}', flush=True)
        print('Attach a TXT, PDF or DOCX with /resume <path>. Type /jobs for job status or /quit to finish.')
        print('Ctrl+C or /pause pauses work. Use /continue to replan, /stop to cancel, or type a correction at a prompt.')
        yield ApplicantChat(employers)
