"""Read the selected Agentoo target from Portage's native make.profile symlink."""
from pathlib import Path
import re
import sys

PROFILE = Path('/etc/portage/make.profile')
HOSTS_DIR = Path('/usr/local/share/agentoo/portage/profiles/hosts')
HOST_NAME = r'[A-Za-z0-9][A-Za-z0-9_-]*'


def read_host(profile=None, hosts_dir=None):
    profile = PROFILE if profile is None else Path(profile)
    hosts_dir = HOSTS_DIR if hosts_dir is None else Path(hosts_dir)
    if not profile.is_symlink():
        current = str(profile) if profile.exists() else '(unset)'
        raise ValueError('select an Agentoo host profile with eselect profile set agentoo:hosts/NAME; '
                         f'current profile: {current}')
    try:
        resolved = profile.resolve(strict=True)
    except FileNotFoundError:
        raise ValueError('select an Agentoo host profile with eselect profile set agentoo:hosts/NAME; '
                         f'current profile: {profile.readlink()} (broken symlink)') from None
    hosts_root = hosts_dir.resolve(strict=False)
    if resolved.parent != hosts_root or not resolved.is_dir() or re.fullmatch(HOST_NAME, resolved.name) is None:
        raise ValueError('select an Agentoo host profile with eselect profile set agentoo:hosts/NAME; '
                         f'current profile: {resolved}')
    return resolved.name


if __name__ == '__main__':
    try:
        print(read_host())
    except (OSError, RuntimeError, ValueError) as error:
        print(f'Agentoo target: {error}', file=sys.stderr)
        sys.exit(1)
