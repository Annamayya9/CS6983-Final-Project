import signal
from threading import Event
import unittest
from unittest.mock import patch

from application_interrupt import Interrupt


class InterruptTests(unittest.TestCase):
    def test_ctrl_c_during_inference_ignores_late_result(self):
        interrupt = Interrupt()
        release, finished = Event(), Event()
        def slow(history, model):
            interrupt.request()
            release.wait(5)
            history[0]['text'] = 'stale'
            finished.set()
            return 'stale call'
        messages = [dict(text='original')]
        try:
            self.assertIsNone(interrupt.infer(slow, messages, 'test'))
            self.assertEqual(interrupt.read(''), '/pause')
            self.assertEqual(interrupt.infer(lambda *_: 'fresh', messages, 'test'), 'fresh')
        finally:
            release.set()
        self.assertTrue(finished.wait(2))
        self.assertEqual(messages, [dict(text='original')])

    def test_ctrl_c_at_input_restores_handler(self):
        interrupt = Interrupt()
        original = signal.getsignal(signal.SIGINT)
        with interrupt.listen(), patch('builtins.input', side_effect=KeyboardInterrupt):
            self.assertEqual(interrupt.read(''), '/pause')
            self.assertFalse(interrupt.requested)
        self.assertEqual(signal.getsignal(signal.SIGINT), original)
