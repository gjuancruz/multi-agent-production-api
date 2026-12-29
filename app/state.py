from operator import add
from typing import Annotated, Literal, NotRequired, TypedDict

from langgraph.graph import MessagesState


class Request(TypedDict):
    country: str
    country_name: str
    years: tuple[int, int]
    offline: bool


class Observation(TypedDict):
    year: int
    population: int
    source: str


class Analysis(TypedDict):
    years: tuple[int, int]
    populations: tuple[int, int]
    difference: int
    percent: float


class Contribution(TypedDict):
    agent: Literal["Researcher", "Analyst"]
    attempt: int
    observations: NotRequired[list[Observation]]
    analysis: NotRequired[Analysis]
    issue: NotRequired[str]


class State(MessagesState):
    request: Request
    contributions: Annotated[list[Contribution], add]
    next_agent: Literal["Researcher", "Analyst", "Validation", "Synthesis"]
    feedback: str
    validation_passed: NotRequired[bool]
    task_completed: bool
    answer: str
    commentary_requested: NotRequired[bool]
    approved: NotRequired[bool]
    commentary: NotRequired[str]
