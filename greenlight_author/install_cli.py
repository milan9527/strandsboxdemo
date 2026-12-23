"""Install the pinned native coding-agent host; AWS's plugin is installed separately."""
import base64
import hashlib
import io
from pathlib import Path
import tarfile
from urllib.request import urlopen

URL = "https://registry.npmjs.org/@anthropic-ai/claude-code-linux-arm64/-/claude-code-linux-arm64-2.1.357.tgz"
INTEGRITY = "nlk6ddY0na3Gk3u70eyLv/kJPeAUZ+eJqGSY377alL2zvZ+3yJbCriHhmQGgBD9QsiAgLjrAqYufE8Di++14pg=="

with urlopen(URL, timeout=120) as response:
    data = response.read()
if base64.b64encode(hashlib.sha512(data).digest()).decode() != INTEGRITY:
    raise ValueError("Claude Code package integrity mismatch")
with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
    matches = [entry for entry in archive.getmembers() if entry.isfile() and entry.name.endswith("/claude")]
    if len(matches) != 1:
        raise ValueError("Expected one native Claude Code binary")
    binary = Path("/usr/local/bin/claude")
    binary.write_bytes(archive.extractfile(matches[0]).read())
    binary.chmod(0o755)
