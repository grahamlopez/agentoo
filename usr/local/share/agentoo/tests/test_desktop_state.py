"""Combined appearance imports, using disposable files."""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from desktop_fixtures import appearance_loader

SHARE = Path(__file__).resolve().parents[1]
ROOT = SHARE.parents[3]
sys.path.insert(0, str(SHARE / 'lib'))
from desktop import common, state
from desktop import effects
from desktop import blur
from desktop import transparency

spec = importlib.util.spec_from_loader('state_desktop', importlib.machinery.SourceFileLoader(
    'state_desktop', str(ROOT / 'usr/local/bin/agentoo-desktop')))
desktop = importlib.util.module_from_spec(spec)
spec.loader.exec_module(desktop)


class DesktopStateTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='agentoo-state-test-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.directory = self.root / 'agentoo'
        self.path = self.directory / 'appearance.json'
        self.file = self.root / 'theme.json'
        self.parser = desktop.build_parser()
        for manager in (
            patch.dict(os.environ, XDG_STATE_HOME=str(self.root), HYPRLAND_INSTANCE_SIGNATURE='test'),
            patch.object(effects, 'hyprctl', return_value='ready'),
            patch.object(effects, 'reload_settings'),
            patch.object(blur, 'require_integration'),
            patch.object(blur, 'reload_saved'), patch.object(transparency, 'require_integration'),
            patch.object(state, 'window_rule_conflicts', return_value=[]),
            patch.object(transparency, 'kitty_defaults', return_value=[1, True, ['/usr/local/share/agentoo/lib/kitty/transparency.py']]),
        ):
            manager.start()
            self.addCleanup(manager.stop)

    def apply(self, *tokens):
        args = self.parser.parse_args(tokens)
        with contextlib.redirect_stderr(io.StringIO()):
            return state.update(args, self.path, self.parser)

    def save_import(self, data):
        self.file.write_text(json.dumps(data))

    def test_top_level_import_merges_all_sections_with_one_write_and_reload(self):
        self.directory.mkdir()
        self.path.write_text(json.dumps({'gaps': {'inner': 4, 'outer': 8}, 'borders': {'width': 2},
                                        'transparency': {'kitty': {'focused': 5}}}))
        self.save_import({'gaps': {'inner': 6}, 'borders': {'focused': '#abcdef'},
                          'transparency': {'kitty': {'unfocused': 10}},
                          'animations': {'windows': 'popin', 'window_size': 80}})
        with patch.object(effects, 'reload_settings') as reload, patch.object(state, 'atomic_write', wraps=state.atomic_write) as write:
            self.apply('set', '--file', str(self.file))
        self.assertEqual(write.call_count, 1)
        self.assertEqual(reload.call_count, 1)
        data = common.read(self.path)
        self.assertEqual(data['gaps'], {'inner': 6, 'outer': 8})
        self.assertEqual(data['borders'], {'width': 2, 'focused': '#abcdef'})
        self.assertEqual(data['transparency'], {'kitty': {'focused': 5, 'unfocused': 10}})
        self.assertEqual(data['animations'], {'windows': 'popin', 'window_size': 80})
        self.assertNotIn('branches', json.dumps(data))

    def test_blur_import_uses_one_reload_for_entire_file(self):
        self.save_import({'blur': {'all': {'focused': True}, 'strength': {'size': 3}}, 'gaps': {'outer': 10}})
        with patch.object(blur, 'reload_saved') as reload, patch.object(effects, 'reload_settings') as general:
            self.apply('set', '--file', str(self.file))
        reload.assert_called_once_with({'all': {'focused': True}, 'strength': {'size': 3}})
        general.assert_not_called()

    def test_kitty_transparency_requires_configured_watcher_and_dynamic_opacity(self):
        self.save_import({'transparency': {'kitty': {'focused': 5}}})
        watcher = '/usr/local/share/agentoo/lib/kitty/transparency.py'
        for defaults in (None, [1, False, [watcher]], [1, True, []]):
            with self.subTest(defaults=defaults), patch.object(transparency, 'kitty_defaults', return_value=defaults):
                with self.assertRaisesRegex(RuntimeError, 'Kitty configuration needs'):
                    self.apply('set', '--file', str(self.file))
                self.assertFalse(self.path.exists())

    def test_subcommand_reads_only_its_section_and_missing_section_is_an_error(self):
        self.save_import({'borders': {'width': 3}, 'gaps': {'typo': 10}})
        self.apply('borders', 'set', '--file', str(self.file))
        self.assertEqual(common.read(self.path), {'borders': {'width': 3}})
        with self.assertRaisesRegex(RuntimeError, 'no corners section'):
            self.apply('corners', 'set', '--file', str(self.file))

    def test_validation_happens_before_any_write_or_reload(self):
        for data in ({'gaps': {'inner': 4}, 'borders': {'typo': 2}}, {'wallpaper': 'image.png'},
                     {'animations': {'branches': {}}}, {'blur': {'all': {'focused': 'on'}}},
                     {'shadows': {'opacity': True}}, {'corners': {'radius': []}}):
            self.save_import(data)
            with self.subTest(data=data), patch.object(effects, 'reload_settings') as reload, self.assertRaises(RuntimeError):
                self.apply('set', '--file', str(self.file))
            reload.assert_not_called()
            self.assertFalse(self.path.exists())

    def test_query_selects_only_relevant_section(self):
        self.directory.mkdir()
        self.path.write_text(json.dumps({'borders': {'width': 2}, 'gaps': {'typo': 10}}))
        self.assertEqual(effects.read_state(self.path, selected='borders'), {'borders': {'width': 2}})

    def test_partial_import_preserves_animation_parameters_and_drops_incompatible_ones(self):
        self.save_import({'animations': {'windows': 'popin', 'window_size': 80}})
        self.apply('set', '--file', str(self.file))
        self.save_import({'animations': {'enabled': 'on'}})
        self.apply('set', '--file', str(self.file))
        self.assertEqual(common.read(self.path)['animations'], {'enabled': 'on', 'windows': 'popin', 'window_size': 80})
        self.save_import({'animations': {'windows': 'slide'}})
        self.apply('set', '--file', str(self.file))
        self.assertEqual(common.read(self.path)['animations'], {'enabled': 'on', 'windows': 'slide'})

    def test_failed_apply_restores_all_sections_and_leaves_import_untouched(self):
        self.directory.mkdir()
        original = b'{"gaps": {"inner": 5}, "borders": {"width": 2}}\n'
        self.path.write_bytes(original)
        self.save_import({'gaps': {'outer': 8}, 'borders': {'width': 4}})
        imported = self.file.read_bytes()
        with patch.object(effects, 'reload_settings', side_effect=[RuntimeError('bad reload'), None]), self.assertRaisesRegex(RuntimeError, 'bad reload'):
            self.apply('set', '--file', str(self.file))
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(self.file.read_bytes(), imported)

    def test_scoped_clear_blocks_only_while_managed_window_rules_remain(self):
        self.directory.mkdir()
        for feature, value in (('transparency', 5), ('blur', True)):
            original = json.dumps({feature: {'all': {'focused': value}, 'browser': {'focused': value}}}) + '\n'
            self.path.write_text(original)
            with self.subTest(feature=feature), \
                 patch.object(state, 'window_rule_conflicts', return_value=['/outside/rules.lua:2']), \
                 self.assertRaisesRegex(RuntimeError, f'Conflicting {feature} window rules'):
                self.apply(feature, 'clear', '--window', 'browser')
            self.assertEqual(self.path.read_text(), original)
            self.path.write_text(json.dumps({feature: {'browser': {'focused': value}}}))
            with patch.object(state, 'window_rule_conflicts', side_effect=AssertionError('queried after last rule cleared')):
                self.apply(feature, 'clear', '--window', 'browser')
            self.assertEqual(common.read(self.path), {feature: {}})

    def test_file_argument_conflicts_help_and_completion_are_safe(self):
        entry = ROOT / 'usr/local/bin/agentoo'
        env = dict(os.environ, HYPRLAND_INSTANCE_SIGNATURE='', XDG_STATE_HOME=str(self.root))
        for command in state.SECTIONS:
            for extra in (['--reset'], ['--focused', 'on'] if command == 'blur' else ['--focused', '5'] if command == 'transparency' else ['--enabled', 'on'] if command in ('animations', 'shadows', 'dimming') else ['--width', '2'] if command == 'borders' else ['--radius', '2'] if command == 'corners' else ['--inner', '2']):
                result = subprocess.run([str(entry), 'desktop', command, 'set', '--file', str(self.file), *extra], env=env, text=True, capture_output=True)
                self.assertEqual(result.returncode, 2, result.stderr)
            result = subprocess.run([str(entry), '__complete', '5', 'desktop', command, 'set', '--file', ''], env=env, text=True, capture_output=True)
            self.assertIn('files\t', result.stdout)
        result = subprocess.run([str(entry), 'desktop', 'set', '--file', '--help'], env=env, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('--file FILE', result.stdout)
        self.assertFalse(self.directory.exists())

    def run_desktop(self, *tokens):
        with patch.object(sys, 'argv', ['agentoo-desktop', *tokens]), contextlib.redirect_stderr(io.StringIO()):
            return desktop.main()

    def test_public_set_and_scoped_clear_preserve_other_preferences(self):
        self.run_desktop('gaps', 'set', '--inner', '6', '--outer', '10')
        self.run_desktop('transparency', 'set', '--focused', '5')
        self.run_desktop('transparency', 'set', '--window', 'browser', '--unfocused', '20')
        self.run_desktop('transparency', 'clear', '--window', 'browser')
        self.assertEqual(common.read(self.path), {
            'gaps': {'inner': 6, 'outer': 10}, 'transparency': {'all': {'focused': 5}}})
        self.run_desktop('gaps', 'clear')
        self.assertNotIn('gaps', common.read(self.path))
        self.assertEqual(common.read(self.path)['transparency'], {'all': {'focused': 5}})

    def test_transparency_window_flag_order_and_active_resolution(self):
        with patch.object(transparency, 'configured_default', return_value=10), \
             patch.object(common, 'active_category', return_value='browser'):
            self.run_desktop('transparency', '--window', 'browser', 'up')
            self.assertEqual(common.read(self.path)['transparency'],
                             {'browser': {'focused': 15, 'unfocused': 15}})
            self.run_desktop('transparency', 'down', '--window', 'browser', '--focused')
            self.assertEqual(common.read(self.path)['transparency'],
                             {'browser': {'focused': 10, 'unfocused': 15}})
            self.run_desktop('transparency', '--window', 'active', 'down', '--unfocused')
            self.assertEqual(common.read(self.path)['transparency'],
                             {'browser': {'focused': 10, 'unfocused': 10}})
            self.run_desktop('transparency', '--window', 'active', 'clear')
            self.assertEqual(common.read(self.path)['transparency'], {})
            self.run_desktop('blur', '--window', 'active', 'set', '--focused', 'on')
            self.assertEqual(common.read(self.path)['blur'], {'browser': {'focused': True}})

    def test_active_window_show_query_and_diagnose(self):
        self.directory.mkdir()
        self.path.write_text(json.dumps({
            'transparency': {'browser': {'focused': 15}},
            'blur': {'browser': {'focused': True}},
        }))
        with patch.object(common, 'active_category', return_value='browser'), \
             patch.object(transparency, 'hyprctl', return_value='{"float": 1.0}'), \
             patch.object(transparency, 'window_rule_conflicts', return_value=[]), \
             patch.object(blur, 'window_rule_conflicts', return_value=[]), \
             patch.object(blur, 'live_report', side_effect=RuntimeError('offline')):
            with patch.object(sys, 'argv', ['agentoo-desktop', 'transparency', '--window', 'active']), \
                 contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(desktop.main(), 0)
            self.assertIn('browser', out.getvalue())
            self.assertIn('15% (override)', out.getvalue())
            self.assertNotIn('\nkitty ', out.getvalue())
            with patch.object(sys, 'argv', ['agentoo-desktop', 'blur', '--window', 'active']), \
                 contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(desktop.main(), 0)
            self.assertIn('browser', out.getvalue())
            self.assertIn('on (override)', out.getvalue())
            self.assertNotIn('\nkitty ', out.getvalue())
        report = {'format': 'agentoo-blur-v2', 'revision': blur.revision({'browser': {'focused': True}}),
                  'baseline': 'off', 'baseline_size': '8', 'baseline_passes': '1',
                  'option.enabled': 'on', 'option.size': '8', 'option.passes': '1'}
        with patch.object(blur, 'live_report', return_value=report), \
             patch.object(blur, 'hyprctl', return_value=''), \
             patch.object(blur, 'open_window_classes', return_value='Firefox'), \
             patch.object(blur, 'window_rule_conflicts', return_value=[]):
            with patch.object(common, 'active_category', return_value='browser'), \
                 patch.object(sys, 'argv', ['agentoo-desktop', 'blur', '--diagnose', '--window', 'active']), \
                 contextlib.redirect_stdout(io.StringIO()) as out, \
                 contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertEqual(desktop.main(), 0)
            self.assertIn('browser', out.getvalue())
            self.assertNotIn('\nkitty ', out.getvalue())
            self.assertEqual(err.getvalue(), '')
            with patch.object(common, 'active_category', side_effect=RuntimeError('No active window category to select')), \
                 patch.object(sys, 'argv', ['agentoo-desktop', 'blur', '--diagnose', '--window', 'active']), \
                 contextlib.redirect_stdout(io.StringIO()) as out, \
                 contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertEqual(desktop.main(), 1)
            self.assertIn('Blur diagnostics', out.getvalue())
            self.assertIn('Active window category: No active window', err.getvalue())

    def test_public_top_level_set_and_clear_include_wallpaper_only_when_clearing(self):
        self.directory.mkdir()
        wallpaper = self.directory / 'wallpaper'
        wallpaper.write_text('/remembered/image.png\n')
        self.save_import({'gaps': {'inner': 6}, 'blur': {'strength': {'size': 3}}})
        self.run_desktop('set', '--file', str(self.file))
        self.assertEqual(wallpaper.read_text(), '/remembered/image.png\n')
        with patch.dict(os.environ, XDG_RUNTIME_DIR=str(self.root / 'runtime')):
            self.assertEqual(self.run_desktop('clear'), 0)
            self.assertEqual(common.read(self.path), {})
            self.assertFalse(wallpaper.exists())
            self.assertEqual(self.run_desktop('clear'), 0)

    def test_failed_aggregate_clear_rolls_back_appearance_and_keeps_wallpaper(self):
        self.directory.mkdir()
        original = '{"gaps": {"inner": 6}}\n'
        self.path.write_text(original)
        wallpaper = self.directory / 'wallpaper'
        wallpaper.write_text('/remembered/image.png\n')
        with patch.object(blur, 'reload_saved', side_effect=RuntimeError('reload failed')):
            with self.assertRaisesRegex(RuntimeError, 'reload failed'):
                self.run_desktop('clear')
        self.assertEqual(self.path.read_text(), original)
        self.assertTrue(wallpaper.exists())

    def test_empty_set_and_invalid_combinations_have_no_effects(self):
        invalid = [('--file', 'appearance.json'), ('clear', '--file', 'appearance.json'), ('set',)]
        for feature in state.SECTIONS:
            invalid.extend([(feature, 'set'), (feature, 'clear', '--file', 'x')])
        invalid.extend([('transparency', '--focused', '5'),
                        ('transparency', 'set', '--window', 'active', '--file', 'appearance.json'),
                        ('blur', 'set', '--window', 'active', '--file', 'appearance.json'),
                        ('blur', '--diagnose', 'clear'),
                        ('blur', '--diagnose', 'set', '--focused', 'on'),
                        ('blur', 'set', '--window', 'kitty', '--size', '3'),
                        ('blur', 'set', '--window', 'active', '--size', '3')])
        for tokens in invalid:
            with self.subTest(tokens=tokens), self.assertRaises(SystemExit) as error:
                self.run_desktop(*tokens)
            self.assertEqual(error.exception.code, 2)
        self.assertFalse(self.directory.exists())

    def test_config_transport_includes_all_validated_sections(self):
        data = {'transparency': {'all': {'focused': 5}, 'kitty': {'focused': 20}},
                'blur': {'kitty': {'unfocused': True}, 'strength': {'size': 3}},
                'corners': {'radius': 8}, 'animations': {'windows': 'slide'}}
        self.directory.mkdir()
        self.path.write_text(json.dumps(data))
        result = subprocess.run([sys.executable, str(SHARE / 'lib/desktop/state.py'), 'settings'],
                                text=True, capture_output=True, env=os.environ)
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = result.stdout.splitlines()
        for record in ('transparency\tall\tfocused\t5', 'transparency\tkitty\tfocused\t20',
                       'transparency\tbrowser\tfocused\t5', 'transparency\tother\tfocused\t5',
                       'blur\tkitty\tunfocused\ton', 'blur\tstrength\tsize\t3',
                       'blur\trevision\t' + blur.revision(data['blur']),
                       'effects\tcorners\tradius\t8', 'effects\tanimations\twindows\tslide'):
            self.assertIn(record, lines)
        self.assertEqual(lines[-1], 'end')

    def test_config_transport_rejects_malformed_state_without_partial_records(self):
        self.directory.mkdir()
        for contents in ('{', '{"gaps":{"inner":4},"blur":{"kitty":{"focused":"on"}}}',
                         '{"transparency":{"all":{"focused":4}},"corners":{"radius":100}}',
                         '{"unknown":{}}'):
            self.path.write_text(contents)
            result = subprocess.run([sys.executable, str(SHARE / 'lib/desktop/state.py'), 'settings'],
                                    text=True, capture_output=True, env=os.environ)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertEqual(result.stdout, '')
            self.assertIn('agentoo desktop:', result.stderr)
            self.assertEqual(self.path.read_text(), contents)

    @unittest.skipUnless(shutil.which('Hyprland'), 'Hyprland parser required')
    def test_native_integrations_share_snapshot_and_next_load_reads_fresh_state(self):
        self.directory.mkdir()
        initial = {'transparency': {'all': {'focused': 5}},
                   'blur': {'kitty': {'focused': True}, 'strength': {'size': 3}},
                   'corners': {'radius': 8}}
        changed = {'transparency': {'all': {'focused': 20}}, 'corners': {'radius': 12}}
        self.path.write_text(json.dumps(initial))
        appearance_loader(self.root)
        for name in ('appearance-rules', 'window-classes', 'transparency', 'blur', 'effects'):
            source = (ROOT / f'etc/xdg/hypr/{name}.lua').read_text()
            (self.root / f'{name}.lua').write_text(source.replace('/etc/xdg/hypr/', str(self.root) + '/'))
        config = self.root / 'hyprland.lua'
        for expected in (initial, changed, {}):
            if not expected:
                self.path.unlink()
            radius = expected.get('corners', {}).get('radius', 6)
            size = expected.get('blur', {}).get('strength', {}).get('size', 8)
            engine = str(bool(expected.get('blur', {}).get('kitty', {}).get('focused'))).lower()
            config.write_text(
                'hl.config({decoration={rounding=6,blur={enabled=false,size=8,passes=1}}})\n'
                'local count=0\nlocal popen=io.popen\nio.popen=function(...) count=count+1; return popen(...) end\n'
                'require(' + json.dumps(str(self.root / 'transparency.lua')) + ')\n'
                # Changing the saved file mid-load must not split the active snapshot.
                'local file=assert(io.open(' + json.dumps(str(self.path)) + ',"w"))\n'
                'file:write(' + json.dumps(json.dumps(changed)) + ')\nfile:close()\n'
                'require(' + json.dumps(str(self.root / 'blur.lua')) + ')\n'
                'require(' + json.dumps(str(self.root / 'effects.lua')) + ')\n'
                'assert(count == 1, "one appearance helper per config load")\n'
                f'assert(hl.get_config("decoration.rounding") == {radius})\n'
                f'assert(hl.get_config("decoration.blur.size") == {size})\n'
                f'assert(hl.get_config("decoration.blur.enabled") == {engine})\n'
                'assert(agentoo_blur_report():find(' + json.dumps('revision\t' + blur.revision(expected.get('blur', {}))) + '))\n'
                'assert(agentoo_transparency_loaded and agentoo_effects_report)\n')
            result = subprocess.run(['Hyprland', '--verify-config', '--config', str(config)],
                                    text=True, capture_output=True, env=os.environ, timeout=15)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @unittest.skipUnless(shutil.which('Hyprland'), 'Hyprland parser required')
    def test_portable_animation_preferences_use_each_desktops_authored_settings(self):
        self.directory.mkdir()
        self.path.write_text(json.dumps({'animations': {'windows': 'popin', 'window_size': 80}}))
        module = self.root / 'effects.lua'
        module.write_text((ROOT / 'etc/xdg/hypr/effects.lua').read_text().replace(
            '/etc/xdg/hypr/appearance.lua', str(appearance_loader(self.root))))
        capture = (ROOT / 'etc/xdg/hypr/hyprland.lua').read_text().split('-- Hyprland discovers', 1)[0]
        for speed in (3, 7):
            config = self.root / 'hyprland.lua'
            config.write_text(capture + '\n'
                'hl.curve("custom", {type="bezier", points={{0.2,0.0},{0.8,1.0}}})\n'
                f'hl.animation({{leaf="windows",enabled=true,speed={speed},bezier="custom",style="slide"}})\n'
                'hl.animation({leaf="windowsOut",enabled=false})\n'
                'hl.animation = native_animation\n'
                'local calls={}\nlocal native=hl.animation\n'
                'hl.animation=function(s) calls[s.leaf]=s; return native(s) end\n'
                'dofile(' + json.dumps(str(module)) + ')\n'
                'assert(calls.windowsIn.style == "popin 80%")\n'
                f'assert(calls.windowsIn.speed == {speed})\n'
                'assert(calls.windowsIn.bezier == "custom")\n'
                'assert(calls.windowsOut.enabled == false)\n'
                'assert(calls.workspacesIn == nil)\n')
            result = subprocess.run(['Hyprland', '--verify-config', '--config', str(config)],
                                    text=True, capture_output=True, env=os.environ, timeout=15)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn('branches', self.path.read_text())


if __name__ == '__main__':
    unittest.main()
