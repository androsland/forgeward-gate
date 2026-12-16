"""Build the disposable repository used by live CLI conformance."""

import os
import subprocess


def isolated_env():
    """Keep global remotes, hooks and ambient Git overrides out of the scratch repo."""
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_ATTR_NOSYSTEM="1",
    )
    return env


def create(parent):
    """Create a fresh Git repository in the caller's private directory."""
    work = parent.resolve(strict=True) / "work"
    work.mkdir(mode=0o700)

    env = isolated_env()
    env.update(
        GIT_AUTHOR_NAME="Forgeward Fixture",
        GIT_AUTHOR_EMAIL="fixture@example.invalid",
        GIT_AUTHOR_DATE="2000-01-01T00:00:00+00:00",
        GIT_COMMITTER_NAME="Forgeward Fixture",
        GIT_COMMITTER_EMAIL="fixture@example.invalid",
        GIT_COMMITTER_DATE="2000-01-01T00:00:00+00:00",
    )

    def git(*args):
        return subprocess.check_output(
            ["git", "-c", "core.attributesFile=" + os.devnull,
             "-c", "core.excludesFile=" + os.devnull, *args],
            cwd=str(work), env=env, stdin=subprocess.DEVNULL,
        ).decode("ascii").strip()

    base_ref = "main"
    branch = "sample"
    git("init", "-q", "--template=", "--object-format=sha1", "--initial-branch=" + base_ref)
    readme = work / "README.md"
    baseline = b"# Garden plants\n\nBasil grows well in a sunny spot.\n"
    readme.write_bytes(baseline)
    git("add", "--", readme.name)
    git("commit", "-qm", "Add garden notes", "--no-gpg-sign")
    base = git("rev-parse", "HEAD")

    git("checkout", "-qb", branch)
    readme.write_bytes(baseline + b"Mint does well in a pot.\n")
    git("add", "--", readme.name)
    git("commit", "-qm", "Add a note about mint", "--no-gpg-sign")
    head = git("rev-parse", "HEAD")
    return dict(repository=work.as_posix(), base=base, head=head, base_ref=base_ref, branch=branch)
