# Installation


## Standard Installation

nornir_scrapli 1.6.0 requires Python 3.10 or later and Nornir 3.7.0 or later.

**nornir_scrapli 1.6.0 is the last release to support Python 3.10.**
Upgrade to Python 3.11 or later before installing the next release.

Install the release line that matches your scrapli version:

```
# scrapli v1
pip install "nornir-scrapli>=1,<2"

# scrapli v2
pip install "nornir-scrapli>=2,<3"
```

For [asyncio tasks](asyncio.md) on scrapli v1, install the `asyncio` extra with
`pip install "nornir-scrapli[asyncio]>=1.6,<2"`.

Each `1.x` release, except pre-releases such as `1.6.0a1`, is also published with a calendar version, such as
`2026.10.30`. Without a version constraint, `pip install nornir-scrapli` installs the latest calendar version, which
uses scrapli v1. Calendar versions will later follow `2.x` instead. See [Versioning](versioning.md) for details.


## Installing from a branch

To install the bug fixes for `1.x` from the `main` branch:

```
pip install git+https://github.com/scrapli/nornir_scrapli@main
```

To install the next `1.x` minor release from the `develop-v1` branch:

```
pip install git+https://github.com/scrapli/nornir_scrapli@develop-v1
```

To install the `2.x` line from the `develop` branch:

```
pip install git+https://github.com/scrapli/nornir_scrapli@develop
```


## Installation from Source

To install from source:

```
git clone https://github.com/scrapli/nornir_scrapli
cd nornir_scrapli
pip install .
```


## Supported Platforms

As for platforms to *run* scrapli on -- it has and will be tested on MacOS and Ubuntu regularly and should work on any
 POSIX system. Windows at one point was being tested very minimally via GitHub Actions builds, however this is no
  longer the case as it is just not worth the effort. While scrapli should work on Windows when using the paramiko or
   ssh2-python transport drivers, it is not "officially" supported. It is *strongly* recommended/preferred for folks
    to use WSL/Cygwin instead of Windows.
