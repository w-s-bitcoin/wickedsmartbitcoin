"""Write the LaunchAgent definition in the private service directory for review."""
import os
from pathlib import Path
import plistlib
import sys

LABEL = 'com.wickedsmartbitcoin.quantum-bch'


def agent(base):
    work = base/'service'
    return dict(Label=LABEL, RunAtLoad=True, KeepAlive=True, ThrottleInterval=60,
                ProcessType='Background', Nice=10, WorkingDirectory=str(work),
                ProgramArguments=[str(base.parent/'bin/python'), '-B', str(work/'refresh.py'),
                                  str(base), 'watch'],
                EnvironmentVariables={'PATH': '/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin'},
                StandardOutPath=str(work/'updates.log'), StandardErrorPath=str(work/'errors.log'))


if __name__ == '__main__':
    os.umask(0o077)
    base = Path(sys.argv[1]).resolve()
    path = base/'service'/f'{LABEL}.plist'
    path.write_bytes(plistlib.dumps(agent(base)))
