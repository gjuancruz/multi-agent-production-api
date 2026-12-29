from math import isclose
from typing import Literal

from langchain_core.messages import AIMessage
from langgraph.graph import END, START, StateGraph
from openai import AsyncOpenAI

from app.agents.analyst_agent import analyze
from app.agents.research_agent import research
from app.hitl import request_approval
from app.state import State

MAX_RESEARCH_ATTEMPTS = 2


def collect_evidence(state: State) -> dict[int, set[int]]:
    start_year, end_year = state["request"]["years"]
    evidence = {start_year: set(), end_year: set()}
    for item in state["contributions"]:
        if item["agent"] != "Researcher":
            continue
        for row in item.get("observations", []):
            if row["year"] in evidence and row["source"] and row["population"] > 0:
                evidence[row["year"]].add(row["population"])

    return evidence


def supervise(state: State) -> dict:
    """Controla los reintentos y autoriza el cierre según la evidencia y la validación."""
    evidence = collect_evidence(state)
    research_attempts = sum(item["agent"] == "Researcher" for item in state["contributions"])
    conflicts = [year for year, values in evidence.items() if len(values) > 1]
    if conflicts:
        return {
            "next_agent": "Synthesis",
            "task_completed": False,
            "feedback": f"Hay cifras incompatibles para {', '.join(map(str, conflicts))}.",
        }

    missing = [year for year, values in evidence.items() if not values]
    if missing:
        reason = f"Faltan cifras verificables para {', '.join(map(str, missing))}."
        if research_attempts < MAX_RESEARCH_ATTEMPTS:
            return {"next_agent": "Researcher", "feedback": reason}
        return {"next_agent": "Synthesis", "feedback": reason, "task_completed": False}

    if not any(item["agent"] == "Analyst" for item in state["contributions"]):
        return {"next_agent": "Analyst", "feedback": "La evidencia cubre ambos años."}

    if "validation_passed" not in state:
        return {"next_agent": "Validation", "feedback": "Hay un cálculo pendiente de verificar."}

    valid = state["validation_passed"]
    return {
        "next_agent": "Synthesis",
        "task_completed": valid,
        "feedback": "Resultado validado." if valid else "El cálculo no coincide con la evidencia.",
    }


def validate(state: State) -> dict:
    """Contrasta el cálculo con las observaciones originales del Investigador."""
    start_year, end_year = state["request"]["years"]
    evidence = collect_evidence(state)
    start, end = (next(iter(evidence[year])) for year in (start_year, end_year))
    analysis = next(item["analysis"] for item in state["contributions"] if "analysis" in item)
    valid = (
        analysis["years"] == (start_year, end_year)
        and analysis["populations"] == (start, end)
        and analysis["difference"] == end - start
        and isclose(analysis["percent"], (end - start) / start * 100)
    )
    return {"validation_passed": valid}


def route(state: State) -> Literal["Researcher", "Analyst", "Validation", "Synthesis"]:
    return state["next_agent"]


def synthesize(state: State) -> dict:
    if state["task_completed"]:
        result = next(item["analysis"] for item in state["contributions"] if "analysis" in item)
        start_year, end_year = result["years"]
        start, end = result["populations"]
        difference = result["difference"]
        percent = f"{result['percent']:+.2f}".replace(".", ",")
        sources = dict.fromkeys(
            row["source"] for item in state["contributions"] for row in item.get("observations", [])
        )
        answer = (
            f"{state['request']['country_name']} tenía {start:_} habitantes en {start_year} "
            f"y {end:_} en {end_year}. La variación fue de {difference:+_} habitantes "
            f"({percent} % respecto de {start_year}).".replace("_", ".")
        )
        answer += "\n\nFuentes\n" + "\n".join(f"- {source}" for source in sources)
    else:
        answer = f"No pude completar la comparación. {state['feedback']}"
        issues = [item["issue"] for item in state["contributions"] if "issue" in item]
        if issues:
            answer += "\nDetalles de la consulta\n" + "\n".join(f"- {issue}" for issue in issues)

    return {"answer": answer, "messages": [AIMessage(content=answer, name="Synthesis")]}


def after_synthesis(state: State) -> Literal["HumanApproval", "__end__"]:
    if state["task_completed"] and state.get("commentary_requested"):
        return "HumanApproval"
    return END


def after_approval(state: State) -> Literal["LLMCommentary", "__end__"]:
    return "LLMCommentary" if state["approved"] else END


def build_graph(checkpointer, client: AsyncOpenAI | None, model: str):
    async def write_commentary(state: State) -> dict:
        if not state.get("approved") or client is None:
            raise RuntimeError("La llamada al modelo requiere aprobación y credenciales.")
        response = await client.chat.completions.create(
            model=model,
            max_completion_tokens=160,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "Explicá en español y en dos oraciones la variación demográfica "
                        "verificada. No agregues cifras ni causas que no estén documentadas."
                    ),
                },
                {"role": "user", "content": state["answer"]},
            ],
            store=False,
        )
        commentary = response.choices[0].message.content
        if not commentary:
            raise RuntimeError("El modelo devolvió una explicación vacía.")
        return {"commentary": commentary}

    builder = StateGraph(State)
    builder.add_node("Supervisor", supervise)
    builder.add_node("Researcher", research)
    builder.add_node("Analyst", analyze)
    builder.add_node("Validation", validate)
    builder.add_node("Synthesis", synthesize)
    builder.add_node("HumanApproval", request_approval)
    builder.add_node("LLMCommentary", write_commentary)
    builder.add_edge(START, "Supervisor")
    builder.add_conditional_edges("Supervisor", route)
    builder.add_edge("Researcher", "Supervisor")
    builder.add_edge("Analyst", "Supervisor")
    builder.add_edge("Validation", "Supervisor")
    builder.add_conditional_edges("Synthesis", after_synthesis)
    builder.add_conditional_edges("HumanApproval", after_approval)
    builder.add_edge("LLMCommentary", END)
    return builder.compile(checkpointer=checkpointer, name="PopulationAgents")
