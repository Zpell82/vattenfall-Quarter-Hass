"""API client for Vattenfall quarter-hour electricity prices."""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime
import html
import logging
import re
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .const import (
    DEFAULT_AUTH_START_URL,
    MEASUREMENT_TYPE_ELECTRICITY_PRICE,
    RESOLUTION_QUARTER_HOUR,
)

LOGGER = logging.getLogger(__name__)

_ACCOUNTS_ORIGIN = "https://accounts.vattenfall.se"
_COMMONAUTH_URL = f"{_ACCOUNTS_ORIGIN}/iamng/seb2c/sales/commonauth"
_SESSION_NONCE_PREFIX = "sessionNonceCookie-"
_WEB_ORIGIN = "https://www.vattenfall.se"
_AUTH_COOKIE_VARIANTS = (
    (".VFIdToken", ".VFState"),
    ("VFIdToken", "VFState"),
)
_REDIRECT_STATUSES = (301, 302, 303, 307, 308)
_MAX_REDIRECTS = 15
_MAX_CLIENT_REDIRECTS = 3

_PREMISES_PARAMS = {
    "includeFutureContracts": "true",
    "contractTypeFilter": "Heat,Battery",
    "excludeContractTypes": "true",
    "combineMicroProductionPremises": "true",
    "combineBatteryPremises": "false",
}

_CLIENT_REDIRECT_PATTERNS = (
    r"<meta[^>]+http-equiv=[\"']?refresh[\"']?[^>]+url=([^\"'>]+)",
    r"location(?:\.href)?\s*=\s*[\"']([^\"']+)[\"']",
    r"location\.(?:replace|assign)\(\s*[\"']([^\"']+)[\"']",
)

_AUTHORIZE_URL_PATTERN = r"[\"'](https?://[^\"']*/oauth2/authorize[^\"']*)[\"']"
_AUTH_FORM_ACTION = re.compile(r"/(?:oauth2|authorize|commonauth|authcallback|signin)", re.I)
_RETRYABLE_HTTP_STATUSES = {429, 500, 502, 503, 504}
_REQUEST_RETRY_DELAYS = (1.0, 2.0)


class VattenfallPriceApiError(Exception):
    """Base exception for Vattenfall API errors."""


class VattenfallPriceInvalidAuthError(VattenfallPriceApiError):
    """Raised when authentication fails."""


class VattenfallPriceCannotConnectError(VattenfallPriceApiError):
    """Raised when API cannot be reached."""


class VattenfallPriceTemporaryError(VattenfallPriceApiError):
    """Raised for temporary upstream/network errors that are safe to retry."""


class VattenfallPriceApiClient:
    """Client for Vattenfall selfservice API using customer ID and password."""

    def __init__(
        self,
        hass: HomeAssistant,
        base_url: str,
        customer_id: str,
        password: str,
        premise_id: str,
    ) -> None:
        self._hass = hass
        self._base_url = base_url.rstrip("/")
        self._customer_id = customer_id
        self._password = password
        self._premise_id = premise_id
        self._time_zone = dt_util.get_time_zone(hass.config.time_zone)
        self._client: httpx.AsyncClient | None = None

    @property
    def premise_id(self) -> str:
        """Return configured premise id."""
        return self._premise_id

    @property
    def time_zone(self):
        """Return Home Assistant configured timezone."""
        return self._time_zone

    async def async_close(self) -> None:
        """Close underlying HTTP client."""
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def _async_get_client(self) -> httpx.AsyncClient:
        """Get or create async HTTP client."""
        if self._client is None:
            self._client = httpx.AsyncClient(http2=True, timeout=30.0)
        return self._client

    @property
    def _api_base_url(self) -> str:
        return f"{self._base_url}/elements"

    @property
    def _has_auth_cookies(self) -> bool:
        """Check if selfservice auth cookies are available for the API domain."""
        cookies = self._cookies_for_url(self._api_base_url)
        return any(all(cookies.get(name) for name in group) for group in _AUTH_COOKIE_VARIANTS)

    async def _async_validate_auth_session(self) -> bool:
        """Probe a lightweight authenticated endpoint to validate login state."""
        try:
            payload = await self._async_api_get("my-premises-select", _PREMISES_PARAMS, "auth probe")
        except VattenfallPriceApiError:
            return False
        return isinstance(payload, list)

    async def async_authenticate(self, force: bool = False) -> None:
        """Authenticate against Vattenfall and ensure API cookies are present."""
        if not force and self._has_auth_cookies:
            return

        try:
            await self._async_login_flow()
        except VattenfallPriceInvalidAuthError:
            raise
        except VattenfallPriceApiError:
            raise
        except httpx.HTTPError as err:
            raise VattenfallPriceCannotConnectError(f"Network error during authentication: {err}") from err

    async def async_get_premises(self) -> list[dict[str, Any]]:
        """Return the premises available on the account."""
        payload = await self._async_fetch_with_auth(
            "premises",
            lambda: self._async_api_get("my-premises-select", _PREMISES_PARAMS, "premises"),
        )
        if not isinstance(payload, list):
            raise VattenfallPriceApiError("Unexpected premises payload shape")
        return [item for item in payload if isinstance(item, dict) and item.get("id")]

    async def _async_fetch_with_auth(self, label: str, fetch_coro) -> Any:
        """Run API fetch with auth refresh and transient retry/backoff."""
        await self.async_authenticate()

        forced_reauth_done = False
        max_attempts = len(_REQUEST_RETRY_DELAYS) + 1

        for attempt in range(max_attempts):
            try:
                return await fetch_coro()
            except VattenfallPriceInvalidAuthError:
                if forced_reauth_done:
                    raise
                forced_reauth_done = True
                await self.async_authenticate(force=True)
            except VattenfallPriceTemporaryError as err:
                if attempt >= max_attempts - 1:
                    raise VattenfallPriceCannotConnectError(
                        f"Temporary upstream error while fetching {label}: {err}"
                    ) from err
                await asyncio.sleep(_REQUEST_RETRY_DELAYS[attempt])
            except httpx.HTTPError as err:
                if attempt >= max_attempts - 1:
                    raise VattenfallPriceCannotConnectError(
                        f"Network error while fetching {label}: {err}"
                    ) from err
                await asyncio.sleep(_REQUEST_RETRY_DELAYS[attempt])

        raise VattenfallPriceCannotConnectError(f"Failed to fetch {label}")

    async def _async_login_flow(self) -> None:
        """Run the vattenfall.se login flow and populate auth cookies."""
        client = await self._async_get_client()
        client.cookies.clear()

        login_page_url, response = await self._async_follow_redirects(
            "GET",
            DEFAULT_AUTH_START_URL,
            "auth init",
            headers=self._request_headers(origin=_WEB_ORIGIN),
        )

        for _hop in range(1, _MAX_CLIENT_REDIRECTS + 1):
            if self._has_session_data_key(login_page_url):
                break

            if "text/html" not in response.headers.get("content-type", ""):
                break

            redirect = self._client_side_redirect(response.text, login_page_url)
            if redirect is None:
                break

            method, url, fields = redirect
            login_page_url, response = await self._async_follow_redirects(
                method,
                url,
                "auth init page redirect",
                headers=self._request_headers(
                    content_type_form=method == "POST",
                    origin=_WEB_ORIGIN,
                    referer=login_page_url,
                ),
                data=fields,
            )

        session_data_key = self._find_session_data_key(login_page_url)
        form_data = {
            "customerId": self._customer_id,
            "password": self._password,
            "auth_method": "customerid_password",
            "tenantDomain": "se.b2c",
            "sessionDataKey": session_data_key,
        }

        headers = self._request_headers(
            content_type_form=True,
            origin=_ACCOUNTS_ORIGIN,
            referer=f"{_ACCOUNTS_ORIGIN}/iamng/seb2c/sales/web/",
        )
        final_url, _ = await self._async_follow_redirects(
            "POST",
            _COMMONAUTH_URL,
            "commonauth",
            headers=headers,
            data=form_data,
        )

        if "authFailure" in final_url:
            raise VattenfallPriceInvalidAuthError("Invalid Vattenfall credentials")

        if not self._has_auth_cookies and not await self._async_validate_auth_session():
            raise VattenfallPriceInvalidAuthError(
                "Authentication completed without recognized API session cookies"
            )

    async def _async_follow_redirects(
        self,
        method: str,
        url: str,
        label: str,
        *,
        headers: dict[str, str],
        data: dict[str, str] | None = None,
    ) -> tuple[str, httpx.Response]:
        """Send one request and follow redirect chain manually."""
        client = await self._async_get_client()

        for _hop in range(_MAX_REDIRECTS):
            request_headers = self._with_cookie_header(url, headers)
            if method == "POST":
                response = await client.post(
                    url,
                    data=data,
                    headers=request_headers,
                    follow_redirects=False,
                )
            else:
                response = await client.get(
                    url,
                    params=data or None,
                    headers=request_headers,
                    follow_redirects=False,
                )

            if response.status_code in (401, 403):
                raise VattenfallPriceInvalidAuthError(
                    f"{label} rejected with HTTP {response.status_code}"
                )

            if response.status_code not in _REDIRECT_STATUSES:
                if response.status_code >= 400:
                    raise VattenfallPriceCannotConnectError(
                        f"{label} failed with HTTP {response.status_code}: {response.text[:200]}"
                    )
                return url, response

            location = response.headers.get("location")
            if not location:
                raise VattenfallPriceCannotConnectError(
                    f"Missing redirect location during {label}"
                )

            url = self._resolve_url(url, location)
            method = "GET"
            data = None
            headers = self._request_headers(origin=_WEB_ORIGIN)

        raise VattenfallPriceCannotConnectError(f"Too many redirects during {label}")

    def _has_session_data_key(self, login_page_url: str) -> bool:
        """Check if sessionDataKey can be read from cookies or URL."""
        try:
            self._find_session_data_key(login_page_url)
        except VattenfallPriceApiError:
            return False
        return True

    def _find_session_data_key(self, login_page_url: str) -> str:
        """Read sessionDataKey from nonce cookie, falling back to URL."""
        try:
            return self._extract_session_data_key()
        except VattenfallPriceApiError:
            match = re.search(r"sessionDataKey=([^&#]+)", login_page_url)
            if match:
                return match.group(1)
            raise VattenfallPriceApiError("Could not find sessionDataKey")

    def _extract_session_data_key(self) -> str:
        """Extract sessionDataKey from sessionNonceCookie-* cookie name."""
        if self._client is None:
            raise VattenfallPriceApiError("Could not find session nonce cookie")

        for cookie in self._client.cookies.jar:
            if cookie.name.startswith(_SESSION_NONCE_PREFIX):
                return cookie.name.removeprefix(_SESSION_NONCE_PREFIX)

        raise VattenfallPriceApiError("Could not find session nonce cookie")

    @staticmethod
    def _resolve_url(base: str, location: str) -> str:
        """Resolve absolute URL from location header."""
        return urljoin(base, location)

    def _cookies_for_url(self, url: str) -> dict[str, str]:
        """Return cookies applicable to URL with host-only cookie handling."""
        if self._client is None:
            return {}

        parsed = urlparse(url)
        host = parsed.hostname or ""
        path = parsed.path or "/"

        cookies: dict[str, str] = {}
        by_specificity = sorted(
            self._client.cookies.jar,
            key=lambda c: (len((c.domain or "").lstrip(".")), len(c.path or "/")),
        )

        for cookie in by_specificity:
            if cookie.is_expired():
                continue

            domain = cookie.domain or ""
            if domain.startswith("."):
                if not (host == domain[1:] or host.endswith(domain)):
                    continue
            elif domain and host != domain:
                continue

            if not path.startswith(cookie.path or "/"):
                continue

            if cookie.secure and parsed.scheme != "https":
                continue

            cookies[cookie.name] = cookie.value

        return cookies

    def _with_cookie_header(self, url: str, headers: dict[str, str]) -> dict[str, str]:
        """Return headers carrying exactly cookies that apply to URL."""
        cookies = self._cookies_for_url(url)
        if not cookies:
            return dict(headers)
        cookie_header = "; ".join(f"{name}={value}" for name, value in cookies.items())
        return {**headers, "cookie": cookie_header}

    async def _async_api_get(self, path: str, params: dict[str, Any], label: str) -> Any:
        """GET a selfservice API endpoint and return JSON payload."""
        endpoint = f"{self._api_base_url}/{path}"
        headers = self._request_headers(
            origin=_WEB_ORIGIN,
            sec_fetch_dest="empty",
            sec_fetch_mode="cors",
            sec_fetch_site="same-site",
        )
        headers["accept"] = "application/json"

        client = await self._async_get_client()
        response = await client.get(
            endpoint,
            params=params,
            headers=self._with_cookie_header(endpoint, headers),
            follow_redirects=False,
        )

        if response.status_code in (401, 403) or response.status_code in _REDIRECT_STATUSES:
            raise VattenfallPriceInvalidAuthError(
                f"Unauthorized response from Vattenfall API for {label}"
            )
        if response.status_code in _RETRYABLE_HTTP_STATUSES:
            raise VattenfallPriceTemporaryError(
                f"HTTP {response.status_code} from Vattenfall API for {label}"
            )
        if response.status_code >= 400:
            raise VattenfallPriceCannotConnectError(
                f"Vattenfall API returned HTTP {response.status_code} for {label}: "
                f"{response.text[:200] or '<empty response body>'}"
            )

        try:
            return response.json()
        except ValueError as err:
            raise VattenfallPriceApiError(
                f"Vattenfall API returned non-JSON body for {label}"
            ) from err

    @staticmethod
    def _client_side_redirect(
        body: str,
        base_url: str,
    ) -> tuple[str, str, dict[str, str] | None] | None:
        """Find client-side redirects (meta/js/form hand-over) from HTML."""
        for pattern in _CLIENT_REDIRECT_PATTERNS:
            match = re.search(pattern, body, re.I)
            if match:
                return "GET", VattenfallPriceApiClient._page_url(match.group(1), base_url), None

        form = VattenfallPriceApiClient._auth_form(body, base_url)
        if form is not None:
            return form

        match = re.search(_AUTHORIZE_URL_PATTERN, body, re.I)
        if match:
            return "GET", VattenfallPriceApiClient._page_url(match.group(1), base_url), None

        return None

    @staticmethod
    def _page_url(raw: str, base_url: str) -> str:
        """Resolve URL found in HTML/JS."""
        return urljoin(base_url, html.unescape(raw).replace("\\/", "/"))

    @staticmethod
    def _auth_form(
        body: str,
        base_url: str,
    ) -> tuple[str, str, dict[str, str]] | None:
        """Return login hand-over form when one is present."""
        forms = re.findall(r"<form\\b([^>]*)>(.*?)</form>", body, re.S | re.I)
        auto_submit = re.search(r"\.submit\s*\(", body) is not None

        for form_attrs, form_body in forms:
            attrs = dict(re.findall(r'(\w+)\s*=\s*["\']([^"\']*)["\']', form_attrs))
            action = html.unescape(attrs.get("action", ""))
            if not (_AUTH_FORM_ACTION.search(action) or (auto_submit and len(forms) == 1)):
                continue

            fields: dict[str, str] = {}
            for tag in re.findall(r"<input\\b[^>]*>", form_body, re.I):
                name = re.search(r'\bname\s*=\s*["\']([^"\']*)["\']', tag)
                value = re.search(r'\bvalue\s*=\s*["\']([^"\']*)["\']', tag)
                if name:
                    fields[name.group(1)] = html.unescape(value.group(1)) if value else ""

            return attrs.get("method", "get").upper(), urljoin(base_url, action or base_url), fields

        return None

    @staticmethod
    def _request_headers(
        *,
        content_type_form: bool = False,
        origin: str = _WEB_ORIGIN,
        referer: str | None = None,
        sec_fetch_dest: str | None = None,
        sec_fetch_mode: str | None = None,
        sec_fetch_site: str | None = None,
    ) -> dict[str, str]:
        """Build a browser-like header set."""
        headers = {
            "accept-language": "sv-SE,sv;q=0.9,en;q=0.8",
            "origin": origin,
            "referer": referer or f"{origin}/",
            "sec-ch-ua": '"Not:A-Brand";v="99", "Google Chrome";v="145", "Chromium";v="145"',
            "sec-ch-ua-mobile": "?0",
            "sec-ch-ua-platform": '"macOS"',
            "user-agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/145.0.0.0 Safari/537.36"
            ),
        }
        if sec_fetch_dest:
            headers["sec-fetch-dest"] = sec_fetch_dest
        if sec_fetch_mode:
            headers["sec-fetch-mode"] = sec_fetch_mode
        if sec_fetch_site:
            headers["sec-fetch-site"] = sec_fetch_site
        if content_type_form:
            headers["content-type"] = "application/x-www-form-urlencoded"
        return headers

    @staticmethod
    def _item_timestamp(item: dict[str, Any], tzinfo) -> datetime | None:
        """Build timezone-aware datetime from API item."""
        try:
            return datetime(
                int(item["year"]),
                int(item["month"]),
                int(item["day"]),
                int(item.get("hour") or 0),
                int(item.get("minute") or 0),
                tzinfo=tzinfo,
            )
        except (KeyError, TypeError, ValueError):
            return None

    @staticmethod
    def _epoch_utc_midnight(day: date) -> int:
        """Encode date as epoch at UTC midnight."""
        return int(datetime(day.year, day.month, day.day, tzinfo=UTC).timestamp())

    async def async_get_quarter_hour_prices_for_day(self, day_local: date) -> dict[str, Any]:
        """Fetch quarter-hour electricity prices for a specific local day."""
        day_epoch = self._epoch_utc_midnight(day_local)

        payload = await self._async_fetch_with_auth(
            "quarter-hour electricity price",
            lambda: self._async_api_get(
                f"my-energy/premises/{self._premise_id}/measurement",
                {
                    "resolution": RESOLUTION_QUARTER_HOUR,
                    "measurementType": MEASUREMENT_TYPE_ELECTRICITY_PRICE,
                    "startDate": day_epoch,
                    "endDate": day_epoch,
                },
                "quarter-hour electricity price",
            ),
        )

        if not isinstance(payload, dict):
            raise VattenfallPriceApiError("Unexpected response format")
        return payload

    async def async_get_quarter_hour_prices(self) -> dict[str, Any]:
        """Fetch quarter-hour electricity prices for current day."""
        today_local = dt_util.now().astimezone(self._time_zone).date()
        return await self.async_get_quarter_hour_prices_for_day(today_local)

    async def async_get_hourly_day_forecast_snapshot(self, day_local: date) -> dict[str, Any]:
        """Return day forecast with quarter-hour prices and hourly rollups."""
        payload = await self.async_get_quarter_hour_prices_for_day(day_local)
        items = payload.get("items")
        if not isinstance(items, list):
            raise VattenfallPriceApiError("Missing price items in response")

        quarter_hour_prices: list[dict[str, Any]] = []
        hourly_buckets: dict[int, list[float]] = {}
        for item in items:
            if not isinstance(item, dict):
                continue
            hour = item.get("hour")
            minute = item.get("minute")
            measurement = item.get("measurement")
            value = measurement.get("value") if isinstance(measurement, dict) else None
            if not isinstance(hour, int) or not isinstance(minute, int) or value is None:
                continue

            item_time = self._item_timestamp(item, self._time_zone)
            if item_time is None:
                continue

            try:
                value_float = float(value)
            except (TypeError, ValueError):
                continue

            quarter_hour_prices.append(
                {
                    "hour": hour,
                    "minute": minute,
                    "interval_start": item_time.isoformat(),
                    "price": round(value_float, 6),
                }
            )
            hourly_buckets.setdefault(hour, []).append(value_float)

        quarter_hour_prices.sort(key=lambda item: item["interval_start"])

        hourly_prices: list[dict[str, Any]] = []
        for hour in sorted(hourly_buckets):
            values = hourly_buckets[hour]
            if not values:
                continue
            hourly_prices.append(
                {
                    "hour": hour,
                    "price": round(sum(values) / len(values), 6),
                    "interval_count": len(values),
                }
            )

        if not quarter_hour_prices:
            raise VattenfallPriceApiError("No valid quarter-hour prices to build forecast")

        return {
            "forecast_date": day_local.isoformat(),
            "forecast_quarter_hour_prices": quarter_hour_prices,
            "forecast_interval_count": len(quarter_hour_prices),
            "forecast_hourly_prices": hourly_prices,
            "forecast_hour_count": len(hourly_prices),
            "forecast_resolution": RESOLUTION_QUARTER_HOUR,
            "unit": payload.get("unit", "SWEDISH_KRONA"),
        }

    async def async_get_latest_price_snapshot(self) -> dict[str, Any]:
        """Return latest and next quarter-hour prices."""
        payload = await self.async_get_quarter_hour_prices()
        items = payload.get("items")
        if not isinstance(items, list):
            raise VattenfallPriceApiError("Missing price items in response")

        now_local = dt_util.now().astimezone(self._time_zone)
        latest_item: dict[str, Any] | None = None
        latest_time: datetime | None = None
        latest_any_item: dict[str, Any] | None = None
        latest_any_time: datetime | None = None
        next_item: dict[str, Any] | None = None
        next_time: datetime | None = None

        for item in items:
            if not isinstance(item, dict):
                continue
            item_time = self._item_timestamp(item, self._time_zone)
            if item_time is None:
                continue

            if latest_any_time is None or item_time > latest_any_time:
                latest_any_time = item_time
                latest_any_item = item

            if item_time <= now_local and (latest_time is None or item_time > latest_time):
                latest_time = item_time
                latest_item = item

            if item_time > now_local and (next_time is None or item_time < next_time):
                next_time = item_time
                next_item = item

        if latest_item is None:
            latest_item = latest_any_item
            latest_time = latest_any_time

        if latest_item is None or latest_time is None:
            raise VattenfallPriceApiError("No valid quarter-hour prices in response")

        latest_measurement = latest_item.get("measurement")
        latest_price = latest_measurement.get("value") if isinstance(latest_measurement, dict) else None

        next_price: float | None = None
        if isinstance(next_item, dict) and isinstance(next_item.get("measurement"), dict):
            next_value = next_item["measurement"].get("value")
            if next_value is not None:
                next_price = float(next_value)

        if latest_price is None:
            raise VattenfallPriceApiError("Latest item is missing price value")

        return {
            "latest_price": float(latest_price),
            "latest_interval_start": latest_time.isoformat(),
            "next_price": next_price,
            "next_interval_start": next_time.isoformat() if next_time else None,
            "price_count": len(items),
            "unit": payload.get("unit", "SWEDISH_KRONA"),
        }
