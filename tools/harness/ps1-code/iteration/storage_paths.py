"""Use an existing Sweet Storage lease supplied by the caller."""
import os
from hot_codegen.client import sweet_root


def leased_root():
    path = sweet_root()
    for key in ('TEMP', 'TMP', 'TMPDIR'):
        os.environ[key] = str(path)
    return path
