"""Blur preferences and read-only diagnostics for Hyprland 0.56.2.

Saved choices are distinct from the compositor's authored defaults.
"""
import argparse
import hashlib
import json
import os
import sys
import time

from desktop.common import (window_rule_conflicts, effective, file_option, hyprctl, read,
                            resolve_window, window_option, WINDOW_GROUPS as GROUPS,
                            WINDOW_SELECTORS)
STATES = ('focused', 'unfocused')
LIMITS = {'size': 40, 'passes': 10}


def size(value):
    return integer(value, 'size')


def passes(value):
    return integer(value, 'passes')


def integer(value, name):
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f'{name} must be an integer from 1 to {LIMITS[name]}') from None
    if not 1 <= number <= LIMITS[name]:
        raise argparse.ArgumentTypeError(f'{name} must be an integer from 1 to {LIMITS[name]}')
    return number


def add_parser(commands):
    window_choices = ','.join(WINDOW_SELECTORS)
    feature = commands.add_parser('blur', help='Show or change window background blur',
        usage=f'%(prog)s [-h] [--window {{{window_choices}}}] [--diagnose] [{{set,clear}} ...]',
        description='Show or change window background blur (off by default).\n'
                    'Without an action, show current settings.\n'
                    '--window may appear before or after the action (default: all).',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog='Examples:\n'
               '  agentoo desktop blur\n'
               '  agentoo desktop blur --window kitty\n'
               '  agentoo desktop blur set --window kitty --focused on\n'
               '  agentoo desktop blur set --size 3 --passes 1\n'
               '  agentoo desktop blur clear --window kitty\n'
               '  agentoo desktop blur --diagnose\n\n'
               'Notes:\n'
               '  Blur does not change transparency. Applications must have transparent content\n'
               '  and permit compositor blur. Hyprland respects ext-background-effect client blur\n'
               '  regions; active authored no_blur/opaque/force_rgbx rules block managed blur\n'
               '  changes. Use --diagnose to inspect options, classes, and active conflicts.')
    window_option(feature)
    feature.add_argument('--diagnose', action='store_true',
                         help='Show version, renderer/GPU, settings, compatibility and conflicts; makes no changes')
    actions = feature.add_subparsers(dest='action')
    parser = actions.add_parser('set', help='Apply and remember blur settings or load --file',
        description='Apply and remember blur settings. Omitted settings stay unchanged.\n'
                    'Supply --focused, --unfocused, --size, --passes, or --file.',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog='Examples:\n'
               '  agentoo desktop blur set --focused on --unfocused off\n'
               '  agentoo desktop blur set --window kitty --focused on\n'
               '  agentoo desktop blur set --window active --unfocused on\n'
               '  agentoo desktop blur set --size 3 --passes 1\n'
               '  agentoo desktop blur set --file appearance.json\n\n'
               'Notes:\n'
               '  Changing strength alone does not enable blur. --size/--passes require --window all.\n'
               '  Setting --window all clears category overrides for the supplied focus state(s).\n'
               '  Category overrides (kitty, browser, other) take precedence over all.\n'
               '  An economical starting point is size 3, passes 1. Blur off saves the most power.\n'
               '  --file requires --window all and cannot accompany adjustments.')
    window_option(parser, child=True)
    parser.add_argument('--focused', choices=('on', 'off'), help='Enable or disable blur for focused windows')
    parser.add_argument('--unfocused', choices=('on', 'off'), help='Enable or disable blur for unfocused windows')
    parser.add_argument('--size', type=size, metavar='PIXELS', help='Shared blur size, 1–40; does not enable blur')
    parser.add_argument('--passes', type=passes, metavar='COUNT', help='Shared blur passes, 1–10; does not enable blur')
    file_option(parser)
    clear = actions.add_parser('clear', help='Remove saved overrides and restore configured defaults',
        description='Remove saved blur overrides and apply configured defaults.',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog='Examples:\n'
               '  agentoo desktop blur clear\n'
               '  agentoo desktop blur clear --window kitty\n'
               '  agentoo desktop blur clear --window active\n\n'
               'Notes:\n'
               '  Clearing kitty, browser, other, or active restores inheritance from all (or\n'
               '  configured defaults). Clearing all removes every override, including strength.')
    window_option(clear, child=True)
    return feature


def validate(args, parser):
    if args.diagnose and args.action is not None:
        parser.error('--diagnose cannot be combined with an action')
    if args.action == 'set' and args.window != 'all' and (args.size is not None or args.passes is not None):
        parser.error('--size and --passes apply globally; use --window all')


def read_state(path):
    return validate_data(read(path).get('blur', {}))


def validate_data(data):
    if not isinstance(data, dict) or set(data) - {*GROUPS, 'strength'}:
        raise RuntimeError(f'Invalid blur groups in blur section')
    for group, values in data.items():
        allowed = LIMITS if group == 'strength' else STATES
        if not isinstance(values, dict) or set(values) - set(allowed):
            raise RuntimeError(f'Invalid blur settings for {group} in blur section')
        for key, value in values.items():
            if group == 'strength':
                valid = type(value) is int and 1 <= value <= LIMITS[key]
            else:
                valid = type(value) is bool
            if not valid:
                raise RuntimeError(f'Invalid blur value for {group}.{key} in blur section')
    return data


def revision(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def adjusted(data, args, window=None):
    target = args.window if window is None else window
    data = {key: dict(values) for key, values in data.items()}
    for focus in STATES:
        value = getattr(args, focus)
        if value is None:
            continue
        data.setdefault(target, {})[focus] = value == 'on'
        if target == 'all':
            for group in GROUPS[1:]:
                data.get(group, {}).pop(focus, None)
    for name in LIMITS:
        value = getattr(args, name)
        if value is not None:
            data.setdefault('strength', {})[name] = value
    return {key: values for key, values in data.items() if values}


def live_report(*, timeout=10):
    result = hyprctl('repl', 'return agentoo_blur_report and agentoo_blur_report() or "unavailable"', timeout=timeout)
    report = {}
    for line in result.splitlines():
        fields = line.split('\t')
        if len(fields) == 2:
            report[fields[0]] = fields[1]
    if report.get('format') != 'agentoo-blur-v2':
        raise RuntimeError('Agentoo blur integration is unavailable or outdated; reload the shared Hyprland configuration')
    required = ('revision', 'baseline', 'baseline_size', 'baseline_passes',
                'option.enabled', 'option.size', 'option.passes')
    missing = [key for key in required if key not in report or report[key] == 'unavailable']
    if missing:
        raise RuntimeError('Incomplete compositor snapshot: ' + ', '.join(missing))
    return report


def show(data, selected, report=None):
    print('Saved blur preferences (using configured defaults where unset):')
    print(f'{"WINDOW":<10} {"FOCUSED":<32} UNFOCUSED')
    for group in GROUPS if selected == 'all' else (selected,):
        cells = []
        for focus in STATES:
            value = effective(data, group, focus)
            source = 'override' if focus in data.get(group, {}) else 'inherited: all'
            if value is None:
                source = 'configured default'
                if report:
                    value = report['baseline'] == 'on'
            label = ('on' if value else 'off') if value is not None else 'unknown'
            cells.append(f'{label} ({source})')
        print(f'{group:<10} {cells[0]:<32} {cells[1]}')
    for name in LIMITS:
        value = data.get('strength', {}).get(name)
        source = 'override' if value is not None else 'configured default'
        if value is None and report:
            value = report['baseline_' + name]
        print(f'{name.capitalize()}: {value if value is not None else "unknown"} ({source})')
    if report:
        matches = report['revision'] == revision(data)
        print(f'Saved revision loaded in this session: {"yes" if matches else "no"}')
        print(f'Current blur engine: {report["option.enabled"]}')
        if not matches:
            print('agentoo desktop: warning: saved blur settings differ from this session; reload its configuration', file=sys.stderr)
    else:
        print('Configured defaults unavailable; Agentoo shared default is off for both focus states.')


def open_window_classes():
    clients = json.loads(hyprctl('-j', 'clients'))
    return ', '.join(sorted({client['class'] for client in clients if client.get('mapped', False)}))


def show_section(label, value):
    print(f'\n{label}:\n' + ('unavailable' if value is None else value or 'none'))


def diagnose(path, selected):
    """Read each source independently, then present the collected evidence."""
    errors = []

    def read(label, operation, *args):
        try:
            return operation(*args)
        except (OSError, RuntimeError, ValueError, KeyError, TypeError) as error:
            errors.append(f'{label}: {error}')
            return None

    data = read('Saved preferences', read_state, path)
    resolved = read('Active window category', resolve_window, selected) if selected == 'active' else selected
    report = read('Session snapshot', live_report)
    system = read('Compositor system report', hyprctl, 'systeminfo')
    config_errors = read('Configuration errors', hyprctl, 'configerrors')
    classes = read('Open window classes', open_window_classes)
    rule_conflicts = read('Active conflicting rules', window_rule_conflicts, 'blur')

    print('Blur diagnostics (read-only; no GPU load or power measurement)')
    if data is None:
        print('Saved blur preferences: unavailable')
    else:
        show(data, resolved or 'all', report)
    options = None if report is None else '\n'.join(
        f'  {key.removeprefix("option.")}: {value}'
        for key, value in sorted(report.items()) if key.startswith('option.'))
    show_section('Effective compositor options', options)
    show_section('Compositor system report (includes version and GPU inventory)', system)
    show_section('Configuration errors', config_errors)
    show_section('Open window classes', classes)
    show_section('Active conflicting rules', None if rule_conflicts is None else '\n'.join(rule_conflicts))
    print('\nClient blur regions and actual rendering are not verified by this API (ext-background-effect).')
    print('State: $XDG_STATE_HOME/agentoo/appearance.json (reload Hyprland after editing authored rules).')
    for error in errors:
        print(f'agentoo desktop: {error}', file=sys.stderr)
    return 1 if errors or config_errors else 0


def require_integration(recover=False):
    if not os.environ.get('HYPRLAND_INSTANCE_SIGNATURE'):
        raise RuntimeError('A running Hyprland session is required to change blur')
    if recover:
        hyprctl('version')
        return
    live_report()
    errors = hyprctl('configerrors')
    if errors:
        raise RuntimeError('Fix Hyprland configuration errors before changing blur: ' + errors)


def reload_saved(data):
    # One budget covers the reload request and every verification request.
    deadline = time.monotonic() + 2

    def remaining():
        timeout = deadline - time.monotonic()
        if timeout <= 0:
            raise RuntimeError('Timed out waiting for Hyprland to load blur settings')
        return timeout

    result = hyprctl('reload', 'config-only', timeout=remaining())
    if result != 'ok':
        raise RuntimeError('Hyprland reload failed: ' + result)
    while True:
        errors = hyprctl('configerrors', timeout=remaining())
        problem = 'Hyprland did not load the new blur settings'
        try:
            report = live_report(timeout=remaining())
        except RuntimeError as error:
            report = {}
            problem = str(error)
        if report.get('revision') == revision(data):
            if errors:
                raise RuntimeError('Hyprland configuration errors: ' + errors)
            return report
        # Reload can be queued. In particular, full reset must wait for stale
        # errors from a damaged saved file to clear, rather than restoring it.
        if time.monotonic() >= deadline:
            raise RuntimeError('Hyprland configuration errors: ' + errors if errors else problem)
        time.sleep(min(0.05, remaining()))


def query(path, window):
    window = resolve_window(window)
    data = read_state(path)
    try:
        report = live_report()
    except RuntimeError:
        report = None
    show(data, window, report)
    if os.environ.get('HYPRLAND_INSTANCE_SIGNATURE'):
        for location in window_rule_conflicts('blur'):
            print(f'agentoo desktop: warning: blur rule may conflict: {location}', file=sys.stderr)
    return 0
