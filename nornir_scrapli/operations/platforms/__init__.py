"""Platform modules for the scrapli Operations, keyed by scrapli platform name."""

from nornir_scrapli.operations.platforms.arista_eos import AristaEos

PLATFORMS: dict = {"arista_eos": AristaEos()}
