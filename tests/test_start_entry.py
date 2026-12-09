"""Root launchers work from an unrelated working directory."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class StartEntryTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == 'win32', 'Windows source entry')
    def test_windows_root_entry_passes_options_to_real_gui(self):
        self.assertTrue((ROOT / 'start.pyw').is_file(), 'Provide a Windows entry at the project root')
        with tempfile.TemporaryDirectory(prefix='campus-entry-') as temporary:
            profile = Path(temporary) / '独立配置'
            result = subprocess.run([sys.executable, '-I', '-B', str(ROOT / 'start.pyw'),
                                     '--data-dir', str(profile), '--smoke-gui'],
                                    cwd=temporary, capture_output=True, text=True,
                                    encoding='utf-8', timeout=20)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue((profile / 'keepalive.log').is_file())

    def test_linux_source_entry_works_from_another_directory(self):
        self.assertTrue((ROOT / 'start.sh').is_file(), 'Provide a Linux entry at the project root')
        if sys.platform == 'win32':
            return  # Linux CI runs the shell; Windows still checks the deliverable exists.
        with tempfile.TemporaryDirectory(prefix='campus-entry-') as temporary:
            result = subprocess.run(['sh', str(ROOT / 'start.sh'), '--help'], cwd=temporary,
                                    capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn('launchd' if sys.platform == 'darwin' else 'portal-info', result.stdout)


if __name__ == '__main__':
    unittest.main()
