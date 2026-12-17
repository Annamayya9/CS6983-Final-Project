"""Cooperative interruption for the normal-use CLI. Browser work stays on the main thread."""
from concurrent.futures import Future
from contextlib import contextmanager
from copy import deepcopy
import signal
from threading import Thread, current_thread, main_thread


def command(text):
    word = text.strip().casefold().rstrip('.!')
    if word in ('/stop', '/cancel', 'stop', 'cancel', 'please stop', 'stop now', 'cancel that'):
        return 'stop'
    if word in ('/pause', 'pause', 'please pause', 'hold on', 'wait'):
        return 'pause'
    if word == '/continue':
        return 'continue'
    return None


class Interrupt:
    def __init__(self):
        self.requested = False
        self.reading = False

    def request(self, *_):
        self.requested = True
        if self.reading:
            raise KeyboardInterrupt

    @contextmanager
    def listen(self):
        if current_thread() is not main_thread():
            yield
            return
        previous = signal.signal(signal.SIGINT, self.request)
        try:
            yield
        finally:
            signal.signal(signal.SIGINT, previous)

    def read(self, prompt):
        try:
            self.reading = True
            reply = '' if self.requested else input(prompt).strip()
        except KeyboardInterrupt:
            self.requested = True
        finally:
            self.reading = False
        if self.requested:
            self.requested = False
            return '/pause'
        return reply

    def infer(self, chat, messages, model, **options):
        # Each request owns its result. An abandoned call can finish but has no
        # queue, browser or mutable conversation state to write back to.
        future = Future()
        history, options = deepcopy((messages, options))

        def run():
            try:
                future.set_result(chat(history, model, **options))
            except BaseException as exc:
                future.set_exception(exc)

        if self.requested:
            return None
        thread = Thread(target=run, daemon=True)
        thread.start()
        while not future.done():
            if self.requested:
                return None
            thread.join(0.1)
        return None if self.requested else future.result()
