"""Constants for the Vattenfall Price integration."""

DOMAIN = "vattenfall_price"

CONF_BASE_URL = "base_url"
CONF_CUSTOMER_ID = "customer_id"
CONF_NAME = "name"
CONF_PASSWORD = "password"
CONF_PREMISE_ID = "premise_id"
CONF_SCAN_INTERVAL = "scan_interval"

DEFAULT_BASE_URL = "https://selfserviceapi.www.vattenfall.se"
DEFAULT_AUTH_START_URL = "https://www.vattenfall.se/iam/se/login?ReturnUrl=%2Fmina-sidor"
DEFAULT_NAME = "Vattenfall Price"
DEFAULT_SCAN_INTERVAL = 300

MEASUREMENT_TYPE_ELECTRICITY_PRICE = "ElectricityPrice"
RESOLUTION_QUARTER_HOUR = "QuarterHour"

ATTR_CURRENT_INTERVAL_START = "current_interval_start"
ATTR_NEXT_INTERVAL_START = "next_interval_start"
ATTR_NEXT_PRICE = "next_price"
ATTR_PRICE_COUNT = "price_count"
ATTR_PREMISE_ID = "premise_id"
ATTR_UNIT = "price_unit"
ATTR_FORECAST_DATE = "forecast_date"
ATTR_FORECAST_NEXT_DATE = "forecast_next_date"
ATTR_FORECAST_INTERVAL_COUNT = "forecast_interval_count"
ATTR_FORECAST_TODAY_QUARTER_HOUR_PRICES = "forecast_today_quarter_hour_prices"
ATTR_FORECAST_TOMORROW_QUARTER_HOUR_PRICES = "forecast_tomorrow_quarter_hour_prices"
ATTR_FORECAST_QUARTER_HOUR_PRICES = "forecast_quarter_hour_prices"
ATTR_FORECAST_HOURLY_PRICES = "forecast_hourly_prices"
ATTR_FORECAST_LAST_UPDATED = "forecast_last_updated"
ATTR_FORECAST_RESOLUTION = "forecast_resolution"
