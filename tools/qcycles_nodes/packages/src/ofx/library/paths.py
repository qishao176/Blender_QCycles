from pathlib import Path
import tempfile

def session(prefix):
    return Path(tempfile.mkdtemp(prefix=prefix+'_'))
