"""BambuCloudAdapter — telemetry AND control via Bambu's cloud MQTT.

Why a separate adapter: recent Bambu firmware blocks arbitrary G-code
(`gcode_line`, e.g. G28 home / M106 fan) over the LAN MQTT broker, so
BambuLanAdapter can monitor but cannot home/move. The cloud MQTT channel
(us.mqtt.bambulab.com), authenticated with the account access token, IS
privileged — it is what Bambu Studio / Handy use — so G-code control works.

Auth token is obtained + stored by `bambu_cloud_auth` (run the cloud login
first). This adapter reads it from the encrypted bridge config; the printer
record only needs adapter="bambu_cloud" + serial_number. Reuses all of
BambuLanAdapter's report parsing + paho callbacks; only the connection creds
and the control surface differ.
"""
from __future__ import annotations

import asyncio
import logging
import ssl

import paho.mqtt.client as mqtt

from printerp_bridge import bambu_cloud_auth as cloud_auth
from printerp_bridge.adapters.base import ControlResult, PrinterAdapter, TelemetryPoint
from printerp_bridge.adapters.bambu_lan import BambuLanAdapter

log = logging.getLogger(__name__)


class BambuCloudAdapter(BambuLanAdapter):
    """Bambu cloud MQTT adapter — monitor + full control (home/pause/resume/stop)."""

    def __init__(
        self,
        printer_id: str,
        name: str,
        serial_number: str = "",
        host: str = "",          # accepted for _build_adapter compat; ignored (cloud broker used)
        port: int = 8883,        # accepted for compat; cloud is 8883
        api_key: str = "",       # accepted for compat; ignored (token comes from config)
        username: str = "",
        access_token: str = "",
        region: str = "",
    ) -> None:
        # Bypass BambuLanAdapter.__init__ (it validates api_key/serial for LAN).
        PrinterAdapter.__init__(self, printer_id, name)

        creds = cloud_auth.load_credentials() or {}
        self._cloud_username = username or creds.get("username", "")
        self._cloud_token = access_token or creds.get("access_token", "")
        region = region or creds.get("region", "us")
        self.serial_number = serial_number

        if not self.serial_number:
            raise ValueError("BambuCloudAdapter requires serial_number")
        if not self._cloud_username or not self._cloud_token:
            raise ValueError(
                "BambuCloudAdapter needs Bambu cloud credentials — run the cloud "
                "login first (python -m printerp_bridge.bambu_cloud_login)"
            )

        self.host = cloud_auth.REGIONS.get(region, cloud_auth.REGIONS["us"])["mqtt"]
        self.port = 8883
        self.region = region
        self.access_code = self._cloud_token  # satisfies inherited references

        # Mirror BambuLanAdapter's runtime state
        self._client: mqtt.Client | None = None
        self._connected = False
        self._connect_event = asyncio.Event()
        self._connect_rc: int | None = None
        self._update_queue: asyncio.Queue[TelemetryPoint | None] = asyncio.Queue()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._state_cache: dict = {}

    async def connect(self) -> None:
        self._loop = asyncio.get_running_loop()

        if hasattr(mqtt, "CallbackAPIVersion"):
            self._client = mqtt.Client(
                client_id=f"printerp-bambucloud-{self.printer_id}",
                callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            )
        else:
            self._client = mqtt.Client(client_id=f"printerp-bambucloud-{self.printer_id}")

        # Cloud auth: username u_<uid>, password = account access token.
        self._client.username_pw_set(self._cloud_username, self._cloud_token)

        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        self._client.tls_set_context(ctx)

        self._client.reconnect_delay_set(min_delay=1, max_delay=60)
        self._client.on_connect = self._handle_connect
        self._client.on_disconnect = self._handle_disconnect
        self._client.on_message = self._handle_message

        self._client.connect_async(self.host, self.port, keepalive=60)
        self._client.loop_start()

        try:
            await asyncio.wait_for(self._connect_event.wait(), timeout=10.0)
        except asyncio.TimeoutError:
            self._client.loop_stop()
            self._client.disconnect()
            self._client = None
            raise ConnectionError(
                f"BambuCloudAdapter[{self.printer_id}] timed out connecting to {self.host}:{self.port}"
            )

        if self._connect_rc != 0:
            rc = self._connect_rc
            self._client.loop_stop()
            self._client.disconnect()
            self._client = None
            raise ConnectionError(
                f"BambuCloudAdapter[{self.printer_id}] CONNACK rc={rc} "
                f"(token expired or wrong username — re-run cloud login)"
            )

        topic = f"device/{self.serial_number}/report"
        self._client.subscribe(topic, qos=0)
        # nudge a full status push so we get a complete first frame
        self._client.publish(
            f"device/{self.serial_number}/request",
            '{"pushing": {"sequence_id": "0", "command": "pushall"}}', qos=0,
        )
        log.info(
            "BambuCloudAdapter[%s] connected to %s (cloud), subscribed to %s",
            self.printer_id, self.host, topic,
        )

    # -- control (privileged cloud channel; gcode_line works here) --

    async def home(self) -> ControlResult:
        """Home all axes via G28 over the cloud channel."""
        return await self._publish_print_command(
            {"sequence_id": "0", "command": "gcode_line", "param": "G28\n"}, "homed")

    async def send_gcode(self, gcode: str) -> ControlResult:
        """Send an arbitrary G-code line over the cloud channel."""
        line = gcode if gcode.endswith("\n") else gcode + "\n"
        return await self._publish_print_command(
            {"sequence_id": "0", "command": "gcode_line", "param": line}, f"gcode:{gcode.strip()}")
