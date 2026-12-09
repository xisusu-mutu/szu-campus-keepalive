"""macOS persistence, Keychain password storage, instance lock and launchd agent.

No third-party packages: the password lives in the user's login Keychain
(Security.framework via ctypes); everything else is a 600-mode JSON file.
"""
from __future__ import annotations

import ctypes
import ctypes.util
from dataclasses import dataclass
import json
import os
from pathlib import Path
import plistlib
import secrets
import stat
import subprocess
import sys
import tempfile
import threading
import time

if not (Path(__file__).resolve().parent / 'campus_core.py').is_file():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'outputs'))
from campus_core import Settings

APP_NAME = 'szu-campus-keepalive'
LABEL = 'io.github.xisusu-mutu.szu-campus-keepalive'
KEYCHAIN_SERVICE = APP_NAME
PLIST_MARKER = 'SZUCampusKeepaliveManaged'


@dataclass(frozen=True)
class Paths:
    config: Path
    state: Path
    agent: Path

    @classmethod
    def default(cls):
        home = Path.home()
        config = Path(os.environ.get('CAMPUS_CONFIG_DIR') or home / 'Library/Application Support' / APP_NAME)
        state = Path(os.environ.get('CAMPUS_STATE_DIR') or home / 'Library/Logs' / APP_NAME)
        if not config.is_absolute() or not state.is_absolute():
            raise ValueError('CAMPUS_CONFIG_DIR 和 CAMPUS_STATE_DIR 必须是绝对路径。')
        return cls(config, state, home / 'Library/LaunchAgents' / (LABEL + '.plist'))


# ---------------------------------------------------------------- private files

def private_directory(path: Path):
    path = Path(path)
    if path.is_symlink():
        raise ValueError('私人数据目录不能是符号链接。')
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.stat()
    if not stat.S_ISDIR(info.st_mode):
        raise ValueError('私人数据路径不是目录。')
    if info.st_uid != os.getuid():
        raise ValueError('私人数据目录不属于当前用户。')
    path.chmod(0o700)


def read_private(path: Path, limit=131072) -> bytes:
    """Refuse symlinks, non-owned files, loose permissions and oversized data."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise ValueError('私人配置不是普通文件。')
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError('私人配置须属于当前用户且权限为 600。')
        data = stream.read(limit + 1)
        if len(data) > limit:
            raise ValueError('私人配置文件过大。')
        return data


def atomic_private_write(path: Path, data: bytes):
    private_directory(path.parent)
    if path.is_symlink():
        raise ValueError('拒绝覆盖符号链接。')
    fd, temporary = tempfile.mkstemp(prefix='.' + path.name + '.', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def private_secret(path: Path, factory) -> bytes:
    private_directory(path.parent)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return read_private(path, 256).strip()
    data = factory()
    with os.fdopen(fd, 'wb') as stream:
        stream.write(data + b'\n')
        stream.flush()
        os.fsync(stream.fileno())
    return data


def management_token(paths: Paths) -> str:
    token = private_secret(paths.config / 'ui.token', lambda: secrets.token_urlsafe(32).encode())
    if len(token) != 43 or any(chr(c) not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_' for c in token):
        raise ValueError('管理令牌文件无效。')
    return token.decode('ascii')


def validate_settings(settings: Settings):
    if not isinstance(settings.username, str) or len(settings.username) > 256:
        raise ValueError('账号格式无效或过长。')
    if not isinstance(settings.password, str) or len(settings.password) > 4096:
        raise ValueError('密码格式无效或过长。')
    if not isinstance(settings.mode, str):
        raise ValueError('认证区域无效。')
    settings.validate()


# ---------------------------------------------------------------- Keychain

class Keychain:
    """Generic-password items in the login Keychain via SecItem* (no argv leaks)."""
    errSecSuccess, errSecItemNotFound, errSecDuplicateItem = 0, -25300, -25299

    def __init__(self, service=KEYCHAIN_SERVICE):
        self.service = service
        cf = ctypes.CDLL(ctypes.util.find_library('CoreFoundation'))
        sec = ctypes.CDLL(ctypes.util.find_library('Security'))
        vp = ctypes.c_void_p
        cf.CFStringCreateWithBytes.restype = vp
        cf.CFStringCreateWithBytes.argtypes = [vp, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32, ctypes.c_bool]
        cf.CFDataCreate.restype = vp
        cf.CFDataCreate.argtypes = [vp, ctypes.c_char_p, ctypes.c_long]
        cf.CFDataGetLength.restype = ctypes.c_long
        cf.CFDataGetLength.argtypes = [vp]
        cf.CFDataGetBytePtr.restype = ctypes.POINTER(ctypes.c_char)
        cf.CFDataGetBytePtr.argtypes = [vp]
        cf.CFDictionaryCreate.restype = vp
        cf.CFDictionaryCreate.argtypes = [vp, ctypes.POINTER(vp), ctypes.POINTER(vp), ctypes.c_long, vp, vp]
        cf.CFRelease.argtypes = [vp]
        for name in ('SecItemAdd', 'SecItemCopyMatching'):
            getattr(sec, name).restype = ctypes.c_int32
            getattr(sec, name).argtypes = [vp, ctypes.POINTER(vp)]
        sec.SecItemUpdate.restype = ctypes.c_int32
        sec.SecItemUpdate.argtypes = [vp, vp]
        sec.SecItemDelete.restype = ctypes.c_int32
        sec.SecItemDelete.argtypes = [vp]
        self.cf, self.sec = cf, sec

        def const(lib, name):
            return vp.in_dll(lib, name).value
        self.k = {name: const(sec, name) for name in (
            'kSecClass', 'kSecClassGenericPassword', 'kSecAttrService', 'kSecAttrAccount',
            'kSecValueData', 'kSecReturnData', 'kSecMatchLimit', 'kSecMatchLimitOne')}
        self.k['true'] = const(cf, 'kCFBooleanTrue')
        self.key_callbacks = ctypes.addressof(ctypes.c_char.in_dll(cf, 'kCFTypeDictionaryKeyCallBacks'))
        self.value_callbacks = ctypes.addressof(ctypes.c_char.in_dll(cf, 'kCFTypeDictionaryValueCallBacks'))

    def _string(self, text):
        data = text.encode('utf-8')
        return self.cf.CFStringCreateWithBytes(None, data, len(data), 0x08000100, False)

    def _dict(self, pairs):
        n = len(pairs)
        keys = (ctypes.c_void_p * n)(*[k for k, _ in pairs])
        values = (ctypes.c_void_p * n)(*[v for _, v in pairs])
        return self.cf.CFDictionaryCreate(None, keys, values, n, self.key_callbacks, self.value_callbacks)

    def _query(self, account, owned, extra=()):
        service, account_ref = self._string(self.service), self._string(account)
        owned += [service, account_ref]
        return [(self.k['kSecClass'], self.k['kSecClassGenericPassword']),
                (self.k['kSecAttrService'], service), (self.k['kSecAttrAccount'], account_ref), *extra]

    def _release(self, owned):
        for item in owned:
            if item:
                self.cf.CFRelease(item)

    def get(self, account) -> str | None:
        owned = []
        try:
            query = self._dict(self._query(account, owned, [
                (self.k['kSecReturnData'], self.k['true']),
                (self.k['kSecMatchLimit'], self.k['kSecMatchLimitOne'])]))
            owned.append(query)
            result = ctypes.c_void_p()
            code = self.sec.SecItemCopyMatching(query, ctypes.byref(result))
            if code == self.errSecItemNotFound:
                return None
            if code != self.errSecSuccess:
                raise ValueError(f'无法读取钥匙串中的密码（OSStatus {code}）；请在弹窗中允许访问。')
            owned.append(result.value)
            length = self.cf.CFDataGetLength(result.value)
            return ctypes.string_at(self.cf.CFDataGetBytePtr(result.value), length).decode('utf-8')
        finally:
            self._release(owned)

    def set(self, account, password):
        owned = []
        try:
            raw = password.encode('utf-8')
            data = self.cf.CFDataCreate(None, raw, len(raw))
            owned.append(data)
            query = self._dict(self._query(account, owned))
            owned.append(query)
            change = self._dict([(self.k['kSecValueData'], data)])
            owned.append(change)
            code = self.sec.SecItemUpdate(query, change)
            if code == self.errSecItemNotFound:
                add = self._dict(self._query(account, owned, [(self.k['kSecValueData'], data)]))
                owned.append(add)
                code = self.sec.SecItemAdd(add, None)
            if code != self.errSecSuccess:
                raise ValueError(f'无法把密码写入钥匙串（OSStatus {code}）。')
        finally:
            self._release(owned)

    def delete(self, account):
        owned = []
        try:
            query = self._dict(self._query(account, owned))
            owned.append(query)
            code = self.sec.SecItemDelete(query)
            if code not in (self.errSecSuccess, self.errSecItemNotFound):
                raise ValueError(f'无法删除钥匙串中的密码（OSStatus {code}）。')
        finally:
            self._release(owned)


class MacSettingsStore:
    """settings.json holds everything except the password, which is in Keychain."""
    def __init__(self, paths: Paths, keychain=None):
        self.paths = paths
        self.path = paths.config / 'settings.json'
        self._keychain = keychain

    @property
    def keychain(self):
        if self._keychain is None:
            self._keychain = Keychain()
        return self._keychain

    def load(self) -> Settings:
        try:
            raw = read_private(self.path)
        except FileNotFoundError:
            return Settings()
        try:
            obj = json.loads(raw)
            if not isinstance(obj, dict) or obj.get('version') != 1:
                raise ValueError()
            username = obj['username']
            password = (self.keychain.get(username) or '') if username else ''
            value = Settings(username=username, password=password,
                             interval_minutes=obj['interval_minutes'], mode=obj['mode'])
            validate_settings(value)
            return value
        except ValueError as exc:
            if '钥匙串' in str(exc):
                raise
            raise ValueError('macOS 配置无法读取，请检查 settings.json 及文件权限。') from None
        except (TypeError, KeyError, AttributeError, OSError):
            raise ValueError('macOS 配置无法读取，请检查 settings.json 及文件权限。') from None

    def save(self, settings: Settings):
        validate_settings(settings)
        previous = None
        try:
            previous = json.loads(read_private(self.path)).get('username')
        except (OSError, ValueError, AttributeError):
            pass
        if settings.username:
            if settings.password:
                self.keychain.set(settings.username, settings.password)
            else:
                self.keychain.delete(settings.username)
        if previous and previous != settings.username:
            try:
                self.keychain.delete(previous)
            except ValueError:
                pass
        obj = {'version': 1, 'username': settings.username,
               'interval_minutes': settings.interval_minutes, 'mode': settings.mode}
        atomic_private_write(self.path, json.dumps(obj, ensure_ascii=False, indent=2).encode())


# ---------------------------------------------------------------- instance lock

class InstanceLock:
    def __init__(self, path: Path):
        import fcntl
        private_directory(path.parent)
        self.fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            info = os.fstat(self.fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
                raise ValueError('实例锁文件不安全。')
            os.fchmod(self.fd, 0o600)
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(self.fd)
            self.fd = None
            raise ValueError('同一用户的数据目录已有实例运行，请用网页面板或 status 命令。') from None
        except Exception:
            os.close(self.fd)
            self.fd = None
            raise

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None


# ---------------------------------------------------------------- launchd agent

def agent_plist(script: Path, executable: Path, paths: Paths, port: int, run_at_load: bool) -> bytes:
    return plistlib.dumps({
        'Label': LABEL,
        PLIST_MARKER: True,
        'ProgramArguments': [str(executable), '-B', str(script), 'run', '--port', str(port), '--autostart'],
        'WorkingDirectory': str(script.parent),
        'EnvironmentVariables': {'CAMPUS_CONFIG_DIR': str(paths.config),
                                 'CAMPUS_STATE_DIR': str(paths.state),
                                 'PYTHONUNBUFFERED': '1', 'PYTHONDONTWRITEBYTECODE': '1'},
        'RunAtLoad': run_at_load,
        # Restart only after a crash; "退出后台程序" exits cleanly and stays stopped.
        'KeepAlive': {'Crashed': True},
        'ThrottleInterval': 10,
        'ProcessType': 'Standard',
        'Umask': 0o077,
        'StandardOutPath': str(paths.state / 'launchd.out.log'),
        'StandardErrorPath': str(paths.state / 'launchd.err.log'),
    })


class AutoStart:
    """Login autostart = RunAtLoad in our LaunchAgent; launchctl starts it on demand."""
    def __init__(self, paths: Paths, runner=subprocess.run):
        self.paths, self.runner = paths, runner
        self._lock = threading.RLock()
        self._cached, self._checked = None, 0.0

    @property
    def domain(self):
        return f'gui/{os.getuid()}'

    @property
    def target(self):
        return f'{self.domain}/{LABEL}'

    def command(self, arguments, require_success=True):
        try:
            result = self.runner(arguments, capture_output=True, text=True, timeout=12)
        except (OSError, subprocess.TimeoutExpired):
            raise ValueError('无法调用 launchctl；请在已登录的 macOS 图形会话中操作。') from None
        if require_success and result.returncode != 0:
            raise ValueError('launchctl 操作失败：' + (result.stderr or result.stdout).strip()[:300])
        return result

    def read_plist(self):
        agent = self.paths.agent
        try:
            if agent.is_symlink() or not agent.is_file():
                return None
            with agent.open('rb') as stream:
                data = plistlib.load(stream)
            return data if isinstance(data, dict) and data.get(PLIST_MARKER) is True else None
        except (OSError, plistlib.InvalidFileException, ValueError):
            return None

    def require_service(self):
        if self.read_plist() is None:
            raise ValueError('尚未安装后台服务，请在程序目录运行 sh start.sh。')

    def loaded(self):
        return self.command(['launchctl', 'print', self.target], False).returncode == 0

    def bootstrap(self):
        result = self.command(['launchctl', 'bootstrap', self.domain, str(self.paths.agent)], False)
        if result.returncode != 0 and not self.loaded():
            raise ValueError('launchctl 无法加载后台服务：' + (result.stderr or result.stdout).strip()[:300])

    def start_service(self, no_block=False):
        with self._lock:
            self.require_service()
            if not self.loaded():
                self.bootstrap()
            if no_block:
                # kickstart waits out launchd's respawn throttle; the opener polls instead.
                try:
                    subprocess.Popen(['launchctl', 'kickstart', self.target], stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     start_new_session=True, close_fds=True)
                except OSError:
                    raise ValueError('无法调用 launchctl；请在已登录的 macOS 图形会话中操作。') from None
            else:
                self.command(['launchctl', 'kickstart', self.target])
            self._cached = None

    def status(self, refresh=False):
        with self._lock:
            if not refresh and self._cached is not None and time.monotonic() - self._checked < 5:
                return dict(self._cached)
            data = self.read_plist()
            value = {'installed': data is not None, 'enabled': False, 'linger': True,
                     'boot_enabled': False, 'state': 'not-installed', 'active': 'inactive', 'error': ''}
            if data is not None:
                try:
                    enabled = data.get('RunAtLoad') is True
                    printed = self.command(['launchctl', 'print', self.target], False)
                    active = 'unloaded'
                    if printed.returncode == 0:
                        active = 'active' if '\tstate = running' in printed.stdout or 'state = running' in printed.stdout else 'inactive'
                    value.update({'enabled': enabled, 'boot_enabled': enabled,
                                  'state': 'enabled' if enabled else 'disabled', 'active': active})
                except ValueError as exc:
                    value.update({'state': 'unknown', 'active': 'unknown', 'error': str(exc)})
            self._cached, self._checked = value, time.monotonic()
            return dict(value)

    def set_enabled(self, enabled: bool):
        if type(enabled) is not bool:
            raise ValueError('开机启动开关必须是布尔值。')
        with self._lock:
            data = self.read_plist()
            if data is None:
                raise ValueError('尚未安装后台服务，请在程序目录运行 sh start.sh。')
            # Rewrite the file only; launchd reads RunAtLoad again at next login,
            # so the running agent (possibly this very process) is not restarted.
            data['RunAtLoad'] = enabled
            self._write(plistlib.dumps(data))
            value = self.status(refresh=True)
            if value['error'] or value['enabled'] != enabled:
                raise ValueError('启动项状态回读不匹配，请检查 ~/Library/LaunchAgents。')
            return value

    def _write(self, data: bytes):
        agent = self.paths.agent
        agent.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix='.campus-agent-', suffix='.plist', dir=agent.parent)
        try:
            with os.fdopen(fd, 'wb') as stream:
                os.fchmod(stream.fileno(), 0o644)
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, agent)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def install(self, script: Path, executable: Path, port: int, enable=None):
        agent = self.paths.agent
        existing = self.read_plist()
        if agent.is_symlink() or (agent.exists() and existing is None):
            raise ValueError('同名 LaunchAgent 已存在且不属于本安装器；未覆盖。')
        run_at_load = bool(existing and existing.get('RunAtLoad')) if enable is None else enable
        private_directory(self.paths.state)
        # Keep a virtualenv's python path; resolve() would follow its symlink out of the venv.
        self._write(agent_plist(script.resolve(), executable.absolute(), self.paths, port, run_at_load))
        if self.loaded():
            self.command(['launchctl', 'bootout', self.target], False)
            for _ in range(40):
                if not self.loaded():
                    break
                time.sleep(0.25)
        self.bootstrap()
        self._cached = None

    def uninstall(self):
        with self._lock:
            if self.read_plist() is None:
                return False
            if self.loaded():
                self.command(['launchctl', 'bootout', self.target], False)
                for _ in range(40):
                    if not self.loaded():
                        break
                    time.sleep(0.25)
            self.paths.agent.unlink()
            self._cached = None
            return True
