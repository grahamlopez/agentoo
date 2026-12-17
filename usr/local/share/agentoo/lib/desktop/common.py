"""Small shared desktop helpers. Importing these performs no operations."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess

from xdg import xdg_directory

# Keep categories aligned with /etc/xdg/hypr/window-classes.lua.
# 'all' selects every category; it is not itself an application category.
WINDOW_GROUPS = ('all', 'kitty', 'browser', 'other')
# 'active' is a CLI selector resolved at runtime to kitty, browser, or other.
WINDOW_SELECTORS = ('all', 'active', 'kitty', 'browser', 'other')


def state_path():
    return xdg_directory('XDG_STATE_HOME', '.local/state') / 'agentoo/appearance.json'


def read_json(path):
    try:
        data = json.loads(path.read_text())
    except (ValueError, OSError) as error:
        raise RuntimeError(f'Cannot read appearance file {path}: {error}') from error
    if not isinstance(data, dict):
        raise RuntimeError(f'Appearance file {path} must contain a JSON object')
    return data


def read(path=None):
    path = state_path() if path is None else Path(path)
    return read_json(path) if path.exists() else {}


def effective(data, group, focus):
    return data.get(group, {}).get(focus, data.get('all', {}).get(focus))


def file_option(parser, *, required=False):
    parser.add_argument('--file', dest='appearance_file', metavar='FILE',
                        required=required,
                        help='Apply and remember supplied appearance settings from JSON; omitted settings stay unchanged').completion = 'files'


def window_option(parser, *, child=False):
    help_text = ("Window category (default: all). active selects the focused "
                 "window's category; other excludes Kitty and browsers.")
    if child:
        help_text += ' May also appear before the action.'
    parser.add_argument('--window', choices=WINDOW_SELECTORS,
                        default=argparse.SUPPRESS if child else 'all',
                        help=help_text)


def active_category():
    if not os.environ.get('HYPRLAND_INSTANCE_SIGNATURE'):
        raise RuntimeError('A running Hyprland session is required to select --window active')
    # Read the class and authoritative patterns together; these expressions use
    # the common subset of Python and Hyprland's RE2 regular expressions.
    report = hyprctl('repl', r'''local active = hl.get_active_window()
if not active then return "none" end
local families = require("/etc/xdg/hypr/window-classes.lua")
return active.class .. "\n" .. families.kitty .. "\n" .. families.browser''')
    fields = report.rsplit('\n', 2)
    if len(fields) != 3:
        raise RuntimeError('No active window category to select')
    window_class, kitty, browser = fields
    for group, pattern in (('kitty', kitty), ('browser', browser)):
        if re.fullmatch(pattern, window_class):
            return group
    return 'other'


def resolve_window(window):
    return active_category() if window == 'active' else window


def window_rule_conflicts(feature):
    # Hyprland treats an empty IPC reply as an unknown request. Always return
    # a nonempty marker, including when the conflict list is empty.
    report = hyprctl('repl', 'return agentoo_window_rule_conflicts and '
                     f'("ready\\n" .. agentoo_window_rule_conflicts("{feature}")) or "unavailable"')
    if report == 'unavailable':
        raise RuntimeError('Load the shared Agentoo appearance-rules.lua integration before adjusting appearance')
    lines = report.splitlines()
    if not lines or lines[0] != 'ready':
        raise RuntimeError(f'Cannot query Hyprland appearance window rules: {report or "empty reply"}')
    return lines[1:]


def hyprctl(*arguments, timeout=10):
    try:
        result = subprocess.run(['hyprctl', *arguments], text=True, capture_output=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise RuntimeError(f'Cannot contact Hyprland: {error}') from error
    if result.returncode:
        raise RuntimeError('Hyprland: ' + (result.stderr or result.stdout).strip())
    return result.stdout.strip()


def atomic_write(path, value):
    """Replace one preference file without exposing a partial write to readers."""
    import tempfile
    descriptor, temporary = tempfile.mkstemp(prefix='.' + path.name, dir=path.parent)
    try:
        with os.fdopen(descriptor, 'wb' if isinstance(value, bytes) else 'w') as stream:
            stream.write(value)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)
