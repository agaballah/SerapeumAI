"""Use Windows extended-length I/O paths without changing stored identities."""
import os
import ntpath


def windows_io_path(path):
    """Normalize a trusted absolute filesystem path for local Windows I/O."""
    value = os.fspath(path)
    if value.startswith(('\\\\?\\', '\\\\.\\')):
        return value
    value = ntpath.abspath(value)
    if value.startswith('\\\\'):
        return '\\\\?\\UNC\\' + value[2:]
    return '\\\\?\\' + value


def io_path(path):
    return windows_io_path(path) if os.name == 'nt' else os.fspath(path)
