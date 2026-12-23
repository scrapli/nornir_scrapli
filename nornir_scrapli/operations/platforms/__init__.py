"""Platform modules for the scrapli Operations, keyed by scrapli platform name."""

from nornir_scrapli.operations.platforms.arista_eos import AristaEos
from nornir_scrapli.operations.platforms.base import Platform
from nornir_scrapli.operations.platforms.cisco_iosxe import CiscoIosxe
from nornir_scrapli.operations.platforms.cisco_iosxr import CiscoIosxr
from nornir_scrapli.operations.platforms.cisco_nxos import CiscoNxos
from nornir_scrapli.operations.platforms.juniper_junos import JuniperJunos

PLATFORMS: dict[str, Platform] = {
    "arista_eos": AristaEos(),
    "cisco_iosxe": CiscoIosxe(),
    "cisco_iosxr": CiscoIosxr(),
    "cisco_nxos": CiscoNxos(),
    "juniper_junos": JuniperJunos(),
}
