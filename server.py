"""Serveur local du suiveur eToro : interface web + relais vers l'API eToro.

Les clés API arrivent à chaque requête dans les en-têtes (X-Etoro-Api-Key, X-Etoro-User-Key).
Elles ne sont jamais écrites sur le disque ni journalisées.
"""

from __future__ import annotations

import json
import os
import sys
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib import parse

from copytrader import selection
from copytrader.client import EtoroClient, EtoroError, new_reference_id

STATIC_DIR = Path(__file__).resolve().parent / "static"

SORT_LABELS = {
    "-gain": "Gain sur la période",
    "-annualizedReturn": "Rendement annualisé",
    "-copiers": "Nombre de copieurs",
    "-riskScore": "Score de risque",
    "-profitableMonthsPct": "Mois positifs",
    "-aumValue": "Actifs gérés",
}

CONFIG = {
    "periods": selection.PERIODS,
    "sorts": selection.SORTS,
    "sortLabels": SORT_LABELS,
    "presets": selection.PRESETS,
    "limits": {
        "budgetDefault": selection.DEFAULT_BUDGET,
        "maxPerTrader": selection.MAX_PER_TRADER,
        "minPerTrader": selection.MIN_COPY,
    },
}


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def _rows(data: dict) -> list:
    return data.get("results") or data.get("items") or []


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(STATIC_DIR), **kwargs)

    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    # --- outils -----------------------------------------------------------
    def _json(self, status: int, payload: dict):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0 or length > 1_000_000:
            raise ApiError(400, "Requête invalide.")
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise ApiError(400, "JSON invalide.")
        if not isinstance(data, dict):
            raise ApiError(400, "JSON invalide.")
        return data

    def _client(self) -> EtoroClient:
        api_key = (self.headers.get("X-Etoro-Api-Key") or "").strip()
        user_key = (self.headers.get("X-Etoro-User-Key") or "").strip()
        env = (self.headers.get("X-Etoro-Env") or "demo").strip().lower()
        if not api_key or not user_key:
            raise ApiError(401, "Clés API eToro manquantes.")
        if env not in ("demo", "real"):
            raise ApiError(400, "Environnement invalide.")
        if env == "real" and (self.headers.get("X-Etoro-Confirm-Real") or "").strip().upper() != "REEL":
            raise ApiError(400, "Mode réel : confirmation 'REEL' manquante.")
        return EtoroClient(api_key, user_key, env=env)

    def _handle(self, func):
        try:
            func()
        except ApiError as exc:
            self._json(exc.status, {"error": exc.message})
        except EtoroError as exc:
            self._json(exc.status or 502, {"error": str(exc), "upstream": exc.status})
        except Exception:
            self._json(500, {"error": "Erreur interne du serveur."})

    # --- GET --------------------------------------------------------------
    def do_GET(self):
        parsed = parse.urlparse(self.path)
        route = parsed.path
        qs = parse.parse_qs(parsed.query)
        if route == "/api/health":
            return self._json(200, {"ok": True})
        if route == "/api/config":
            return self._json(200, CONFIG)
        routes = {
            "/api/rankings": lambda: self._rankings(qs),
            "/api/account": self._account,
            "/api/copies/status": lambda: self._copy_status(qs),
        }
        if route in routes:
            return self._handle(routes[route])
        return super().do_GET()

    # --- POST -------------------------------------------------------------
    def do_POST(self):
        route = parse.urlparse(self.path).path
        routes = {
            "/api/copies": self._start_copy,
            "/api/copies/close": self._close_copy,
        }
        if route in routes:
            return self._handle(routes[route])
        return self._json(404, {"error": "Route inconnue."})

    # --- handlers ---------------------------------------------------------
    def _rankings(self, qs):
        client = self._client()
        period = (qs.get("period") or ["CurrYear"])[0]
        sort = (qs.get("sort") or ["-gain"])[0]
        preset_name = (qs.get("preset") or [""])[0] or None
        popular = (qs.get("popularOnly") or [""])[0] in ("1", "true")
        if period not in selection.PERIODS:
            raise ApiError(400, "Période inconnue.")
        if sort not in selection.SORTS:
            raise ApiError(400, "Tri inconnu.")
        if preset_name and preset_name not in selection.PRESETS:
            raise ApiError(400, "Profil inconnu.")
        config = selection.preset(preset_name) if preset_name else None
        # Un profil ne considère que des investisseurs populaires : sinon le tri par gain
        # remonte des comptes sans aucun copieur.
        if config:
            popular = True
        data = client.rankings(
            period=period,
            sort=sort,
            page_size=100 if config else 50,
            popularInvestor=True if popular else None,
            riskScoreMax=config["risk_score_max"] if config else None,
        )
        rows = _rows(data)
        if config:
            def _years(username):
                try:
                    return client.yearly_gains(username)
                except EtoroError:
                    return None

            picked, _rejected = selection.select_with_history(
                rows,
                preset_name=preset_name,
                max_traders=config["max_traders"],
                get_years=_years,
                sort=sort,
                max_checks=30,
            )
            rows = []
            for row, stats in picked:
                item = dict(row)
                item["history"] = {
                    "years": stats["years"],
                    "positive_years": stats["positive_years"],
                    "worst_year_pct": round(stats["worst_year"] * 100, 1),
                }
                rows.append(item)
        else:
            rows = selection.filter_traders(rows, popular_only=popular)
        self._json(
            200,
            {
                "traders": rows,
                "count": len(rows),
                "filters": {"period": period, "sort": sort, "preset": preset_name},
            },
        )

    def _account(self):
        client = self._client()
        data = client.portfolio()
        portfolio = data.get("clientPortfolio") if isinstance(data, dict) else None
        self._json(200, {"env": client.env, "clientPortfolio": portfolio or {}})

    def _copy_status(self, qs):
        reference = (qs.get("referenceId") or [""])[0].strip()
        if not reference:
            raise ApiError(400, "referenceId manquant.")
        client = self._client()
        self._json(200, client.copy_status(reference))

    def _start_copy(self):
        body = self._read_json()
        client = self._client()
        username = str(body.get("username") or "").strip() or None
        cid = body.get("cid")
        if username is None and cid in (None, ""):
            raise ApiError(400, "Indique un trader (username ou cid).")
        ok, message = selection.validate_amount(body.get("amount"))
        if not ok:
            raise ApiError(400, message)
        amount = round(float(body.get("amount")), 2)
        stop_loss = body.get("mirrorSLPercentage")
        if stop_loss not in (None, ""):
            try:
                stop_loss = float(stop_loss)
            except (TypeError, ValueError):
                raise ApiError(400, "Stop-loss invalide.")
            if not (0 < stop_loss < 100):
                raise ApiError(400, "Le stop-loss doit être entre 0 et 100 (exclu).")
        else:
            stop_loss = None
        # L'API de copie attend le realCID de l'investisseur (fiche user-info),
        # pas le cid du classement ni le pseudo (ces deux donnent le code 972).
        if username:
            try:
                cids = client.resolve_parent_cids([username])
            except EtoroError as exc:
                raise ApiError(502, f"Fiche du trader indisponible : {exc}")
            resolved = cids.get(username.lower())
            if resolved is None:
                raise ApiError(404, "Trader introuvable dans les fiches eToro.")
            identity = {"parent_cid": int(resolved)}
        else:
            identity = {"parent_cid": int(cid)}
        eligibility = client.eligibility(amount, **identity)
        if not eligibility.get("isSuccess"):
            code = eligibility.get("errorCode")
            detail = eligibility.get("errorMessage") or ""
            message = "Copie non autorisée par eToro"
            if code is not None:
                message += f" (code {code})"
            if detail:
                message += f" : {detail}"
            else:
                message += ". Vérifie l'éligibilité de ton compte et du trader."
            raise ApiError(400, message)
        reference = new_reference_id()
        result = client.start_copy(amount, reference, mirror_sl_pct=stop_loss, **identity)
        self._json(200, {"ok": True, "referenceID": reference, "eligibility": eligibility, "result": result})

    def _close_copy(self):
        body = self._read_json()
        client = self._client()
        mirror_id = body.get("mirrorID")
        username = str(body.get("username") or "").strip() or None
        cid = body.get("cid")
        provided = sum(1 for value in (mirror_id, username, cid) if value not in (None, ""))
        if provided != 1:
            raise ApiError(400, "Indique soit mirrorID, soit username, soit cid.")
        mode = body.get("unregisterType") or "Close"
        if mode not in ("Close", "Detach"):
            raise ApiError(400, "unregisterType doit valoir Close ou Detach.")
        if mirror_id not in (None, ""):
            try:
                mirror_id = int(mirror_id)
            except (TypeError, ValueError):
                raise ApiError(400, "mirrorID invalide.")
            result = client.close_copy(mirror_id=mirror_id, unregister_type=mode)
        elif username:
            try:
                cids = client.resolve_parent_cids([username])
            except EtoroError as exc:
                raise ApiError(502, f"Fiche du trader indisponible : {exc}")
            resolved = cids.get(username.lower())
            if resolved is None:
                raise ApiError(404, "Trader introuvable dans les fiches eToro.")
            result = client.close_copy(parent_cid=int(resolved), unregister_type=mode)
        else:
            result = client.close_copy(parent_cid=int(cid), unregister_type=mode)
        self._json(200, {"ok": True, "result": result})


def main():
    host = os.environ.get("HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", "3001"))
    server = ThreadingHTTPServer((host, port), Handler)
    print(f"Suiveur eToro : http://localhost:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
