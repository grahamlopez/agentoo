"""Read the selected Agentoo target from Portage's native make.profile symlink."""
from pathlib import Path
import re
import sys

PROFILE = Path('/etc/portage/make.profile')
HOSTS_DIR = Path('/usr/local/share/agentoo/portage/profiles/hosts')
HOST_NAME = r'[A-Za-z0-9][A-Za-z0-9_-]*'


def _require_agentoo_profile(current):
    raise ValueError('select an Agentoo host profile with eselect profile set agentoo:hosts/NAME; '
                     f'current profile: {current}')


def read_host(profile=None, hosts_dir=None, *, required=True):
    profile = PROFILE if profile is None else Path(profile)
    hosts_dir = HOSTS_DIR if hosts_dir is None else Path(hosts_dir)
    if not profile.is_symlink():
        if not profile.exists():
            if not required:
                return None
            _require_agentoo_profile('(unset)')
        _require_agentoo_profile(str(profile))
    try:
        resolved = profile.resolve(strict=True)
    except FileNotFoundError:
        _require_agentoo_profile(f'{profile.readlink()} (broken symlink)')
    hosts_root = hosts_dir.resolve(strict=False)
    if resolved == hosts_root or hosts_root in resolved.parents:
        if resolved.parent == hosts_root and resolved.is_dir() and re.fullmatch(HOST_NAME, resolved.name):
            return resolved.name
        _require_agentoo_profile(str(resolved))
    if not required and resolved.is_dir():
        return None
    _require_agentoo_profile(str(resolved))


if __name__ == '__main__':
    args = sys.argv[1:]
    if args not in ([], ['--optional']):
        print('Usage: host_selection.py [--optional]', file=sys.stderr)
        sys.exit(2)
    try:
        host = read_host(required=not args)
    except (OSError, RuntimeError, ValueError) as error:
        print(f'Agentoo target: {error}', file=sys.stderr)
        sys.exit(1)
    if host is not None:
        print(host)
