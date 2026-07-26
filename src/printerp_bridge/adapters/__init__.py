"""Printer protocol adapters."""
from printerp_bridge.adapters.base import PrinterAdapter, TelemetryPoint, ControlResult
from printerp_bridge.adapters.moonraker import MoonrakerAdapter
from printerp_bridge.adapters.prusalink import PrusaLinkAdapter
from printerp_bridge.adapters.octoprint import OctoPrintAdapter
from printerp_bridge.adapters.bambu_lan import BambuLanAdapter
from printerp_bridge.adapters.bambu_cloud import BambuCloudAdapter

ADAPTERS: dict[str, type[PrinterAdapter]] = {
    "moonraker": MoonrakerAdapter,
    "prusalink": PrusaLinkAdapter,
    "octoprint": OctoPrintAdapter,
    "bambu_lan": BambuLanAdapter,
    "bambu_cloud": BambuCloudAdapter,
}

# mDNS service type -> adapter name. Adapters opt-in by adding their service here.
# Future: each adapter could expose MDNS_SERVICE_TYPE attribute and we'd auto-collect.
MDNS_SERVICE_TYPES: dict[str, str] = {
    "_moonraker._tcp.local.": "moonraker",
    "_prusalink._tcp.local.": "prusalink",
    "_octoprint._tcp.local.": "octoprint",
    "_bambulab._tcp.local.": "bambu_lan",
}
