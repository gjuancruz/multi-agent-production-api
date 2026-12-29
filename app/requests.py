import re
from datetime import date

from app.countries import normalize, resolve_country
from app.state import Request


def parse_request(query: str, offline: bool) -> Request:
    normalized = normalize(query)
    years = sorted({int(year) for year in re.findall(r"\b[0-9]{4}\b", normalized)})
    if not re.search(r"\b(poblacion|habitantes)\b", normalized) or len(years) != 2:
        raise ValueError("Pedí la población de un país para dos años distintos.")
    return build_request(query, years, offline, in_query=True)


def build_request(value: str, years: list[int], offline: bool, *, in_query: bool = False) -> Request:
    start, end = sorted(years)
    current_year = date.today().year
    if not 1960 <= start < end <= current_year:
        raise ValueError(f"Elegí dos años distintos entre 1960 y {current_year}.")
    country = resolve_country(value, offline, in_query=in_query)
    return {
        "country": country.code,
        "country_name": country.name,
        "years": (start, end),
        "offline": offline,
    }
