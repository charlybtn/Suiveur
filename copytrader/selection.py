"""Règles de sélection des traders et de répartition du budget (fonctions pures)."""

from __future__ import annotations

import math
from datetime import datetime, timezone

PERIODS = [
    "CurrMonth",
    "OneMonthAgo",
    "TwoMonthsAgo",
    "CurrQuarter",
    "ThreeMonthsAgo",
    "SixMonthsAgo",
    "CurrYear",
    "OneYearAgo",
    "LastYear",
    "LastTwoYears",
    "AbsOneYear",
    "AbsTwoYears",
]

SORTS = [
    "-gain",
    "-annualizedReturn",
    "-copiers",
    "-riskScore",
    "-profitableMonthsPct",
    "-aumValue",
]

# Profils de sélection. Les valeurs sont des garde-fous de risque indicatifs.
# Plafond de risque commun à tous les profils : 3 sur 10 maximum.
MAX_RISK_SCORE = 3

PRESETS = {
    "prudent": {
        "label": "Prudent",
        "risk_score_max": MAX_RISK_SCORE,
        "copiers_min": 50,
        "profitable_months_min": 0.6,
        "max_traders": 3,
        "sort": "-gain",
    },
    "equilibre": {
        "label": "Équilibré",
        "risk_score_max": MAX_RISK_SCORE,
        "copiers_min": 100,
        "profitable_months_min": 0.55,
        "max_traders": 5,
        "sort": "-gain",
    },
    "dynamique": {
        "label": "Dynamique",
        "risk_score_max": MAX_RISK_SCORE,
        "copiers_min": 50,
        "profitable_months_min": 0.5,
        "max_traders": 5,
        "sort": "-gain",
    },
}

# Historique annuel exigé : des pertes faibles ou nulles.
# Années complètes uniquement (l'année en cours est ignorée).
HISTORY_MIN_YEARS = 3
HISTORY_MAX_LOSING_YEARS = 1
HISTORY_MAX_LOSS = -0.05
HISTORY_MAX_CHECKS = 60

DEFAULT_BUDGET = 250.0
MAX_PER_TRADER = 250.0
# eToro refuse les copies en dessous de 200 (montant dans la devise du compte).
MIN_COPY = 200.0


def preset(name: str) -> dict:
    if name not in PRESETS:
        raise ValueError(f"Profil inconnu : {name}")
    return dict(PRESETS[name])


def _num(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value):
        return None
    return value


def _fraction(value):
    """Accepte une fraction (0,62) ou un pourcentage (62) et renvoie une fraction."""
    number = _num(value)
    if number is None:
        return None
    return number / 100.0 if number > 1 else number


def filter_traders(
    rows,
    risk_score_max=None,
    copiers_min=None,
    gain_min=None,
    profitable_months_min=None,
    popular_only: bool = False,
):
    """Garde les traders qui respectent tous les seuils demandés.

    Un trader dont la donnée nécessaire est absente est écarté dès qu'un seuil la concerne.
    """
    out = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        username = str(row.get("username") or "").strip()
        if not username:
            continue
        if popular_only and not row.get("popularInvestor"):
            continue
        risk = _num(row.get("riskScore"))
        if risk_score_max is not None and (risk is None or risk > risk_score_max):
            continue
        copiers = _num(row.get("copiers"))
        if copiers_min is not None and (copiers is None or copiers < copiers_min):
            continue
        gain = _num(row.get("gain"))
        if gain_min is not None and (gain is None or gain < gain_min):
            continue
        months = _fraction(row.get("profitableMonthsPct"))
        if profitable_months_min is not None and (months is None or months < profitable_months_min):
            continue
        out.append(row)
    return out


def sort_rows(rows, sort: str = "-gain"):
    """Trie les lignes du classement. Les valeurs absentes passent en dernier."""
    key_name = sort.lstrip("-")
    reverse = sort.startswith("-")

    def key(row):
        value = _num(row.get(key_name))
        return (value is not None, value if value is not None else 0)

    return sorted(rows, key=key, reverse=reverse)


def select_traders(rows, preset_name: str = "equilibre", max_traders: int | None = None, sort: str | None = None):
    """Applique un profil, trie et garde les N premiers traders."""
    config = preset(preset_name)
    limit = int(max_traders) if max_traders is not None else int(config["max_traders"])
    if limit <= 0:
        return []
    kept = filter_traders(
        rows,
        risk_score_max=config["risk_score_max"],
        copiers_min=config["copiers_min"],
        profitable_months_min=config["profitable_months_min"],
    )
    return sort_rows(kept, sort or config["sort"])[:limit]


def history_stats(years, current_year=None):
    """Statistiques annuelles sur les années complètes. years = itérable de (année, gain en fraction)."""
    if current_year is None:
        current_year = datetime.now(timezone.utc).year
    full = {}
    for item in years or []:
        try:
            year = int(item[0])
            gain = float(item[1])
        except (TypeError, ValueError, IndexError):
            continue
        if not math.isfinite(gain) or year >= int(current_year):
            continue
        full[year] = gain
    if not full:
        return None
    values = list(full.values())
    positive = sum(1 for value in values if value > 0)
    return {
        "years": len(values),
        "positive_years": positive,
        "losing_years": len(values) - positive,
        "worst_year": min(values),
    }


def history_ok(
    stats,
    min_years: int = HISTORY_MIN_YEARS,
    max_losing: int = HISTORY_MAX_LOSING_YEARS,
    max_loss: float = HISTORY_MAX_LOSS,
):
    """Vrai si l'historique montre des pertes faibles ou nulles."""
    if not stats:
        return False
    if stats["years"] < int(min_years):
        return False
    if stats["losing_years"] > int(max_losing):
        return False
    return stats["worst_year"] >= float(max_loss) - 1e-9


def select_with_history(
    rows,
    preset_name: str = "equilibre",
    max_traders: int | None = None,
    get_years=None,
    current_year=None,
    sort: str | None = None,
    max_checks: int = HISTORY_MAX_CHECKS,
):
    """Comme select_traders, mais ne garde que les traders dont l'historique annuel est régulier.

    get_years(username) renvoie une liste de (année, gain) ou None si indisponible.
    Renvoie (gardés, écartés) : deux listes de (ligne, stats).
    """
    config = preset(preset_name)
    limit = int(max_traders) if max_traders is not None else int(config["max_traders"])
    if limit <= 0:
        return [], []
    kept = filter_traders(
        rows,
        risk_score_max=config["risk_score_max"],
        copiers_min=config["copiers_min"],
        profitable_months_min=config["profitable_months_min"],
    )
    ordered = sort_rows(kept, sort or config["sort"])
    picked, rejected = [], []
    checks = 0
    for row in ordered:
        if len(picked) >= limit or checks >= int(max_checks):
            break
        checks += 1
        years = None
        if get_years is not None:
            try:
                years = get_years(row["username"])
            except Exception:
                years = None
        stats = history_stats(years, current_year)
        if history_ok(stats):
            picked.append((row, stats))
        else:
            rejected.append((row, stats))
    return picked, rejected


def allocate(budget: float, count: int):
    """Répartit un budget en parts égales au centime près. La somme vaut exactement le budget."""
    if count <= 0:
        return []
    cents = int(round(float(budget) * 100))
    if cents <= 0:
        raise ValueError("Budget trop petit pour être réparti.")
    base, remainder = divmod(cents, count)
    return [round((base + (1 if i < remainder else 0)) / 100.0, 2) for i in range(count)]


def affordable_count(budget, count, min_amount: float = MIN_COPY):
    """Nombre de traders que le budget permet de copier au montant minimum."""
    if count <= 0:
        return 0
    cents = int(round(float(budget) * 100))
    minimum = int(round(float(min_amount) * 100))
    if cents <= 0:
        return 0
    if minimum <= 0:
        return int(count)
    return min(int(count), cents // minimum)


def validate_amount(amount, budget=None, engaged: float = 0.0, max_per_trader: float | None = MAX_PER_TRADER, min_amount: float | None = MIN_COPY):
    """Vérifie un montant à investir. Renvoie (ok, message)."""
    try:
        value = float(amount)
    except (TypeError, ValueError):
        return False, "Montant invalide."
    if not math.isfinite(value) or value <= 0:
        return False, "Le montant doit être strictement positif."
    if min_amount is not None and value < float(min_amount) - 0.005:
        return False, f"Montant inférieur au minimum eToro ({min_amount:g} par trader)."
    if max_per_trader is not None and value > float(max_per_trader) + 1e-9:
        return False, f"Montant au-dessus du plafond par trader ({max_per_trader})."
    if budget is not None and float(engaged) + value > float(budget) + 0.005:
        return False, "Budget total dépassé."
    return True, ""
