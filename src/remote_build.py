import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import NamedTuple


ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = 'build.yml'


class Job(NamedTuple):
    target: str
    package: bool
    run_id: int
    url: str


def capture(*command: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        list(command), cwd=ROOT, capture_output=True,
        encoding='utf-8', errors='replace', check=False,
    )


def output_of(*command: str, failure: str) -> str:
    result = capture(*command)
    if result.returncode:
        sys.exit(f'{failure}\n{result.stderr.strip()}'.strip())
    return result.stdout.strip()


def preflight() -> tuple[str, str]:
    if shutil.which('gh') is None:
        sys.exit('Building for the other OS needs the GitHub CLI: https://cli.github.com')
    output_of('gh', 'auth', 'status', failure='The GitHub CLI is not signed in. Run: gh auth login')
    if output_of('git', 'status', '--porcelain', failure='Could not read the git status.'):
        sys.exit('GitHub builds only pushed code, and you have uncommitted changes. '
                 'Commit and push them first.')
    branch = output_of('git', 'branch', '--show-current', failure='Could not read the git branch.')
    if not branch:
        sys.exit('Check out a branch before building for the other OS.')
    head = output_of('git', 'rev-parse', 'HEAD', failure='Could not read the current commit.')
    remote = output_of('git', 'ls-remote', 'origin', f'refs/heads/{branch}',
                       failure='Could not reach origin.')
    if remote.split()[:1] != [head]:
        sys.exit(f'GitHub does not have your latest commit. Run: git push origin {branch}')
    output_of('gh', 'workflow', 'view', WORKFLOW,
              failure=f'GitHub cannot find {WORKFLOW}. Push .github/workflows/{WORKFLOW} '
                      'to the default branch.')
    return branch, head


def start(target: str, package: bool, branch: str, sha: str) -> Job:
    request = uuid.uuid4().hex[:12]
    output_of(
        'gh', 'workflow', 'run', WORKFLOW, '--ref', branch,
        '-f', f'target={target}',
        '-f', f'package={str(package).lower()}',
        '-f', f'sha={sha}',
        '-f', f'request={request}',
        failure='Could not start the GitHub build.',
    )
    for _ in range(30):
        listed = output_of(
            'gh', 'run', 'list', '--workflow', WORKFLOW, '--limit', '20',
            '--json', 'databaseId,displayTitle,url',
            failure='Could not list the GitHub builds.',
        )
        for run in json.loads(listed or '[]'):
            if request in run['displayTitle']:
                print(f'GitHub is building for {target}: {run["url"]}', flush=True)
                return Job(target, package, run['databaseId'], run['url'])
        time.sleep(2)
    sys.exit('The GitHub build was started but did not appear. Check the Actions tab.')


def finish(job: Job, dist: Path) -> Path:
    env = dict(os.environ)
    if not sys.stdout.isatty():
        env.setdefault('GH_FORCE_TTY', '100')
    try:
        subprocess.run(['gh', 'run', 'watch', str(job.run_id), '--exit-status'],
                       cwd=ROOT, env=env, check=True)
    except subprocess.CalledProcessError:
        sys.exit(f'The GitHub build did not succeed: {job.url}')

    dist.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dist) as temp:
        folder = Path(temp) / 'download'
        output_of('gh', 'run', 'download', str(job.run_id), '--name', f'BetterPDF-{job.target}',
                  '--dir', str(folder), failure=f'Could not download the build: {job.url}')
        if job.target == 'win' and not job.package:
            built, wanted = folder, dist / 'BetterPDF'
        else:
            files = list(folder.iterdir()) if folder.is_dir() else []
            if len(files) != 1:
                sys.exit(f'The download did not contain one build file: {job.url}')
            built, wanted = files[0], dist / files[0].name
        if wanted.is_dir():
            shutil.rmtree(wanted)
        built.replace(wanted)
    return wanted
