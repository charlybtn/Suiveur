"""Client minimal de l'API publique eToro (copie de traders, portefeuille, classement)."""

from __future__ import annotations

import json
import math
import time
import uuid
from urllib import error, parse, request

DEFAULT_BASE = "https://public-api.etoro.com"
# Cloudflare (devant l'API eToro) bloque le User-Agent par défaut de urllib (erreur 1010).
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

RANKING_FILTER_KEYS = (
    "country",
    "gainMin",
    "gainMax",
    "copiersMin",
    "copiersMax",
    "riskScoreMin",
    "riskScoreMax",
    "popularInvestor",
    "aumTier",
)


class EtoroError(Exception):
    """Erreur renvoyée par l'API eToro ou par le réseau."""

    def __init__(self, message: str, status: int | None = None, payload=None):
        super().__init__(message)
        self.status = status
        self.payload = payload


def new_reference_id(prefix: str = "ct") -> str:
    """Identifiant de référence unique (35 caractères maximum, sans '/')."""
    return f"{prefix}-{uuid.uuid4().hex[:24]}"


def _error_message(raw: bytes) -> str:
    text = raw.decode("utf-8", "replace")
    try:
        data = json.loads(text)
    except ValueError:
        return text[:300] or "Erreur inconnue"
    if isinstance(data, dict):
        for key in ("error", "errorMessage", "message"):
            if data.get(key):
                return str(data[key])
    return json.dumps(data, ensure_ascii=False)[:300]


class EtoroClient:
    """Client eToro.

    env = "demo" utilise le compte virtuel (endpoints /demo).
    env = "real" utilise le compte réel.
    Les clés sont lues depuis les réglages eToro (Settings > Trading > API Key Management).
    """

    def __init__(
        self,
        api_key: str,
        user_key: str,
        env: str = "demo",
        base: str | None = None,
        timeout: int = 30,
        max_retries: int = 3,
        sleeper=time.sleep,
    ):
        api_key = (api_key or "").strip()
        user_key = (user_key or "").strip()
        if not api_key or not user_key:
            raise ValueError("Clés API eToro manquantes (x-api-key et x-user-key).")
        env = (env or "demo").strip().lower()
        if env not in ("demo", "real"):
            raise ValueError("env doit valoir 'demo' ou 'real'.")
        self.api_key = api_key
        self.user_key = user_key
        self.env = env
        self.base = (base or DEFAULT_BASE).rstrip("/")
        self.timeout = timeout
        self.max_retries = max_retries
        self._sleep = sleeper

    # --- routes -----------------------------------------------------------
    @property
    def copy_prefix(self) -> str:
        return "/api/v2/trading/copy" + ("/demo" if self.env == "demo" else "")

    @property
    def portfolio_path(self) -> str:
        if self.env == "demo":
            return "/api/v1/trading/info/demo/portfolio"
        return "/api/v1/trading/info/portfolio"

    # --- transport --------------------------------------------------------
    def _headers(self) -> dict:
        return {
            "x-api-key": self.api_key,
            "x-user-key": self.user_key,
            "x-request-id": str(uuid.uuid4()),
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        }

    def _request(self, method: str, path: str, params: dict | None = None, body: dict | None = None):
        query = {}
        for key, value in (params or {}).items():
            if value is None:
                continue
            if isinstance(value, bool):
                value = "true" if value else "false"
            query[key] = value
        url = self.base + path + (("?" + parse.urlencode(query)) if query else "")
        data = None if body is None else json.dumps(body).encode("utf-8")

        attempt = 0
        while True:
            attempt += 1
            headers = self._headers()
            if data is not None:
                headers["Content-Type"] = "application/json"
            req = request.Request(url, data=data, headers=headers, method=method)
            try:
                with request.urlopen(req, timeout=self.timeout) as response:
                    raw = response.read()
                    return json.loads(raw.decode("utf-8")) if raw else {}
            except error.HTTPError as exc:
                raw = exc.read()
                retry_after = exc.headers.get("Retry-After") if exc.headers else None
                if exc.code == 429 and attempt <= self.max_retries:
                    delay = float(retry_after) if retry_after else min(2 ** attempt, 30)
                    self._sleep(delay)
                    continue
                if 500 <= exc.code < 600 and attempt <= self.max_retries:
                    self._sleep(min(2 ** attempt, 30))
                    continue
                message = _error_message(raw)
                if exc.code == 401:
                    message = (
                        "Clés API refusées par eToro (401). Vérifie la clé API, la clé utilisateur "
                        "et que la clé correspond au mode choisi (Démo ou Réel). Détail : " + message
                    )
                raise EtoroError(message, status=exc.code) from None
            except error.URLError as exc:
                raise EtoroError(f"Réseau indisponible : {exc.reason}") from None

    # --- classement -------------------------------------------------------
    def rankings(
        self,
        period: str = "CurrYear",
        sort: str = "-gain",
        page: int = 1,
        page_size: int = 20,
        **filters,
    ) -> dict:
        params = {"period": period, "sort": sort, "page": page, "pageSize": page_size}
        for key in RANKING_FILTER_KEYS:
            if filters.get(key) is not None:
                params[key] = filters[key]
        return self._request("GET", "/api/v2/portfolios/rankings", params=params)

    def yearly_gains(self, username: str, count: int = 15) -> list:
        """Rendements annuels passés : liste de (année, gain en fraction). Contient l'année en cours."""
        name = parse.quote(str(username).strip(), safe="")
        data = self._request("GET", f"/api/v2/portfolios/{name}/gain/yearly", params={"count": count})
        out = []
        for item in data.get("gains") or []:
            if not isinstance(item, dict):
                continue
            date = str(item.get("date") or "")
            gain = item.get("gain")
            if (
                len(date) >= 4
                and date[:4].isdigit()
                and isinstance(gain, (int, float))
                and not isinstance(gain, bool)
                and math.isfinite(gain)
            ):
                out.append((int(date[:4]), float(gain)))
        return out

    # --- fiches utilisateurs -----------------------------------------------
    def people(self, usernames) -> list:
        """Fiches publiques (gcid, realCID, demoCID, isPi...) pour des pseudos."""
        if isinstance(usernames, str):
            usernames = [usernames]
        users = []
        for name in usernames:
            data = self._request("GET", "/api/v1/user-info/people", params={"usernames": name})
            users.extend(data.get("users") or [])
        return users

    def resolve_parent_cids(self, usernames) -> dict:
        """Pseudo -> realCID. L'API de copie attend le realCID, pas le gcid du classement
        ni le pseudo (qui donne un code 972)."""
        out = {}
        for user in self.people(usernames):
            name = str(user.get("username") or "").strip().lower()
            cid = user.get("realCID") or user.get("gcid")
            if name and cid:
                out[name] = int(cid)
        return out

    # --- copie ------------------------------------------------------------
    @staticmethod
    def _identity(parent_cid=None, parent_username=None) -> dict:
        if (parent_cid is None) == (parent_username is None):
            raise ValueError("Indique soit parent_cid, soit parent_username (pas les deux).")
        if parent_cid is not None:
            return {"parentCID": int(parent_cid)}
        return {"parentUsername": str(parent_username).strip()}

    def eligibility(self, amount: float, parent_cid=None, parent_username=None) -> dict:
        body = {"amount": round(float(amount), 2)}
        body.update(self._identity(parent_cid, parent_username))
        return self._request("POST", self.copy_prefix + "/eligibility", body=body)

    def start_copy(
        self,
        amount: float,
        reference_id: str,
        parent_cid=None,
        parent_username=None,
        mirror_id=None,
        mirror_sl_pct: float | None = None,
    ) -> dict:
        body = {"amount": round(float(amount), 2), "referenceID": str(reference_id)}
        if mirror_id is not None:
            body["mirrorID"] = int(mirror_id)
        else:
            body.update(self._identity(parent_cid, parent_username))
        if mirror_sl_pct is not None:
            body["mirrorSLPercentage"] = float(mirror_sl_pct)
        return self._request("POST", self.copy_prefix, body=body)

    def copy_status(self, reference_id: str) -> dict:
        ref = parse.quote(str(reference_id), safe="")
        return self._request("GET", f"{self.copy_prefix}/{ref}")

    def close_copy(
        self,
        mirror_id=None,
        parent_cid=None,
        parent_username=None,
        unregister_type: str = "Close",
    ) -> dict:
        body = {"unregisterType": unregister_type}
        if mirror_id is not None:
            body["mirrorID"] = int(mirror_id)
        else:
            body.update(self._identity(parent_cid, parent_username))
        return self._request("POST", self.copy_prefix + "/close", body=body)

    # --- compte -----------------------------------------------------------
    def portfolio(self) -> dict:
        return self._request("GET", self.portfolio_path)
