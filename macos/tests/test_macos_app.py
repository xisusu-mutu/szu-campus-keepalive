"""Start the extracted app on a fresh macOS CI runner, with an empty account."""
import json
import os
from pathlib import Path
import plistlib
import subprocess
import tempfile
import time
import unittest
import urllib.error
import urllib.request


@unittest.skipUnless(
    os.environ.get('CAMPUS_MACOS_APP_ZIP') and os.environ.get('GITHUB_ACTIONS') == 'true'
    and os.environ.get('RUNNER_OS') == 'macOS',
    'Requires the macOS app download on a fresh GitHub macOS runner')
class MacAppTests(unittest.TestCase):
    def test_extracted_app_connects_and_background_survives_interface_exit(self):
        home = Path.home()
        config = home / 'Library/Application Support/szu-campus-keepalive'
        state = home / 'Library/Logs/szu-campus-keepalive'
        agent = home / 'Library/LaunchAgents/io.github.xisusu-mutu.szu-campus-keepalive.plist'
        self.assertFalse(config.exists(), 'Use a fresh runner without an existing account')
        self.assertFalse(state.exists(), 'Use a fresh runner without existing runtime state')
        self.assertFalse(agent.exists(), 'Use a fresh runner without an existing service')
        processes = []
        endpoint = None
        token = None
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        def request(path, data=None):
            req = urllib.request.Request(
                endpoint + path, data=None if data is None else json.dumps(data).encode(),
                headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'})
            with opener.open(req, timeout=3) as response:
                return json.load(response)

        def wait_for(predicate, message):
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                try:
                    value = predicate()
                    if value:
                        return value
                except (OSError, ValueError, urllib.error.URLError):
                    pass
                time.sleep(0.25)
            self.fail(message)

        def connected():
            nonlocal endpoint, token
            info = json.loads((state / 'server.json').read_text())
            token = (config / 'ui.token').read_text().strip()
            endpoint = f"http://127.0.0.1:{info['port']}"
            return request('/api/state')

        def exited(pid):
            result = subprocess.run(['ps', '-p', str(pid), '-o', 'stat='], capture_output=True, text=True)
            return result.returncode != 0 or result.stdout.strip().startswith('Z')

        with tempfile.TemporaryDirectory(prefix='campus-app-') as temporary:
            subprocess.run(['ditto', '-x', '-k', os.environ['CAMPUS_MACOS_APP_ZIP'], temporary], check=True)
            bundle = Path(temporary) / 'SZU 校园网保活.app'
            executable = bundle / 'Contents/MacOS/SZUCampusKeepalive'
            subprocess.run(['codesign', '--verify', '--deep', '--strict', str(bundle)], check=True)
            subprocess.run(['lipo', str(executable), '-verify_arch', 'arm64', 'x86_64'], check=True)
            env = dict(os.environ)
            env.pop('CAMPUS_CONFIG_DIR', None)
            env.pop('CAMPUS_STATE_DIR', None)
            try:
                processes.append(subprocess.Popen([str(executable)], env=env))
                snapshot = wait_for(connected, 'The app did not connect to its bundled backend')
                self.assertIsNone(processes[-1].poll(), 'The native app exited during startup')
                self.assertEqual(snapshot['settings']['username'], '')
                self.assertFalse(snapshot['settings']['has_password'])
                self.assertIsNone(snapshot['result'])
                request('/api/stop', {})
                request('/api/autostart', {'enabled': True})
                snapshot = request('/api/state')
                self.assertTrue(snapshot['autostart']['enabled'])
                self.assertTrue(snapshot['keepalive_enabled'])
                self.assertEqual(snapshot['run_state'], 'stopped')
                with agent.open('rb') as stream:
                    self.assertTrue(plistlib.load(stream)['RunAtLoad'])
                request('/api/autostart', {'enabled': False})
                processes[-1].terminate()
                processes[-1].wait(timeout=10)
                self.assertTrue(request('/api/state')['keepalive_enabled'])
                pid = json.loads((state / 'server.json').read_text())['pid']
                request('/api/exit', {})
                wait_for(lambda: exited(pid), 'The background process did not exit')
                processes.append(subprocess.Popen([str(executable)], env=env))
                snapshot = wait_for(connected, 'The app could not restart its background process')
                self.assertIsNone(processes[-1].poll())
                self.assertTrue(snapshot['keepalive_enabled'])
                self.assertIsNone(snapshot['result'])
                self.assertNotEqual(json.loads((state / 'server.json').read_text())['pid'], pid)
            finally:
                if endpoint and token:
                    try:
                        request('/api/exit', {})
                    except (OSError, ValueError, urllib.error.URLError):
                        pass
                for process in processes:
                    if process.poll() is None:
                        process.terminate()
                        process.wait(timeout=10)
                if agent.exists():
                    subprocess.run(['launchctl', 'bootout', f'gui/{os.getuid()}', str(agent)],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    agent.unlink()
