"""Control Govee H6076 lamps over Bluetooth LE, with no Govee account or cloud."""

from .config import ConfigError, load_roles
from .light import (ConnectionFailed, DiscoveredLight, GoveeError, Light, NoAcknowledgement,
                    discover)
from .scenes import SCENES, lamp_setting, setting_frames

__all__ = [
    "SCENES", "ConfigError", "ConnectionFailed", "DiscoveredLight", "GoveeError", "Light",
    "NoAcknowledgement", "discover", "lamp_setting", "load_roles", "setting_frames",
]
__version__ = "0.1.1"
