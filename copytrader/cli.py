"""Ligne de commande du suiveur eToro (classement, copie, fermeture, suivi automatique)."""

from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from . import selection
from .client import EtoroClient, EtoroError, new_reference_id

DEFAULT_STATE = "state.json"


def _fail(message: str, code: int = 2):
    print(json.dumps({"ok": False, "error": message}, ensure_ascii=False))
    raise SystemExit(code)


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _client(env_override: str | None = None) -> EtoroClient:
    api_key = os.environ.get("ETORO_API_KEY", "").strip()
    user_key = os.environ.get("ETORO_USER_KEY", "").strip()
    if not api_key or not user_key:
        _fail("Variables ETORO_API_KEY et ETORO_USER_KEY manquantes.")
    env = (env_override or os.environ.get("ETORO_ENV") or "demo").strip().lower()
    if env not in ("demo", "real"):
        _fail("ETORO_ENV doit valoir 'demo' ou 'real'.")
    if env == "real" and os.environ.get("ETORO_ALLOW_REAL") != "1":
        _fail("Mode réel bloqué : ajoute ETORO_ALLOW_REAL=1 pour l'autoriser.")
    return EtoroClient(api_key, user_key, env=env, base=os.environ.get("ETORO_BASE") or None)


def _rows(data: dict) -> list:
    return data.get("results") or data.get("items") or []


def _mirrors(client: EtoroClient) -> list:
    portfolio = client.portfolio()
    return (portfolio.get("clientPortfolio") or {}).get("mirrors") or []


def _mirror_amount(mirror: dict) -> float:
    """Montant réellement placé sur une copie (copies manuelles comprises)."""
    for key in ("initialInvestment", "availableAmount"):
        try:
            value = float(mirror.get(key) or 0)
        except (TypeError, ValueError):
            value = 0.0
        if value > 0:
            return value
    return 0.0


def _slim(row: dict) -> dict:
    return {
        "cid": row.get("cid"),
        "username": row.get("username"),
        "fullName": row.get("fullName"),
        "type": row.get("type"),
        "gain_pct": round(row["gain"] * 100, 2) if isinstance(row.get("gain"), (int, float)) else None,
        "annualized_return_pct": round(row["annualizedReturn"] * 100, 2)
        if isinstance(row.get("annualizedReturn"), (int, float))
        else None,
        "riskScore": row.get("riskScore"),
        "copiers": row.get("copiers"),
        "profitableMonthsPct": row.get("profitableMonthsPct"),
        "popularInvestor": bool(row.get("popularInvestor")),
    }


def _history_out(stats: dict | None) -> dict | None:
    if not stats:
        return None
    return {
        "years": stats["years"],
        "positive_years": stats["positive_years"],
        "worst_year_pct": round(stats["worst_year"] * 100, 1),
    }


def _history_reason(stats: dict | None) -> str:
    if not stats:
        return "historique annuel indisponible"
    if stats["years"] < selection.HISTORY_MIN_YEARS:
        return f"historique trop court ({stats['years']} ans, minimum {selection.HISTORY_MIN_YEARS})"
    return (
        f"pertes passées trop fortes (pire année {stats['worst_year'] * 100:.1f} %, "
        f"{stats['losing_years']} année(s) négative(s))"
    )


def _emit(payload: dict, ok: bool = True):
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    raise SystemExit(0 if ok else 1)


def _load_state(path: Path) -> dict:
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("copies"), dict):
                return data
        except (OSError, ValueError):
            pass
    return {"copies": {}}


def _save_state(path: Path, state: dict):
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def _identity(username=None, cid=None) -> dict:
    if username and cid is not None:
        raise ValueError("Donne username ou cid, pas les deux.")
    if username:
        return {"parent_username": username}
    if cid is not None:
        return {"parent_cid": int(cid)}
    raise ValueError("Username ou cid manquant.")


# --- commandes --------------------------------------------------------------
def cmd_rankings(args):
    client = _client(args.env)
    config = selection.preset(args.preset) if args.preset else None
    params = {
        "period": args.period,
        "sort": args.sort,
        "page_size": 100 if config else 50,
        # Sans ce filtre, le tri par gain renvoie des comptes sans aucun copieur.
        "popularInvestor": True if (args.popular or config) else None,
    }
    if config:
        params["riskScoreMax"] = config["risk_score_max"]
    rows = _rows(client.rankings(**params))
    if config:
        def _years(username):
            try:
                return client.yearly_gains(username)
            except EtoroError:
                return None

        picked, _rejected = selection.select_with_history(
            rows,
            preset_name=args.preset,
            max_traders=args.limit or config["max_traders"],
            get_years=_years,
            sort=args.sort,
        )
        rows = [row for row, _ in picked]
    else:
        rows = selection.filter_traders(
            rows,
            risk_score_max=args.risk_max,
            copiers_min=args.copiers_min,
            gain_min=args.gain_min,
            popular_only=args.popular,
        )
        rows = selection.sort_rows(rows, args.sort)[: args.limit or 10]
    _emit({"ok": True, "env": client.env, "count": len(rows), "traders": [_slim(r) for r in rows]})


def cmd_copy(args):
    ok, message = selection.validate_amount(args.amount, max_per_trader=selection.MAX_PER_TRADER)
    if not ok:
        _fail(message)
    client = _client(args.env)
    try:
        ident = _identity(args.username, args.cid)
    except ValueError as exc:
        _fail(str(exc))
    if "parent_username" in ident:
        try:
            cids = client.resolve_parent_cids([ident["parent_username"]])
        except EtoroError as exc:
            _emit({"ok": False, "error": str(exc), "status": exc.status}, ok=False)
        cid = cids.get(str(ident["parent_username"]).strip().lower())
        if cid is None:
            _fail("Trader introuvable dans les fiches eToro.")
        ident = {"parent_cid": cid}
    amount = round(float(args.amount), 2)
    reference = new_reference_id()
    try:
        eligibility = client.eligibility(amount, **ident)
        result = client.start_copy(amount, reference, mirror_sl_pct=args.stop_loss_pct, **ident)
    except EtoroError as exc:
        _emit({"ok": False, "error": str(exc), "status": exc.status}, ok=False)
    _emit({"ok": True, "env": client.env, "referenceID": reference, "amount": amount, "eligibility": eligibility, "result": result})


def cmd_list(args):
    client = _client(args.env)
    try:
        mirrors = _mirrors(client)
    except EtoroError as exc:
        _emit({"ok": False, "error": str(exc), "status": exc.status}, ok=False)
    summary = []
    for mirror in mirrors:
        positions = mirror.get("positions") or []
        summary.append(
            {
                "mirrorID": mirror.get("mirrorID"),
                "parentCID": mirror.get("parentCID"),
                "parentUsername": mirror.get("parentUsername"),
                "status": mirror.get("mirrorStatusID"),
                "isPaused": bool(mirror.get("isPaused")),
                "positions": len(positions),
                "amount": round(_mirror_amount(mirror), 2),
                "openAmount": round(sum(float(p.get("amount") or 0) for p in positions), 2),
                "closedNetProfit": mirror.get("closedPositionsNetProfit"),
                "startedCopyDate": mirror.get("startedCopyDate"),
            }
        )
    _emit({"ok": True, "env": client.env, "count": len(summary), "copies": summary})


def cmd_close(args):
    client = _client(args.env)
    try:
        ident = _identity(args.username, args.cid)
        result = client.close_copy(mirror_id=args.mirror, unregister_type=args.mode, **ident)
    except ValueError as exc:
        _fail(str(exc))
    except EtoroError as exc:
        _emit({"ok": False, "error": str(exc), "status": exc.status}, ok=False)
    _emit({"ok": True, "env": client.env, "result": result})


def cmd_auto(args):
    config = selection.preset(args.preset)
    budget = float(args.budget)
    if budget <= 0:
        _fail("Le budget doit être strictement positif.")
    max_traders = int(args.max_traders or config["max_traders"])
    period = args.period or "CurrYear"
    client = _client(args.env)
    state_path = Path(args.state)
    state = _load_state(state_path)
    copies = state["copies"]

    try:
        rows = _rows(
            client.rankings(
                period=period,
                sort=config["sort"],
                page_size=100,
                popularInvestor=True,
                riskScoreMax=config["risk_score_max"],
            )
        )
        mirrors = _mirrors(client)
    except EtoroError as exc:
        _emit({"ok": False, "error": str(exc), "status": exc.status}, ok=False)

    def _years(username):
        try:
            return client.yearly_gains(username)
        except EtoroError:
            return None

    picked, rejected = selection.select_with_history(
        rows, preset_name=args.preset, max_traders=max_traders, get_years=_years
    )
    selected = [row for row, _ in picked]
    history_by_name = {str(row["username"]).strip().lower(): stats for row, stats in picked}
    mirrors_by_user = {}
    for mirror in mirrors:
        name = str(mirror.get("parentUsername") or "").strip().lower()
        if name:
            mirrors_by_user[name] = mirror

    # Une copie fermée à la main sur eToro sort de notre état.
    for name in list(copies):
        name = str(name).strip().lower()
        if name not in mirrors_by_user:
            copies.pop(name, None)

    # Le budget engagé vient des copies réelles du portefeuille, pas de l'état.
    # Une copie faite à la main sur eToro compte donc aussi dans le budget.
    state_changed = False
    engaged = 0.0
    for name, mirror in mirrors_by_user.items():
        amount = _mirror_amount(mirror)
        if amount <= 0:
            amount = float((copies.get(name) or {}).get("amount") or 0)
        engaged += amount
        if name in copies:
            if round(amount, 2) != round(float(copies[name].get("amount") or 0), 2):
                copies[name]["amount"] = round(amount, 2)
                state_changed = True
            if mirror.get("mirrorID") and copies[name].get("mirror_id") != mirror.get("mirrorID"):
                copies[name]["mirror_id"] = mirror.get("mirrorID")
                state_changed = True
    if state_changed:
        _save_state(state_path, state)

    result = {
        "ok": True,
        "env": client.env,
        "preset": args.preset,
        "period": period,
        "budget": budget,
        "selected": [
            {**_slim(r), "history": _history_out(history_by_name.get(str(r["username"]).strip().lower()))}
            for r in selected
        ],
        "started": [],
        "closed": [],
        "skipped": [],
        "engaged": 0.0,
        "remaining": 0.0,
        "errors": [],
    }

    # Candidats écartés par le filtre d'historique (pertes passées).
    for row, stats in rejected:
        result["skipped"].append(
            {"trader": row["username"], "reason": _history_reason(stats), "history": _history_out(stats)}
        )

    target_names = {str(r["username"]).strip().lower() for r in selected}

    if args.close_dropped:
        for name in list(copies):
            if name in target_names:
                continue
            mirror = mirrors_by_user.get(name)
            try:
                mirror_id = (mirror or {}).get("mirrorID") or copies[name].get("mirror_id")
                if mirror_id:
                    client.close_copy(mirror_id=int(mirror_id))
                else:
                    client.close_copy(parent_username=name)
                copies.pop(name, None)
                _save_state(state_path, state)
                result["closed"].append(name)
            except EtoroError as exc:
                result["errors"].append({"trader": name, "action": "close", "error": str(exc), "status": exc.status})

    engaged = round(engaged, 2)
    remaining = round(budget - engaged, 2)
    result["engaged"] = engaged
    result["remaining"] = max(0.0, remaining)

    to_start = [r for r in selected if str(r["username"]).strip().lower() not in mirrors_by_user]
    to_start = [r for r in to_start if str(r["username"]).strip().lower() not in copies]

    affordable = selection.affordable_count(remaining, len(to_start))
    if affordable <= 0:
        for row in to_start:
            result["skipped"].append({"trader": row["username"], "reason": "budget épuisé ou inférieur au minimum eToro"})
    else:
        chosen = to_start[:affordable]
        for row in to_start[affordable:]:
            result["skipped"].append(
                {
                    "trader": row["username"],
                    "reason": f"budget insuffisant (minimum eToro : {selection.MIN_COPY:g} par trader)",
                }
            )
        amounts = selection.allocate(remaining, len(chosen))
        try:
            parent_cids = client.resolve_parent_cids([row["username"] for row in chosen])
        except EtoroError as exc:
            parent_cids = {}
            result["errors"].append({"action": "lookup", "error": str(exc), "status": exc.status})
        for row, amount in zip(chosen, amounts):
            name = str(row["username"]).strip().lower()
            cid = parent_cids.get(name)
            try:
                # L'API de copie attend le realCID de l'investisseur (fiche user-info),
                # pas le cid du classement ni le pseudo (ces deux donnent le code 972).
                if cid is None:
                    result["errors"].append(
                        {"trader": row["username"], "action": "copy", "error": "realCID introuvable pour ce trader"}
                    )
                    continue
                ident = {"parent_cid": int(cid)}
                verdict = client.eligibility(amount, **ident)
                if not verdict.get("isSuccess"):
                    code = verdict.get("errorCode")
                    message = verdict.get("errorMessage") or (
                        f"Copie non autorisée par eToro (code {code}). Vérifie l'éligibilité de ton compte et du trader."
                    )
                    result["errors"].append(
                        {
                            "trader": row["username"],
                            "action": "copy",
                            "error": message,
                            "code": code,
                            "parentCID": verdict.get("parentCID"),
                        }
                    )
                    continue
                reference = new_reference_id()
                client.start_copy(amount, reference, **ident)
                copies[name] = {
                    "cid": cid,
                    "amount": amount,
                    "reference_id": reference,
                    "started_at": _now(),
                    "mirror_id": None,
                }
                _save_state(state_path, state)
                result["started"].append({"trader": row["username"], "amount": amount, "referenceID": reference})
            except EtoroError as exc:
                result["errors"].append({"trader": row["username"], "action": "copy", "error": str(exc), "status": exc.status})

    result["ok"] = not result["errors"]
    _emit(result, ok=result["ok"])


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="copytrader", description="Suiveur eToro : copier automatiquement les meilleurs traders.")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("rankings", help="Afficher le classement des traders")
    p.add_argument("--env", choices=["demo", "real"], default=None)
    p.add_argument("--period", default="CurrYear", choices=selection.PERIODS)
    p.add_argument("--sort", default="-gain", choices=selection.SORTS)
    p.add_argument("--preset", choices=list(selection.PRESETS), default=None)
    p.add_argument("--limit", type=int, default=None)
    p.add_argument("--risk-max", type=int, default=None)
    p.add_argument("--copiers-min", type=int, default=None)
    p.add_argument("--gain-min", type=float, default=None, help="Gain minimal en fraction (0.1 = 10 %%)")
    p.add_argument("--popular", action="store_true")
    p.set_defaults(func=cmd_rankings)

    p = sub.add_parser("copy", help="Copier un trader avec un montant donné")
    p.add_argument("--env", choices=["demo", "real"], default=None)
    p.add_argument("--username", default=None)
    p.add_argument("--cid", type=int, default=None)
    p.add_argument("--amount", type=float, required=True)
    p.add_argument("--stop-loss-pct", type=float, default=None, help="Stop-loss de la copie (0 à 100)")
    p.set_defaults(func=cmd_copy)

    p = sub.add_parser("list", help="Lister les copies en cours")
    p.add_argument("--env", choices=["demo", "real"], default=None)
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("close", help="Fermer une copie")
    p.add_argument("--env", choices=["demo", "real"], default=None)
    p.add_argument("--mirror", type=int, default=None)
    p.add_argument("--username", default=None)
    p.add_argument("--cid", type=int, default=None)
    p.add_argument("--mode", choices=["Close", "Detach"], default="Close")
    p.set_defaults(func=cmd_close)

    p = sub.add_parser("auto", help="Suivi automatique : sélectionner, copier, fermer les sortants")
    p.add_argument("--env", choices=["demo", "real"], default=None)
    p.add_argument("--preset", default="equilibre", choices=list(selection.PRESETS))
    p.add_argument("--budget", type=float, default=selection.DEFAULT_BUDGET)
    p.add_argument("--max-traders", type=int, default=None)
    p.add_argument("--period", default="CurrYear", choices=selection.PERIODS)
    p.add_argument("--close-dropped", action="store_true", help="Fermer les copies des traders sortis de la sélection")
    p.add_argument("--state", default=DEFAULT_STATE)
    p.set_defaults(func=cmd_auto)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
