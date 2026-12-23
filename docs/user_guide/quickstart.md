# Quick Start Guide

## Installation

Use the `2.x` constraint to install the plugin for scrapli v2. An unconstrained install
selects the calendar release for scrapli v1. See [Installation](installation.md).

```
pip install "nornir-scrapli>=2,<3"
```


## A Simple Example

Example config file:

```yaml
---
inventory:
  plugin: YAMLInventory
  options:
    host_file: "nornir_data/hosts.yaml"
    group_file: "nornir_data/groups.yaml"
    defaults_file: "nornir_data/defaults.yaml"
```

Example inventory file (host/group/default, see "real" Nornir docs for lots more info!) -- please notice that there
 is a `scrapli` and a `scrapli_netconf` connection type here!:
```yaml
---
iosxe-1:
  hostname: 172.18.0.11
  connection_options:
    scrapli:
      platform: cisco_iosxe
      port: 22
      extras:
        transport: {kind: bin, ssh_config_path: ~/.ssh/config}
    scrapli_netconf:
      port: 830
      extras:
        transport: {kind: bin, ssh_config_path: ~/.ssh/config}
```

The `scrapli_netconf` connection uses scrapli v2's native NETCONF support and
does not require a platform.


```python
from nornir import InitNornir
from nornir_scrapli.tasks import (
    get_prompt,
    send_command,
    send_configs
)

nr = InitNornir(config_file="nornir_data/config.yaml")

prompt_results = nr.run(task=get_prompt)
command_results = nr.run(task=send_command, command="show version")
config_results = nr.run(
    task=send_configs,
    configs=["interface loopback123", "description nornir_scrapli was here"],
)

print("get_prompt result:")
print(prompt_results["iosxe-1"].result)
print("send_command result:")
print(command_results["iosxe-1"].result)
print("send_configs result:")
print(config_results["iosxe-1"].result)
```

```
$ python my_scrapli_script.py
get_prompt result:
3560CX#
send_command result:
Cisco IOS Software, C3560CX Software (C3560CX-UNIVERSALK9-M), Version 15.2(4)E7, RELEASE SOFTWARE (fc2)
<SNIP>
send_configs result:


```

Netconf tasks are imported from the same package and in the same fashion as the "core" `scrapli` tasks:

```python
from nornir_scrapli.tasks import (
    netconf_lock,
    netconf_unlock,
    netconf_edit_config,
    netconf_get,
    netconf_get_config,
    netconf_rpc
)
```

And are executed in the same fashion as well:

```python
config = """<config>
    <interfaces xmlns="urn:ietf:params:xml:ns:yang:ietf-interfaces">
        <interface>
            <name>GigabitEthernet1</name>
            <description>scrapli was here!</description>
        </interface>
    </interfaces>
</config>"""
result = nr.run(task=netconf_edit_config, config=config)
print(result['iosxe-1'][0].result)
print(result['iosxe-1'][0].scrapli_response.rpc_errors)
```

For `netconf_edit_config`, `result` contains the reply XML. The native
`scrapli_response` also exposes `elapsed_time_seconds`, `result_raw` and `rpc_errors`.


## Additional Examples

- [NETCONF Usage](https://github.com/scrapli/nornir_scrapli/tree/develop/examples/basic_netconf_usage)
- [Structured Data](https://github.com/scrapli/nornir_scrapli/tree/develop/examples/structured_data)
