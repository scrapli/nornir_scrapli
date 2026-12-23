"""Run project checks in locked uv environments."""

import nox

nox.options.default_venv_backend = "uv"
nox.options.error_on_missing_interpreters = True
nox.options.sessions = [
    "unit_tests-3.13",
    "ruff",
    "mypy",
]


def sync(session, group, *args):
    """Install locked dependencies into the session environment."""
    session.run(
        "uv",
        "sync",
        "--locked",
        "--python",
        str(session.python),
        "--no-default-groups",
        "--group",
        group,
        "--no-editable",
        "--reinstall-package",
        "nornir-scrapli",
        *args,
        env={"UV_PROJECT_ENVIRONMENT": session.virtualenv.location},
        external=True,
    )


@nox.session(python=["3.10", "3.11", "3.12", "3.13", "3.14"])
def unit_tests(session):
    """Run unit tests on supported Python versions."""
    sync(session, "test")
    package_path = session.run(
        "python",
        "-I",
        "-c",
        "import pathlib, nornir_scrapli; print(pathlib.Path(nornir_scrapli.__file__).parent)",
        silent=True,
    ).strip()
    session.run(
        "pytest",
        f"--cov={package_path}",
        "--cov-report=xml",
        "--cov-report=term",
        "tests/unit",
        *session.posargs,
    )


@nox.session(python="3.13")
def functional_tests(session):
    """Run functional tests against fake devices."""
    sync(session, "functional")
    test_args = session.posargs or ["tests/functional"]
    session.run("pytest", *test_args)


@nox.session(python=["3.13", "3.14"])
def genie(session):
    """Exercise optional parsers on a compatible interpreter."""
    sync(session, "test", "--extra", "genie")
    session.run("python", "-c", "import genie.conf; import genie.libs.parser; import pyats")
    session.run("pytest", "tests/unit", *session.posargs)


@nox.session(python="3.13")
def unit_tests_min_scrapli(session):
    """Verify the minimum supported scrapli version in an isolated environment."""
    sync(session, "test")
    session.run(
        "uv",
        "pip",
        "install",
        "--python",
        session.virtualenv.location,
        "scrapli==2026.11.11",
        external=True,
    )
    session.run(
        "python",
        "-I",
        "-c",
        "from importlib.metadata import version; assert version('scrapli') == '2026.11.11'",
    )
    session.run("pytest", "tests/unit", *session.posargs)


@nox.session(python="3.13")
def ruff(session):
    """Check formatting, imports, and lint rules."""
    sync(session, "lint")
    session.run("ruff", "format", "--check", ".")
    session.run("ruff", "check", ".")


@nox.session(python="3.13")
def mypy(session):
    """Check types against the minimum supported Python version."""
    sync(session, "lint")
    session.run("mypy", "--strict", "nornir_scrapli/", "tests/typing/")


@nox.session(python="3.13")
def docs(session):
    """Build documentation in strict mode."""
    sync(session, "docs")
    session.run("mkdocs", "build", "--clean", "--strict")


@nox.session(venv_backend="none")
def build(session):
    """Build distributions in an isolated build environment."""
    session.run("uv", "build", "--python", "3.13", external=True)


@nox.session(venv_backend="none")
def release_check(session):
    """Check the release versions; pass `-- --tag <version> --pypi`."""
    session.run(
        "uv",
        "run",
        "--no-project",
        "--python",
        "3.13",
        "python",
        "scripts/release.py",
        "check",
        *session.posargs,
        external=True,
    )
