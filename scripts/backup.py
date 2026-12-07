"""Daily database backup with pg_dump.

    python -m scripts.backup

Saves ~/sajilopack-backups/sajilopack-YYYYMMDD-HHMM.dump (OUTSIDE the project
folder, so it is never committed) and keeps the newest 14 backups.
The password is passed to pg_dump through the environment, never on the
command line, so it does not show up in the process list.

Run it every day with cron (crontab -e):
    30 2 * * *  cd "/path/to/Sajilo Pack" && .venv/bin/python -m scripts.backup >> ~/sajilopack-backups/backup.log 2>&1

Restore a backup (this REPLACES the current data, so be careful):
    pg_restore --clean --if-exists -h localhost -U sajilo -d sajilopack ~/sajilopack-backups/<file>.dump
Copy backups to another place too (USB drive or cloud), so a broken laptop
does not take the backups with it.
"""

import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from app.config import settings

BACKUP_DIR = Path.home() / "sajilopack-backups"
KEEP = 14


def main() -> int:
    BACKUP_DIR.mkdir(mode=0o700, exist_ok=True)
    target = BACKUP_DIR / f"{settings.db_name}-{datetime.now():%Y%m%d-%H%M}.dump"
    env = {**os.environ, "PGPASSWORD": settings.db_password}
    command = ["pg_dump", "--format=custom", "--no-owner",
               "-h", settings.db_host, "-p", str(settings.db_port),
               "-U", settings.db_user, "-d", settings.db_name, "-f", str(target)]
    result = subprocess.run(command, env=env, capture_output=True, text=True)
    if result.returncode != 0:
        print("Backup FAILED:", result.stderr.strip())
        target.unlink(missing_ok=True)
        return 1
    target.chmod(0o600)
    print(f"Backup saved: {target} ({target.stat().st_size // 1024} KB)")

    old = sorted(BACKUP_DIR.glob(f"{settings.db_name}-*.dump"))[:-KEEP]
    for path in old:
        path.unlink()
    if old:
        print(f"Removed {len(old)} old backups (keeping the newest {KEEP}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
