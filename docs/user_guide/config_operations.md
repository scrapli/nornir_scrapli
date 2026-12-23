# Configuration Operations

nornir_scrapli provides Nornir tasks for the configuration Operations defined by
[nornir-operations](https://github.com/nornir-automation/nornir-operations). A user loads
a candidate configuration on a host, views the difference from the running configuration,
and then commits or discards it, with the same Operation on every supported platform.

The tasks replace the `cfg_*` tasks of the `1.x` line. nornir_scrapli does not register
them. Each user registers the tasks that the script needs, as shown below.

## Install the optional extra

The tasks need nornir-operations, which nornir_scrapli installs with the `operations`
extra:

```
pip install "nornir_scrapli[operations]"
```

nornir-operations is not published on PyPI yet, so this command cannot find it. Until it
is published, install it from its repository first:

```
pip install "nornir-operations @ git+https://github.com/nornir-automation/nornir-operations"
pip install "nornir_scrapli[operations]"
```

`import nornir_scrapli` does not import nornir-operations, so scripts that use only the
other tasks need no extra.

## Register the tasks the script uses

A registration key is made of the Operation name, the platform and the connection. One key
holds one task, either a sync task or an asyncio task. The following code registers the
sync `configure` task for `arista_eos` hosts that use the `scrapli` connection:

```python
from nornir.core.operations import OperationRegistry

from nornir_scrapli.operations.tasks import configure

OperationRegistry.register(
    operation="configure",
    platform="arista_eos",
    connection="scrapli",
    task=configure,
)
```

The module `nornir_scrapli.operations.tasks` has one sync task for each of the nine
Operations: `load_config`, `diff_config`, `discard_config`, `commit_config`,
`confirm_commit`, `rollback_config`, `get_commit_status`, `configure` and `get_config`.
The module `nornir_scrapli.operations.async_tasks` has an asyncio task with the same name
for each of them.

To use the asyncio task instead, register it for the same key with `replace=True`.
Without `replace=True`, Nornir refuses to register a second task for a key:

```python
from nornir_scrapli.operations.async_tasks import configure as async_configure

OperationRegistry.register(
    operation="configure",
    platform="arista_eos",
    connection="scrapli",
    task=async_configure,
    replace=True,
)
```

A key holds one task, so a script cannot use the sync and the asyncio task of one
Operation for the same platform at once. When a sync run reaches an asyncio task, Nornir
raises `AsyncTaskOnSyncRunError` for that host. Run asyncio tasks with the asyncio runner,
as described in [Asyncio Usage](asyncio.md).

After registration, run the Operation with `run_operation`:

```python
from nornir_operations.config import Configure, ConfigureInput

result = nr.run_operation(
    Configure,
    ConfigureInput(config="hostname lab-switch-1"),
    connection="scrapli",
).result()
```

## Use the scrapli platform name in the inventory

The registration key holds the platform string of the host as written in the inventory.
The tasks are written for the scrapli platform names:

- `arista_eos`
- `cisco_iosxe`
- `cisco_nxos`
- `juniper_junos`
- `cisco_iosxr`

A host with the NAPALM name `platform: eos`, `ios`, `nxos`, `junos` or `iosxr` does not
match a key registered under the scrapli name. Nornir fails that host with
`OperationNotRegisteredError`. Set the scrapli name as the platform of each host that runs
these tasks. The tasks do not support the NAPALM names.

## What each platform supports

The tasks use the `scrapli` connection only. They do not use `scrapli_netconf`.

| Platform | Candidate configuration | Commit comment (`message`) | Commit that waits for confirmation (`revert_in`) | Startup configuration (`source="startup"`) |
|---|---|---|---|---|
| `arista_eos` | Configuration session | Refused | Seconds, below 24 hours (upper limit not verified) | Supported |
| `cisco_iosxe` | File on flash | Refused | Whole minutes, 1 to 120 | Supported |
| `cisco_nxos` | File on bootflash | Refused | Refused | Supported |
| `juniper_junos` | File in `/var/tmp`, loaded into the shared configuration database | Supported | Whole minutes, 1 to 65535 | Refused |
| `cisco_iosxr` | Configuration session of the open connection | Supported | Refused | Refused |

On every platform:

- `get_config` with `sanitized=True` is refused.
- `get_config` with `clean=True` removes the header lines that the device adds. The rules
  come from scrapli_cfg.
- `get_config` reads the running configuration and the candidate configuration.
- `diff_config` fills `unified_diff`, `additions` and `subtractions` for a replace only.
- `get_commit_status` returns `revert_in` as `None`.
- A refused input raises `UnsupportedInput` with the name of the field, before the host
  changes.
- A `revert_in` value that the platform cannot use exactly is refused. The tasks do not
  round it.

On EOS, IOS-XE and NX-OS, `commit_config` copies the running configuration to the startup
configuration, unless the commit has `save=False`. On Junos and IOS-XR a commit persists
and there is no startup configuration, so the task accepts `save=False` and returns
`saved=False`.

On NX-OS and IOS-XR, `confirm_commit` raises `NoPendingCommit`, because no commit waits
for confirmation.

### Device commands and vendor documentation

The lists below name the main commands that the tasks send. The docstring of each platform
module lists every command with the source of its description. Where a platform below says
"not verified", the command was not checked against vendor documentation. The vendor pages
checked on 2026-12-04 are linked.

Arista EOS (`arista_eos`), module `nornir_scrapli.operations.platforms.arista_eos`:

- All commands are not verified. The Arista documentation site refused automated reading,
  so no command was checked against it.
- Commands: `configure session <name>`, `rollback clean-config`,
  `show session-config named <name>`, `show session-config named <name> diffs`,
  `configure session <name> abort`, `configure session <name> commit`,
  `configure session <name> commit timer <hh:mm:ss>`,
  `copy running-config flash:nornir_scrapli_rollback.cfg`,
  `configure replace flash:nornir_scrapli_rollback.cfg`,
  `show configuration sessions detail | json`, `copy running-config startup-config`.

Cisco IOS-XE (`cisco_iosxe`), module `nornir_scrapli.operations.platforms.cisco_iosxe`:

- All commands are not verified. No Cisco page that describes them for IOS-XE could be
  found.
- Commands: `tclsh` with `open`, `puts` and `close` to write the candidate file,
  `show archive config differences`, `show archive config incremental-diffs`,
  `delete /force`, `copy`, `configure replace <file> force`, `configure terminal revert timer`,
  `configure confirm`, `configure revert now`, `show archive config rollback timer`,
  `copy running-config startup-config`.

Cisco NX-OS (`cisco_nxos`), module `nornir_scrapli.operations.platforms.cisco_nxos`:

- `tclsh` and `tclquit`: [Scripting with Tcl, 9.3(x)](https://www.cisco.com/c/en/us/td/docs/switches/datacenter/nexus9000/sw/93x/progammability/guide/b-cisco-nexus-9000-series-nx-os-programmability-guide-93x/b-cisco-nexus-9000-series-nx-os-programmability-guide-93x_chapter_0100111.html)
- `terminal dont-ask`: [Configuration Commands, 9.3(x)](https://www.cisco.com/c/en/us/td/docs/switches/datacenter/nexus9000/sw/93x/command/reference/config/b_N9K_Config_Commands_93x/b_N9K_Config_Commands_93x_chapter_010100.html)
- `checkpoint file`, `rollback running-config file` and
  `show diff rollback-patch running-config file`: [Configuring Rollback, 10.3(x)](https://www.cisco.com/c/en/us/td/docs/dcn/nx-os/nexus9000/103x/configuration/system-management/cisco-nexus-9000-series-nx-os-system-management-configuration-guide-103x/m-configuring-rollback-10x.html)
- `delete`, `dir`, `show file` and `copy`: [File Systems, 9.2(x)](https://www.cisco.com/c/en/us/td/docs/switches/datacenter/nexus9000/sw/92x/fundamentals/configuration/guide/b-cisco-nexus-9000-nx-os-fundamentals-configuration-guide-92x/b-cisco-nexus-9000-nx-os-fundamentals-configuration-guide-92x_chapter_01001.html)
  (the `no-prompt` keyword of `delete` is not verified)
- Not verified: the Tcl commands that write the candidate file, `show running-config` and
  `show startup-config`.

Juniper Junos (`juniper_junos`), module `nornir_scrapli.operations.platforms.juniper_junos`:

- `start shell`: [start shell, 13.2](https://networkingdocs.hpe.com/documentation/en_US/junos13.2/topics/reference/command-summary/start-shell.html)
- `load override`, `load merge` and `load set`: [Loading Configuration Files](https://networkingdocs.hpe.com/documentation/us/en/software/junos/cli/topics/topic-map/junos-config-files-loading.html)
- `rollback`: [rollback](https://www.juniper.net/documentation/us/en/software/junos/cli-reference/topics/ref/command/rollback.html)
- `commit`, `commit confirmed` and `commit comment`: [commit](https://networkingdocs.hpe.com/documentation/us/en/software/junos/cli-reference/topics/ref/command/commit.html) and [commit, 13.2](https://networkingdocs.hpe.com/documentation/en_US/junos13.2/topics/reference/command-summary/commit.html)
- `show system commit`: [show system commit](https://networkingdocs.hpe.com/documentation/us/en/software/junos/cli-reference/topics/ref/command/show-system-commit.html)
- `file delete`: [file delete](https://www.juniper.net/documentation/us/en/software/junos/cli-reference/topics/ref/command/file-delete.html)
- Not verified: the shell commands that write the candidate file, `configure`,
  `exit configuration-mode`, `show | compare`, `run <command>` and the two `show
  configuration` commands that read the configuration.

Cisco IOS-XR (`cisco_iosxr`), module `nornir_scrapli.operations.platforms.cisco_iosxr`:

- `abort`, `commit`, `commit replace` and `comment`: [IOS XR 8000 reference](https://www.cisco.com/c/en/us/td/docs/iosxr/cisco8000/system-management/b-system-management/m-conf-mgmt-commands.html) and [ASR 9000 reference](https://www.cisco.com/c/en/us/td/docs/iosxr/asr9000/general-administration/command/b-general-administration-command-ios-xr-asr9000/m_yr_conf.html)
- `show configuration failed`, `show configuration changes diff`,
  `show configuration merge` and `rollback configuration last 1`: [IOS XR 8000 reference](https://www.cisco.com/c/en/us/td/docs/iosxr/cisco8000/system-management/b-system-management/m-conf-mgmt-commands.html)
- `show commit changes diff`: [CRS 5.3 reference](https://www.cisco.com/c/en/us/td/docs/routers/crs/software/crs_r5-3/sysman/command/reference/b-sysman-cr53xcrs/b-sysman-cr53xcrs_chapter_0110.html)
- Not verified: `configure terminal`, `show running-config` in configuration mode, the
  question that `commit replace` asks and its answer.

## Limits

Every platform has these limits:

- `confirm_commit` and `rollback_config` raise `CandidateAlreadyLoaded` while a candidate
  configuration is loaded on the connection. Run `discard_config` or `commit_config`
  first.
- When `configure` fails and the connection then fails during the discard that `configure`
  runs, the task reports the first error, not the connection error. The connection may
  still record the candidate configuration as loaded. Run `discard_config`.
- If the connection closes between `load_config` and `commit_config`, for example after
  `nr.close_connections()`, the connection no longer records the candidate configuration,
  and `commit_config` raises `NoCandidateLoaded`. On Junos and IOS-XR, closing the
  connection while a candidate configuration is loaded also waits until the timeout (see
  the sections of these platforms below).
- Commits, configuration replaces, rollbacks and copies of the configuration wait up to 90
  seconds for the device to answer. The commands are listed below. Other commands use the
  `operation_timeout_ns` of the connection.
  - EOS: `configure session <name> commit` (with or without a timer),
    `configure replace` and `copy running-config startup-config`.
  - IOS-XE: `configure replace`, `copy <candidate file> running-config` and
    `copy running-config startup-config`.
  - NX-OS: `checkpoint file`, `rollback running-config file`,
    `copy <candidate file> running-config` and `copy running-config startup-config`.
  - Junos: every `commit`, including the `commit` that follows `rollback 1`.
  - IOS-XR: every `commit` and `rollback configuration last 1`.
- On EOS, IOS-XE and NX-OS, when the copy of the running configuration to the startup
  configuration fails after a successful commit, `commit_config` and `configure` raise
  `CommitConfigError`, although the running configuration has changed. Run
  `rollback_config` to restore the previous configuration, or copy the running
  configuration to the startup configuration on the device.
- The tasks were tested only against the FakeNOS simulator, not against a device. Many
  device commands are marked "not verified" in the platform modules: all commands on EOS
  and on IOS-XE.
- One registration key holds one task, either sync or asyncio.
- `get_commit_status` returns `revert_in` as `None` on every platform.

### Rollback restores the last commit made with these tasks

- On EOS, IOS-XE and NX-OS, `commit_config` first saves a copy of the running
  configuration on the device. `rollback_config` restores that copy, so it undoes only the
  last commit made with these tasks. A change made in another way, or an earlier commit, is
  not restored.
- On Junos, `rollback_config` runs `rollback 1` and `commit`.
- On IOS-XR, `rollback_config` runs `rollback configuration last 1`.
- When a commit waits for confirmation, `rollback_config` cancels that commit instead.

### Arista EOS

- Banner lines, such as `banner motd` and other multi-line input that waits for a prompt,
  cannot be loaded.
- Each `load_config` opens a configuration session named `nornir_scrapli_` followed by
  eight hexadecimal digits. If a script stops before it commits or discards the session,
  EOS keeps the session, and the tasks do not remove it. To list the sessions, run
  `show configuration sessions` on the device. To remove one, run
  `configure session <name> abort`.

### Cisco IOS-XE

- The host must use the default `file prompt alert`. The settings `file prompt quiet` and
  `file prompt noisy` are not supported.
- `revert_in` is whole minutes from 1 to 120, which is 60 to 7200 seconds in multiples of
  60. A commit that waits for confirmation needs the `archive` feature of the device.
- A `?` in a configuration line, written through Tcl, may be read as a request for CLI
  help. This is not verified on a device.

### Cisco NX-OS

- `revert_in` is refused with `UnsupportedInput`, and `get_commit_status` never reports a
  commit that waits.
- A replace needs a candidate configuration in checkpoint format. NAPALM documents the same
  requirement ([NAPALM NX-OS support](https://github.com/napalm-automation/napalm/blob/develop/docs/support/nxos.rst)).
  The device refuses a plain configuration.
- The tasks send `terminal dont-ask`, which stays on for the rest of the connection.
- `load_config` writes the candidate file from the Tcl shell, then sends `tclquit`. If
  `tclquit` fails, the connection can stay in the Tcl shell, and the tasks do not leave
  it: the next commands on that connection are sent to the Tcl shell.
- `commit_config` deletes the previous rollback file before it saves a new one with
  `checkpoint file`. If `checkpoint file` then fails, the device has no rollback file, and
  `rollback_config` raises `RollbackConfigError` until a later commit saves one.
- The text `Copy complete`, which a merge prints on success, is assumed from other sources
  and is not verified on a device.

### Juniper Junos

- The tasks load the candidate configuration into the shared configuration database
  without a lock (`configure`). Uncommitted changes of other users are part of the diff
  and of the commit. The loaded changes stay on the device until they are committed or
  discarded, even when the connection closes, so the next load and commit by anyone on
  the device includes them.
- While a candidate configuration is loaded, closing the connection, or running another
  task that leaves configuration mode on the same connection (such as `send_command`),
  makes scrapli leave configuration mode. The device then asks whether to exit with
  uncommitted changes, a question that scrapli does not answer, so the run waits until
  the timeout. Run `discard_config` or `commit_config` first.
- The candidate is the file `/var/tmp/nornir_scrapli_candidate.cfg`, written from the
  normal shell. In `csh`, a `!` followed by a word in a configuration line is refused,
  because `csh` reads it as history expansion.
- Only lines that start with `set` or `delete` are loaded with `load set`. Lines that start
  with `activate`, `deactivate`, `insert` or `edit` are not supported.
- `revert_in` is whole minutes from 1 to 65535, which is a multiple of 60 seconds.
- A commit message that contains `"`, `\` or a line break is refused. On Junos 24.2R1 and
  later with `force-commit-log`, the device refuses a commit without a message.
- `save=False` is accepted, and the result always has `saved=False`, because commits
  persist. `get_config` with `source="startup"` is refused.

### Cisco IOS-XR

- `revert_in` is refused. The Cisco documentation read has no command that reports a commit
  waiting for confirmation (the documented range of `commit confirmed` is 30 to 300
  seconds). A trial commit made outside these tasks is not detected, and `rollback_config`
  rolls back the last commit instead of cancelling the trial.
- The candidate configuration exists only in the configuration session of the open
  connection.
- While a candidate configuration is loaded, closing the connection, or running another
  task that leaves configuration mode on the same connection (such as `send_command`),
  makes scrapli send `end`. The device then asks whether to commit the uncommitted
  changes, a question that scrapli does not answer, so the run waits until the timeout.
  Run `discard_config` or `commit_config` first. Whether the device keeps or removes the
  uncommitted changes when the connection then drops is not known: it was not verified.
- A commit message that contains a line break or `?` is refused.
- Lines of a candidate that are `commit`, `abort` or `exit` at the top level are refused.
  Lines that are `end` are skipped.
- `save=False` is accepted, and the result always has `saved=False`.
  `get_config` with `source="startup"` is refused.
