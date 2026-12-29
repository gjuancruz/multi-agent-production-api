from langgraph.types import interrupt

from app.state import State

APPROVAL_DETAILS = {
    "action": "LLMCommentary",
    "reason": "La explicación usa un servicio externo que factura por tokens.",
    "max_completion_tokens": 160,
}


def request_approval(state: State) -> dict:
    decision = interrupt({
        **APPROVAL_DETAILS,
        "country": state["request"]["country_name"],
        "years": list(state["request"]["years"]),
    })
    return {"approved": decision is True}
