"""Exchange-rate providers (FX-7). Each returns {currency: units per 1 USD}. Swap/add providers in settings."""

import datetime
from decimal import Decimal
from xml.etree import ElementTree

import requests

TIMEOUT = 6


class ProviderError(Exception):
    pass


class BaseProvider:
    name = "base"

    def fetch(self) -> dict:
        raise NotImplementedError


class ErApiProvider(BaseProvider):
    """open.er-api.com (free, no key; updates ~daily). Attribution: Rates by Exchange Rate API."""

    name = "er-api"
    url = "https://open.er-api.com/v6/latest/USD"

    def fetch(self):
        try:
            resp = requests.get(self.url, timeout=TIMEOUT)
            resp.raise_for_status()
            data = resp.json()
            if data.get("result") != "success":
                raise ProviderError("er-api returned an error")
            return {code: Decimal(str(rate)) for code, rate in data["rates"].items()}
        except (requests.RequestException, ValueError, KeyError) as exc:
            raise ProviderError(str(exc)) from exc


class CbarProvider(BaseProvider):
    """Central Bank of Azerbaijan official daily rates (AZN per currency)."""

    name = "cbar"
    url = "https://www.cbar.az/currencies/{date}.xml"

    def fetch(self):
        today = datetime.date.today()
        for back in range(0, 4):  # weekends/holidays: fall back to the latest published day
            day = today - datetime.timedelta(days=back)
            try:
                resp = requests.get(self.url.format(date=day.strftime("%d.%m.%Y")), timeout=TIMEOUT)
            except requests.RequestException as exc:
                raise ProviderError(str(exc)) from exc
            if resp.status_code == 200 and b"<Valute" in resp.content:
                return self.parse(resp.content)
        raise ProviderError("cbar: no rates published")

    @staticmethod
    def parse(content: bytes) -> dict:
        if b"<!DOCTYPE" in content or b"<!ENTITY" in content:
            raise ProviderError("cbar: unexpected XML declaration")
        try:
            root = ElementTree.fromstring(content)
        except ElementTree.ParseError as exc:
            raise ProviderError(str(exc)) from exc
        azn_per = {"AZN": Decimal(1)}
        for node in root.iter("Valute"):
            code = node.get("Code")
            try:
                nominal = Decimal(node.findtext("Nominal", "1").replace(",", ".").split()[0])
                value = Decimal(node.findtext("Value").replace(",", "."))
                azn_per[code] = value / nominal
            except (AttributeError, ArithmeticError, IndexError):
                continue
        if "USD" not in azn_per:
            raise ProviderError("cbar: USD missing")
        azn_per_usd = azn_per["USD"]
        return {code: azn_per_usd / azn for code, azn in azn_per.items() if azn}
