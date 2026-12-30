"""The publish workflow's last check before upload: PyPI never lets a version be replaced,
so it may pass only when the tag, both built files and the installed package agree."""

import itertools
import os
import subprocess
import textwrap
from pathlib import Path

WORKFLOW = Path(__file__).parents[1] / ".github" / "workflows" / "publish.yml"
TAGS = ["v1.2.3", "v1.2.4", "1.2.3", "main", "v1.2.3-extra"]
BUILT = ["1.2.3", "1.2.4", "1.2.4.dev1+g60bff17", None]
REPORTED = ["1.2.3", "1.2.4", "1.2.4.dev1+g60bff17"]
ALLOWED = {
    ("v1.2.3", "1.2.3", "1.2.3", "1.2.3"),
    ("v1.2.4", "1.2.4", "1.2.4", "1.2.4"),
}


def _check_script() -> str:
    step = WORKFLOW.read_text().split("- name: Verify the release tag matches the built packages\n")[1]
    return textwrap.dedent(step.split("run: |\n")[1].split("\n\n")[0])


def test_only_matching_release_reaches_upload(tmp_path):
    script = _check_script()
    # Stands in for installing the wheel and asking it for its version.
    uvx = tmp_path / "uvx"
    uvx.write_text('#!/bin/sh\necho "$REPORTED"\n')
    uvx.chmod(0o755)
    passed = set()
    for number, case in enumerate(itertools.product(TAGS, BUILT, BUILT, REPORTED)):
        tag, wheel, sdist, reported = case
        dist = tmp_path / str(number) / "dist"
        dist.mkdir(parents=True)
        if wheel:
            (dist / f"bibcite_cli-{wheel}-py3-none-any.whl").touch()
        if sdist:
            (dist / f"bibcite_cli-{sdist}.tar.gz").touch()
        env = {"PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}", "RELEASE_TAG": tag, "REPORTED": reported}
        run = subprocess.run(["bash", "-e", "-c", script], cwd=dist.parent, env=env, capture_output=True)
        if run.returncode == 0:
            passed.add(case)
    assert passed == ALLOWED
