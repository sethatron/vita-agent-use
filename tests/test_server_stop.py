# SPDX-License-Identifier: GPL-3.0-or-later
"""Host test: stopping serve still answers the request it is running.

Run from the repository root: python3 -I -B tests/test_server_stop.py
"""
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

CLIENT = Path(__file__).resolve().parent.parent / 'client'
sys.path.insert(0, str(CLIENT))
import server  # noqa: E402

CHILD = r'''
import sys, time
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0, sys.argv[1])
import server
server.STOP_GRACE_S = float(sys.argv[3])
class Offline:
    def close(self): pass
class SlowServer(server.AgentServer):
    def ensure_connected(self): pass
    def _supervise(self): self.closing.wait()
    def dispatch(self, request, progress=None, cancel=None):
        time.sleep(request['args']['seconds'])
        return {'status': 'ok', 'result': {'slept': request['args']['seconds']}}
SlowServer(SimpleNamespace(state=Path(sys.argv[2]) / 'state.json', screen_off_when_done=False), client=Offline()).serve()
'''


class ServerStop(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix='vau'))
        self.options = SimpleNamespace(state=self.root / 'state.json')
        self.assertLess(len(str(self.root / 'server' / 'server.sock')), 104,
                        'the socket path is too long for AF_UNIX; set TMPDIR to a shorter directory')
        self.child = None

    def tearDown(self):
        if self.child and self.child.poll() is None:
            self.child.kill()
            self.child.wait()
        if self.child:
            self.child.stdout.close()
        shutil.rmtree(self.root, ignore_errors=True)

    def stop_during(self, seconds, grace):
        self.child = subprocess.Popen([sys.executable, '-I', '-B', '-c', CHILD, str(CLIENT), str(self.root), str(grace)],
                                      stdout=subprocess.PIPE, text=True)
        self.assertIn('listening', self.child.stdout.readline())
        out = {}

        def ask():
            try:
                out['reply'] = server.request(self.options, 'execute', {'seconds': seconds})
            except Exception as exc:
                out['error'] = exc
        caller = threading.Thread(target=ask)
        caller.start()
        time.sleep(.5)
        stopped = time.monotonic()
        self.child.send_signal(signal.SIGTERM)
        caller.join(30)
        self.assertFalse(caller.is_alive(), 'the client is still waiting')
        self.assertEqual(self.child.wait(15), 0)
        self.assertNotIn('error', out)
        return out['reply'], time.monotonic() - stopped

    def test_request_within_grace_gets_its_own_reply(self):
        reply, _ = self.stop_during(seconds=1.5, grace=5)
        self.assertEqual(reply, {'status': 'ok', 'result': {'slept': 1.5}})

    def test_request_past_grace_gets_stopping_reply(self):
        reply, waited = self.stop_during(seconds=30, grace=1)
        self.assertEqual(reply, server.SERVER_STOPPING)
        self.assertLess(waited, 10)


if __name__ == '__main__':
    unittest.main()
