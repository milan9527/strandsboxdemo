"""Install the unmodified official preview SDK model locally; do not redistribute it."""
import hashlib
import io
from pathlib import Path
from urllib.request import urlopen
import zipfile

URL = "https://downloads.aws.com/aws-greenlight/plugins/LTS/aws-greenlight-toolkit-0.2.2-1.zip"
SHA256 = "25d6a4843d80400b1441f197e5683faef6fbc8318c0c013432da176dfeb54dfe"
MEMBER = ("aws-greenlight-for-agents/plugins/greenlight-for-agents/skills/agent-policies/"
          "scripts/services/models/rpcv2cbor/greenlight/2025-08-27/service-2.json")


def install(toolkit_dir=None):
    with urlopen(URL, timeout=60) as response:
        archive = response.read(32 * 1024 * 1024)
    if hashlib.sha256(archive).hexdigest() != SHA256:
        raise ValueError("AWS Greenlight release checksum differs from pinned 0.2.2")
    with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
        path = Path(__file__).with_name("models") / "greenlight/2025-08-27/service-2.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(bundle.read(MEMBER))
        (path.parents[2] / "AWS-LICENSE.txt").write_bytes(bundle.read("aws-greenlight-for-agents/LICENSE"))
        if toolkit_dir:
            destination = Path(toolkit_dir).resolve()
            for item in bundle.infolist():
                target = (destination / item.filename).resolve()
                if not target.is_relative_to(destination):
                    raise ValueError("Unsafe official toolkit archive path")
            bundle.extractall(destination)
    print("Installed official AWS Greenlight 0.2.2 preview service model")


if __name__ == "__main__":
    import os
    install(os.environ.get("GREENLIGHT_TOOLKIT_DIR"))
