"""Exercise native make.profile selection across Python, Lua and shell consumers."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SHARE = Path(__file__).resolve().parents[1]
LIB = SHARE / 'lib'
ROOT = SHARE.parents[3]
sys.path.insert(0, str(LIB))
import host_selection
import kernel_host
from host_selection import read_host

spec = importlib.util.spec_from_file_location('kitty_host_config', LIB / 'kitty/host_config.py')
kitty = importlib.util.module_from_spec(spec)
spec.loader.exec_module(kitty)


class HostSelectionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.etc_portage = self.root / 'etc/portage'
        self.etc_portage.mkdir(parents=True)
        self.profile = self.etc_portage / 'make.profile'
        self.profiles_hosts = self.root / 'usr/local/share/agentoo/portage/profiles/hosts'
        for name in ('test-host_2', 'startop', 'flattop', 'missing', '_test'):
            (self.profiles_hosts / name).mkdir(parents=True)
        (self.profiles_hosts / 'test-host_2/nested').mkdir()
        (self.profiles_hosts / 'not-a-dir').write_text('file\n')
        self.upstream = self.root / 'var/db/repos/gentoo/profiles/default/linux/amd64/23.0/desktop/systemd'
        self.upstream.mkdir(parents=True)
        self.other = self.root / 'other/profiles/hosts/test-host_2'
        self.other.mkdir(parents=True)
        self.set_profile('../../usr/local/share/agentoo/portage/profiles/hosts/test-host_2')
        self.adapter = self.root / 'host_selection.py'
        self.adapter.write_text(
            (LIB / 'host_selection.py').read_text()
            .replace("Path('/etc/portage/make.profile')", f'Path({str(self.profile)!r})')
            .replace("Path('/usr/local/share/agentoo/portage/profiles/hosts')",
                     f'Path({str(self.profiles_hosts)!r})')
        )
        patches = [
            patch.object(host_selection, 'PROFILE', self.profile),
            patch.object(host_selection, 'HOSTS_DIR', self.profiles_hosts),
            patch.dict(os.environ, XDG_CONFIG_HOME=str(self.root)),
        ]
        for active in patches:
            active.start()
            self.addCleanup(active.stop)
        self.hosts = self.root / 'hosts'
        self.hosts.mkdir()
        (self.hosts / 'test-host_2.conf').write_text('font_size 10\n')
        (self.hosts / 'test-host_2.lua').write_text('-- test host\n')

    def set_profile(self, target):
        if self.profile.is_symlink() or self.profile.is_file():
            self.profile.unlink()
        elif self.profile.is_dir():
            shutil.rmtree(self.profile)
        if target is None:
            return
        if target == 'DIR':
            self.profile.mkdir()
            return
        self.profile.symlink_to(target)

    def test_python_consumers_share_native_symlink_resolution_and_fallback_policy(self):
        outside_file = self.root / 'outside-file'
        outside_file.write_text('not a profile\n')
        valid = (
            '../../usr/local/share/agentoo/portage/profiles/hosts/test-host_2',
            str(self.profiles_hosts / 'test-host_2'),
        )
        fallback = (
            None,
            str(self.upstream),
            str(self.other),
        )
        broken = (
            'DIR',
            '../../usr/local/share/agentoo/portage/profiles/hosts/deleted-host',
            str(self.profiles_hosts),
            str(self.profiles_hosts / 'test-host_2/nested'),
            str(self.profiles_hosts / 'not-a-dir'),
            str(self.profiles_hosts / '_test'),
            str(outside_file),
        )
        for target in (*valid, *fallback, *broken):
            self.set_profile(target)
            for read in (read_host, kernel_host.selected_host):
                with self.subTest(target=target, consumer=read):
                    if target in valid:
                        self.assertEqual(read(), 'test-host_2')
                    else:
                        with self.assertRaisesRegex(ValueError, 'select an Agentoo host profile'):
                            read()
            for read, expected_valid, expected_fallback in (
                (lambda: read_host(required=False), 'test-host_2', None),
                (lambda: kitty.host_config(self.hosts), 'font_size 10\n', ''),
            ):
                with self.subTest(target=target, optional_consumer=read):
                    if target in valid:
                        self.assertEqual(read(), expected_valid)
                    elif target in fallback:
                        self.assertEqual(read(), expected_fallback)
                    else:
                        with self.assertRaisesRegex(ValueError, 'select an Agentoo host profile'):
                            read()

    def test_cli_strict_and_optional_modes(self):
        for args, target, status, stdout, stderr in (
            ([], None, 1, '', '(unset)'),
            ([], '../../usr/local/share/agentoo/portage/profiles/hosts/ghost', 1, '', 'broken symlink'),
            (['--optional'], None, 0, '', ''),
            (['--optional'], str(self.upstream), 0, '', ''),
            (['--optional'], '../../usr/local/share/agentoo/portage/profiles/hosts/test-host_2', 0, 'test-host_2\n', ''),
            (['--optional'], '../../usr/local/share/agentoo/portage/profiles/hosts/ghost', 1, '', 'broken symlink'),
            (['--unknown'], None, 2, '', 'Usage:'),
        ):
            self.set_profile(target)
            with self.subTest(args=args, target=target):
                result = subprocess.run([sys.executable, str(self.adapter), *args],
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, status, result.stderr)
                self.assertEqual(result.stdout, stdout)
                if stderr:
                    self.assertIn(stderr, result.stderr)

    def test_missing_fragments_and_explicit_kernel_target(self):
        self.set_profile('../../usr/local/share/agentoo/portage/profiles/hosts/missing')
        self.assertEqual(kitty.host_config(self.hosts), '')
        with patch.object(kernel_host, 'HOSTS', self.hosts):
            with self.assertRaisesRegex(RuntimeError, 'no kernel profile'):
                kernel_host.read_profile()
        self.set_profile(None)
        self.assertEqual(kernel_host.selected_host('test-host_2'), 'test-host_2')

    def test_dracut_uses_selected_profile_falls_back_on_non_agentoo_and_stops_on_broken(self):
        source = (ROOT / 'etc/dracut.conf.d/startop.conf').read_text().replace(
            '/usr/local/share/agentoo/lib/host_selection.py', str(self.adapter))
        fragment = self.root / 'dracut.conf'
        fragment.write_text(source)
        for target, drivers, status in (
            ('../../usr/local/share/agentoo/portage/profiles/hosts/startop', ' i915 ', 0),
            ('../../usr/local/share/agentoo/portage/profiles/hosts/flattop', '', 0),
            (None, '', 0),
            (str(self.upstream), '', 0),
            ('../../usr/local/share/agentoo/portage/profiles/hosts/ghost', '', 1),
        ):
            self.set_profile(target)
            result = subprocess.run(['bash', '-c', 'source "$1" || exit $?; printf "%s" "${force_drivers:-}"',
                                     'test', str(fragment)], capture_output=True, text=True)
            with self.subTest(target=target):
                self.assertEqual(result.returncode, status, result.stderr)
                self.assertEqual(result.stdout, drivers)

    @unittest.skipUnless(shutil.which('lua'), 'Lua interpreter required')
    def test_native_lua_reader_uses_the_same_adapter(self):
        source = (ROOT / 'etc/xdg/hypr/hyprland.lua').read_text().replace(
            '/usr/local/share/agentoo/lib/host_selection.py', str(self.adapter)).replace(
            '/etc/xdg/hypr/hosts/', str(self.hosts) + '/')
        config = self.root / 'hyprland.lua'
        config.write_text(source)
        harness = self.root / 'load.lua'
        harness.write_text('hl={animation=function() end}; require=function(path) print(path) end; '
                           'dofile(' + json.dumps(str(config)) + ')')
        valid = ('../../usr/local/share/agentoo/portage/profiles/hosts/test-host_2',
                 str(self.profiles_hosts / 'test-host_2'))
        fallback = (None, str(self.upstream))
        broken = ('../../usr/local/share/agentoo/portage/profiles/hosts/ghost',
                  str(self.profiles_hosts / '_test'))
        for target in (*valid, *fallback, *broken):
            self.set_profile(target)
            result = subprocess.run(['lua', str(harness)], capture_output=True, text=True, timeout=10)
            with self.subTest(target=target):
                self.assertEqual(result.returncode == 0, target not in broken, result.stderr)
                if target in valid:
                    self.assertIn(str(self.hosts / 'test-host_2.lua'), result.stdout)
                elif target in fallback:
                    self.assertNotIn(str(self.hosts), result.stdout)
                else:
                    self.assertIn('could not determine the selected Agentoo host profile', result.stderr)


if __name__ == '__main__':
    unittest.main()
