"""Offline tests for the macOS adapter: no launchctl, Keychain or network is touched."""
from pathlib import Path
import os
import plistlib
import subprocess
import sys
import tempfile
import unittest

MACOS = Path(__file__).resolve().parents[1]
ROOT = MACOS.parent
sys.path.insert(0, str(MACOS))
sys.path.insert(0, str(ROOT / 'outputs'))

import campus_core as core  # noqa: E402
import platform_macos as pm  # noqa: E402
import desktop_macos as dm  # noqa: E402


class FakeKeychain:
    def __init__(self):
        self.items = {}

    def get(self, account):
        return self.items.get(account)

    def set(self, account, password):
        self.items[account] = password

    def delete(self, account):
        self.items.pop(account, None)


class FakeRunner:
    def __init__(self, loaded=True, running=True):
        self.loaded, self.running, self.calls = loaded, running, []

    def __call__(self, arguments, **kwargs):
        self.calls.append(arguments)
        if arguments[:2] == ['launchctl', 'print']:
            out = '\tstate = running\n' if self.running else '\tstate = not running\n'
            return subprocess.CompletedProcess(arguments, 0 if self.loaded else 113, out, '')
        return subprocess.CompletedProcess(arguments, 0, '', '')


class MacTestCase(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='campus-macos-')
        base = Path(self.temporary.name)
        self.paths = pm.Paths(base / 'config', base / 'state', base / 'LaunchAgents' / (pm.LABEL + '.plist'))

    def tearDown(self):
        self.temporary.cleanup()


class SettingsStoreTests(MacTestCase):
    def test_password_goes_to_keychain_not_disk(self):
        keychain = FakeKeychain()
        store = pm.MacSettingsStore(self.paths, keychain)
        store.save(core.Settings(username='2020123456', password='秘密 pw', interval_minutes=5, mode='dorm'))
        raw = (self.paths.config / 'settings.json').read_bytes()
        self.assertNotIn('秘密'.encode(), raw)
        self.assertEqual(oct((self.paths.config / 'settings.json').stat().st_mode & 0o777), '0o600')
        self.assertEqual(keychain.items, {'2020123456': '秘密 pw'})
        loaded = store.load()
        self.assertEqual((loaded.username, loaded.password, loaded.interval_minutes, loaded.mode),
                         ('2020123456', '秘密 pw', 5, 'dorm'))

    def test_changing_account_removes_old_keychain_item(self):
        keychain = FakeKeychain()
        store = pm.MacSettingsStore(self.paths, keychain)
        store.save(core.Settings(username='old', password='a'))
        store.save(core.Settings(username='new', password='b'))
        self.assertEqual(keychain.items, {'new': 'b'})

    def test_missing_file_gives_defaults(self):
        self.assertEqual(pm.MacSettingsStore(self.paths, FakeKeychain()).load(), core.Settings())


class LaunchAgentTests(MacTestCase):
    def install(self, runner, enable=None):
        startup = pm.AutoStart(self.paths, runner)
        startup.install(Path(MACOS / 'campus_macos.py'), Path(sys.executable), 8765, enable=enable)
        return startup

    def test_plist_runs_daemon_with_private_dirs(self):
        self.install(FakeRunner(loaded=False))
        with self.paths.agent.open('rb') as stream:
            data = plistlib.load(stream)
        self.assertEqual(data['Label'], pm.LABEL)
        self.assertTrue(data[pm.PLIST_MARKER])
        self.assertEqual(data['ProgramArguments'][-4:], ['run', '--port', '8765', '--autostart'])
        self.assertEqual(data['EnvironmentVariables']['CAMPUS_CONFIG_DIR'], str(self.paths.config))
        self.assertFalse(data['RunAtLoad'])
        self.assertNotIn('SuccessfulExit', data['KeepAlive'])  # would force RunAtLoad

    def test_toggle_rewrites_run_at_load_without_reloading(self):
        runner = FakeRunner()
        startup = self.install(runner)
        runner.calls.clear()
        self.assertTrue(startup.set_enabled(True)['boot_enabled'])
        self.assertFalse(any(c[1] in ('bootout', 'bootstrap', 'kickstart') for c in runner.calls))
        self.assertFalse(startup.set_enabled(False)['enabled'])

    def test_reinstall_keeps_previous_autostart_choice(self):
        startup = self.install(FakeRunner(), enable=True)
        startup = self.install(FakeRunner())
        self.assertTrue(startup.status(refresh=True)['enabled'])

    def test_refuses_foreign_agent(self):
        self.paths.agent.parent.mkdir(parents=True)
        self.paths.agent.write_bytes(plistlib.dumps({'Label': pm.LABEL}))
        with self.assertRaises(ValueError):
            self.install(FakeRunner())

    def test_status_when_not_installed(self):
        status = pm.AutoStart(self.paths, FakeRunner()).status()
        self.assertEqual((status['installed'], status['state']), (False, 'not-installed'))


class DesktopTests(MacTestCase):
    def test_launcher_quotes_paths(self):
        text = dm.launcher_script(Path("/tmp/a b/it's/campus_macos.py"), Path('/usr/bin/python3'), self.paths)
        self.assertIn("'/tmp/a b/it'\"'\"'s/campus_macos.py' open", text)
        with self.assertRaises(ValueError):
            dm.launcher_script(Path('/tmp/x\ny.py'), Path('/usr/bin/python3'), self.paths)

    def test_app_bundle_install_and_uninstall(self):
        target = Path(self.temporary.name) / 'Applications'
        bundle = dm.install_app(MACOS / 'campus_macos.py', Path(sys.executable), self.paths, target)
        with (bundle / 'Contents/Info.plist').open('rb') as stream:
            info = plistlib.load(stream)
        self.assertEqual(info['CFBundleExecutable'], 'launcher')
        self.assertTrue(os.access(bundle / 'Contents/MacOS/launcher', os.X_OK))
        dm.install_app(MACOS / 'campus_macos.py', Path(sys.executable), self.paths, target)  # idempotent
        self.assertTrue(dm.uninstall_app(target))
        self.assertFalse(bundle.exists())

    def test_open_panel_starts_service_then_opens_browser(self):
        code = 'A' * 43
        replies = [dm.BackendUnavailable('down'), {'app': pm.APP_NAME, 'port': 8765, 'code': code}]

        def request(*args, **kwargs):
            reply = replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return reply

        class Startup:
            started = False

            def start_service(self, no_block=False):
                Startup.started = no_block

        opened = []
        dm.open_panel(self.paths, Startup(), request, opener=lambda url: opened.append(url) or True,
                      pause=lambda _: None)
        self.assertTrue(Startup.started)
        self.assertEqual(opened, ['http://127.0.0.1:8765/#launch=' + code])


if __name__ == '__main__':
    unittest.main()
