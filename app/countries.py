import json
import re
import unicodedata
from dataclasses import dataclass
from http.client import HTTPException
from urllib.request import urlopen


@dataclass(frozen=True)
class Country:
    code: str
    short_code: str
    name: str


DEMO_COUNTRIES = (
    Country("ARG", "AR", "Argentina"),
    Country("CHL", "CL", "Chile"),
    Country("URY", "UY", "Uruguay"),
)


class CatalogUnavailable(RuntimeError):
    """El catálogo del Banco Mundial no está disponible."""


def normalize(value: str) -> str:
    plain = "".join(
        char for char in unicodedata.normalize("NFD", value.casefold())
        if not unicodedata.combining(char)
    )
    return " ".join(re.findall(r"[^\W_]+", plain))


def load_countries(language: str) -> tuple[Country, ...]:
    base = "https://api.worldbank.org/v2"
    if language == "es":
        base += "/es"
    countries = []
    page = 1
    try:
        while True:
            url = f"{base}/country?format=json&per_page=400&page={page}"
            with urlopen(url, timeout=8) as response:
                limit = 1_000_000
                body = response.read(limit + 1)
            if len(body) > limit:
                raise ValueError("La respuesta supera el tamaño esperado.")
            metadata, rows = json.loads(body)
            for row in rows:
                if row["region"]["id"] != "NA" and row["name"] and re.fullmatch(r"[A-Z]{3}", row["id"]):
                    countries.append(Country(row["id"], row["iso2Code"], row["name"]))
            pages = int(metadata["pages"])
            if not 1 <= page <= pages <= 20:
                raise ValueError("Paginación inesperada.")
            if page == pages:
                break
            page += 1
        if not countries:
            raise ValueError("El catálogo está vacío.")
    except (OSError, HTTPException, ValueError, TypeError, KeyError) as exc:
        raise CatalogUnavailable(f"No pude consultar el catálogo de países del Banco Mundial. {exc}") from exc
    return tuple(countries)


def resolve_country(value: str, offline: bool, *, in_query: bool = False) -> Country:
    normalized = normalize(value)
    is_code = not in_query and re.fullmatch(r"[a-z]{2,3}", normalized)
    languages = ("en",) if is_code else ("es", "en")
    if offline:
        languages = ("demo",)
    last_error = None
    for language in languages:
        try:
            catalog = DEMO_COUNTRIES if offline else load_countries(language)
        except CatalogUnavailable as exc:
            last_error = exc
            continue

        if in_query:
            # Conserva nombres compuestos como Guinea Ecuatorial frente a Guinea.
            hits = []
            for country in catalog:
                name = normalize(country.name)
                hits.extend(
                    (match.start(), match.end(), country)
                    for match in re.finditer(rf"\b{re.escape(name)}\b", normalized)
                    if name
                )
            matches = {
                country for start, end, country in hits
                if not any(a <= start and end <= b and (a, b) != (start, end) for a, b, _ in hits)
            }
        else:
            matches = {
                country for country in catalog
                if normalized in (country.code.lower(), country.short_code.lower(), normalize(country.name))
            }

        if len(matches) == 1:
            return matches.pop()
        if matches:
            raise ValueError("La solicitud coincide con varios países. Indicá un código con --country.")

    if offline:
        raise ValueError("La demo admite Argentina, Chile y Uruguay.")
    if last_error:
        raise last_error
    raise ValueError("No encontré el país. Usá el nombre del catálogo o un código con --country.")
