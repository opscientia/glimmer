"""Find container images registered in a DataLad dataset, including subdatasets.

Reads `.datalad/config` directly, so a lookup needs neither DataLad nor a downloaded
image. Works with https://github.com/ReproNim/containers installed as a subdataset:

    datalad install -d . -s ///repronim/containers code/containers
    glimmer run --experiment <id> --container-name code/containers/bids-mriqc -- <command>
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess


def registered_image(root: Path, name: str) -> Path:
    """Return the image path for `name`, or `<subdataset>/<name>`, under `root`.

    Raises LookupError when the name is not registered or its image path leaves the dataset.
    """
    root = Path(root).absolute()
    prefix, _, short = name.rpartition("/")
    dataset = root / prefix
    if name.startswith("/") or not dataset.resolve().is_relative_to(root.resolve()):
        raise LookupError(f"container `{name}` is outside {root}")
    config = dataset / ".datalad" / "config"
    if not config.is_file():
        raise LookupError(f"no .datalad/config in {dataset}")
    found = subprocess.run(
        ["git", "config", "--file", str(config), "--get-all", f"datalad.containers.{short}.image"],
        capture_output=True, text=True,
    )
    images = found.stdout.splitlines()
    if found.returncode or len(images) != 1:
        raise LookupError(f"container `{short}` is not registered exactly once in {config}")
    image = dataset / images[0]
    # A git-annex link may point into a parent dataset's .git, so check only its folder.
    annexed = image.is_symlink() and "annex/objects" in os.readlink(image).replace("\\", "/")
    inside = image.parent if annexed else image
    if not inside.resolve().is_relative_to(dataset.resolve()):
        raise LookupError(f"image for `{name}` points outside its dataset")
    return image
