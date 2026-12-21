"""Constants for Vaillant vSMART."""
from importlib.util import find_spec

from vaillant_netatmo_api_ng import MeasurementType

# Base component constants
NAME = "Vaillant vSMART"
# The installed folder selects the build variant; manifest.json must match.
DOMAIN = __package__.rsplit(".", 1)[-1]

# Platforms
BINARY_SENSOR = "binary_sensor"
CLIMATE = "climate"
NUMBER = "number"
SELECT = "select"
SENSOR = "sensor"
SWITCH = "switch"
WATER_HEATER = "water_heater"
BUTTON = "button"
DATETIME = "datetime"
HAS_DATETIME = find_spec("homeassistant.components.datetime") is not None
PLATFORMS = [
    BINARY_SENSOR,
    BUTTON,
    CLIMATE,
    NUMBER,
    SELECT,
    SENSOR,
    SWITCH,
    WATER_HEATER,
]
if HAS_DATETIME:
    PLATFORMS.append(DATETIME)

# Configuration and options
CONF_APP_VERSION = "app_version"
CONF_USER_PREFIX = "user_prefix"

SUPPORTED_ENERGY_MEASUREMENT_TYPES = [MeasurementType.SUM_ENERGY_GAS_HEATING, MeasurementType.SUM_ENERGY_GAS_WATER,
                                      MeasurementType.SUM_ENERGY_ELEC_HEATING, MeasurementType.SUM_ENERGY_ELEC_WATER]

SUPPORTED_DURATION_MEASUREMENT_TYPES = [MeasurementType.SUM_BOILER_ON]
