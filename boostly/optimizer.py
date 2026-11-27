"""Conservative, user-approved optimization actions.

This module intentionally avoids registry edits, service changes, security changes,
process termination, and system-directory cleanup.
"""
import os
import tempfile
import time
from pathlib import Path

MIN_FILE_AGE_DAYS = 14

def analyze_temp_files():
    """Measure eligible old files in the current user's temp directory."""
    temp_dir = Path(tempfile.gettempdir()).resolve()
    cutoff = time.time() - MIN_FILE_AGE_DAYS * 24 * 60 * 60
    total_bytes = 0
    count = 0
    skipped = 0

    for current, dirs, names in os.walk(temp_dir, topdown=True, followlinks=False):
        current_path = Path(current)

        # Never traverse symlinked directories.
        safe_dirs = []
        for dirname in dirs:
            candidate = current_path / dirname
            try:
                if not candidate.is_symlink():
                    safe_dirs.append(dirname)
            except OSError:
                skipped += 1
        dirs[:] = safe_dirs

        for name in names:
            path = current_path / name
            try:
                if path.is_symlink() or not path.is_file():
                    skipped += 1
                    continue
                stat = path.stat()
                if stat.st_mtime < cutoff:
                    total_bytes += stat.st_size
                    count += 1
            except (OSError, PermissionError):
                skipped += 1

    return {
        "temp_dir": str(temp_dir),
        "files": count,
        "bytes": total_bytes,
        "skipped": skipped,
        "age_days": MIN_FILE_AGE_DAYS,
    }

def clean_old_temp_files():
    """Delete only regular files older than the configured age in user temp.

    Locked/inaccessible files are skipped. Symlinks are never followed.
    Empty directories are not removed.
    """
    temp_dir = Path(tempfile.gettempdir()).resolve()
    cutoff = time.time() - MIN_FILE_AGE_DAYS * 24 * 60 * 60
    removed_count = 0
    removed_bytes = 0
    skipped = 0

    for current, dirs, names in os.walk(temp_dir, topdown=True, followlinks=False):
        current_path = Path(current)
        safe_dirs = []
        for dirname in dirs:
            candidate = current_path / dirname
            try:
                if not candidate.is_symlink():
                    safe_dirs.append(dirname)
            except OSError:
                skipped += 1
        dirs[:] = safe_dirs

        for name in names:
            path = current_path / name
            try:
                if path.is_symlink() or not path.is_file():
                    skipped += 1
                    continue
                stat = path.stat()
                if stat.st_mtime >= cutoff:
                    continue
                size = stat.st_size
                path.unlink()
                removed_count += 1
                removed_bytes += size
            except (OSError, PermissionError):
                skipped += 1

    return {
        "removed_files": removed_count,
        "removed_bytes": removed_bytes,
        "skipped": skipped,
        "temp_dir": str(temp_dir),
        "age_days": MIN_FILE_AGE_DAYS,
    }
