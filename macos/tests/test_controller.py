"""Exercise macOS autostart through its HTTP API, without campus network calls."""
import json
import contextlib
import io
from pathlib import Path
import sys
import threading
import urllib.error
import urllib.request
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_macos import FakeKeychain, FakeRunner, MacTestCase
import campus_core as core
import campus_macos as app
import platform_macos as pm


class Worker:
    def __init__(self, settings, emit, once=False, allow_login=True):
        self.emit, self.once = emit, once
        self.started = False

    def start(self):
        self.started = True

    def check_now(self):
        pass

    def stop(self):
        pass

    def finish(self):
        self.emit('done', None)


class AutostartControllerTests(MacTestCase):
    def setUp(self):
        super().setUp()
        self.store = pm.MacSettingsStore(self.paths, FakeKeychain())
        self.store.save(core.Settings(username='test-user', password='test-password'))
        self.startup = pm.AutoStart(self.paths, FakeRunner(loaded=False))
        self.startup.install(Path(app.__file__), Path(sys.executable), 8765)
        self.controller = self.new_controller()
        self.controller.stop()
        self.server = app.LocalServer(('127.0.0.1', 0), self.controller, 'test-token', threading.Event())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.thread.join(timeout=3)
        self.server.server_close()
        super().tearDown()

    def new_controller(self):
        return app.Controller(self.store, self.startup, self.paths, worker_factory=Worker)

    def toggle(self, enabled):
        request = urllib.request.Request(
            f'http://127.0.0.1:{self.server.server_port}/api/autostart',
            data=json.dumps({'enabled': enabled}).encode(),
            headers={'Authorization': 'Bearer test-token', 'Content-Type': 'application/json'})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(request, timeout=5) as response:
            self.assertEqual(response.status, 200)

    def test_enabling_after_stop_starts_keepalive_and_remembers_it(self):
        self.toggle(True)
        self.assertEqual(self.controller.snapshot()['run_state'], 'checking')
        self.assertTrue(self.controller.worker.started)
        self.assertFalse(self.controller.worker.once)
        self.assertTrue(self.new_controller().desired_running)

    def test_enabling_without_credentials_logs_and_remembers_request(self):
        self.controller.save_settings({'username': '', 'clear_password': True})
        self.toggle(True)
        self.assertTrue(self.new_controller().desired_running)
        self.assertIsNone(self.controller.worker)
        self.assertTrue(any('账号' in line['message'] and '密码' in line['message']
                            for line in self.controller.logs))

    def test_disabling_autostart_does_not_stop_current_keepalive(self):
        self.controller.start()
        worker = self.controller.worker
        self.toggle(False)
        self.assertIs(self.controller.worker, worker)
        self.assertEqual(self.controller.state, 'checking')
        self.assertTrue(self.new_controller().desired_running)

    def test_failed_registration_leaves_keepalive_paused(self):
        with mock.patch.object(self.startup, 'set_enabled', side_effect=ValueError('安装失败')):
            with self.assertRaises(urllib.error.HTTPError) as caught:
                self.toggle(True)
        self.assertEqual(caught.exception.code, 400)
        self.assertFalse(self.new_controller().desired_running)
        self.assertIsNone(self.controller.worker)

    def test_enabling_during_one_check_starts_continuous_work_after_it_finishes(self):
        self.controller.check_now()
        worker = self.controller.worker
        self.toggle(True)
        self.assertIs(self.controller.worker, worker)
        worker.finish()
        self.assertIsNotNone(self.controller.worker)
        self.assertFalse(self.controller.worker.once)
        self.assertTrue(self.controller.worker.started)

    def test_enabling_while_stopping_resumes_after_current_worker_finishes(self):
        self.controller.start()
        worker = self.controller.worker
        self.controller.stop()
        self.toggle(True)
        self.assertIs(self.controller.worker, worker)
        worker.finish()
        self.assertIsNotNone(self.controller.worker)
        self.assertFalse(self.controller.worker.once)

    def test_explicit_stop_cancels_pending_autostart_start(self):
        self.controller.check_now()
        worker = self.controller.worker
        self.toggle(True)
        self.controller.stop()
        worker.finish()
        self.assertIsNone(self.controller.worker)
        self.assertFalse(self.new_controller().desired_running)

    def test_cli_enabling_uses_running_controller_to_resume_keepalive(self):
        pm.atomic_private_write(self.paths.state / 'server.json',
                                json.dumps({'port': self.server.server_port}).encode())
        pm.atomic_private_write(self.paths.config / 'ui.token', b'test-token')
        with mock.patch.object(app.sys, 'platform', 'darwin'), \
             mock.patch.object(app.Paths, 'default', return_value=self.paths), \
             mock.patch.object(app, 'AutoStart', return_value=self.startup), \
             contextlib.redirect_stdout(io.StringIO()):
            app.main(['autostart', 'on'])
        self.assertEqual(self.controller.state, 'checking')
        self.assertTrue(self.new_controller().desired_running)
