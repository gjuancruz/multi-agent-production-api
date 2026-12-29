from langchain_core.tools import tool

from app.state import Analysis, State


@tool
def compute_change(start_year: int, end_year: int, start: int, end: int) -> Analysis:
    """Calcula la diferencia absoluta y porcentual sobre la población inicial."""
    difference = end - start
    return {
        "years": (start_year, end_year),
        "populations": (start, end),
        "difference": difference,
        "percent": difference * 100 / start,
    }


def analyze(state: State) -> dict:
    start_year, end_year = state["request"]["years"]
    observations = {
        row["year"]: row["population"]
        for item in state["contributions"]
        if item["agent"] == "Researcher"
        for row in item.get("observations", [])
    }
    result = compute_change.invoke({
        "start_year": start_year,
        "end_year": end_year,
        "start": observations[start_year],
        "end": observations[end_year],
    })
    return {"contributions": [{"agent": "Analyst", "attempt": 1, "analysis": result}]}
