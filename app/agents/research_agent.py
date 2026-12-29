import json
from http.client import HTTPException
from re import fullmatch
from urllib.parse import urlencode
from urllib.request import urlopen

from langchain_core.tools import tool

from app.state import Observation, State

MAX_RESPONSE_BYTES = 1_000_000
DEMO = {
    "ARG": {2010: 40_000_000, 2020: 45_000_000, 2022: 46_000_000},
    "CHL": {2010: 17_000_000, 2020: 19_000_000, 2022: 19_500_000},
    "URY": {2010: 3_300_000, 2020: 3_500_000, 2022: 3_450_000},
}


@tool
def search_population(country: str, years: list[int], offline: bool) -> list[Observation]:
    """Busca población total para un país y años específicos."""
    if not fullmatch(r"[A-Z]{3}", country) or not 1 <= len(years) <= 2:
        raise ValueError("Indicá un código de país de tres letras y uno o dos años.")
    if offline:
        return [
            {"year": year, "population": population, "source": "Datos simulados de la demo"}
            for year, population in DEMO.get(country, {}).items()
            if year in years
        ]

    date = str(years[0]) if len(years) == 1 else f"{min(years)}:{max(years)}"
    query = urlencode({"format": "json", "date": date, "per_page": 100})
    source = f"https://api.worldbank.org/v2/country/{country}/indicator/SP.POP.TOTL?{query}"
    with urlopen(source, timeout=8) as response:
        body = response.read(MAX_RESPONSE_BYTES + 1)
    if len(body) > MAX_RESPONSE_BYTES:
        raise ValueError("La respuesta del Banco Mundial excede el tamaño esperado.")
    payload = json.loads(body)

    if not isinstance(payload, list) or len(payload) != 2 or not isinstance(payload[0], dict):
        raise ValueError("La API no devolvió una serie de población.")
    metadata, rows = payload
    if rows is None and metadata.get("total") in (0, "0"):
        return []
    if not isinstance(rows, list):
        raise ValueError("La API devolvió un formato de observaciones inesperado.")

    observations: list[Observation] = []
    for row in rows:
        if (
            row["countryiso3code"] == country
            and row["indicator"]["id"] == "SP.POP.TOTL"
            and int(row["date"]) in years
            and type(row["value"]) is int
            and row["value"] > 0
        ):
            observations.append(
                {"year": int(row["date"]), "population": row["value"], "source": source}
            )
    return observations


def research(state: State) -> dict:
    request = state["request"]
    previous = [item for item in state["contributions"] if item["agent"] == "Researcher"]
    available = {row["year"] for item in previous for row in item.get("observations", [])}
    pending = [year for year in request["years"] if year not in available]
    contribution = {"agent": "Researcher", "attempt": len(previous) + 1}

    observations = []
    issues = []
    queries = [[year] for year in pending] if previous else [pending]
    for years in queries:
        try:
            observations.extend(search_population.invoke({
                "country": request["country"],
                "years": years,
                "offline": request["offline"],
            }))
        except (OSError, HTTPException, ValueError, TypeError, KeyError) as exc:
            issues.append(f"{', '.join(map(str, years))}: {exc}")

    contribution["observations"] = observations
    if issues:
        contribution["issue"] = " / ".join(issues)
    return {"contributions": [contribution]}
