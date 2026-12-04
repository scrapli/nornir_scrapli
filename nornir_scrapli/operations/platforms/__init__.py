"""Platform modules for the scrapli Operations, keyed by scrapli platform name."""

from nornir_scrapli.operations.platforms.arista_eos import AristaEos
from nornir_scrapli.operations.platforms.cisco_iosxe import CiscoIosxe
from nornir_scrapli.operations.platforms.cisco_nxos import CiscoNxos

PLATFORMS: dict = {
    "arista_eos": AristaEos(),
    "cisco_iosxe": CiscoIosxe(),
    "cisco_nxos": CiscoNxos(),
}
