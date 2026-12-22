"""目的地停留与住宿约束。所有日期和时间采用北京时间。"""

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

Clock = Annotated[str, Field(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")]


class JourneyError(ValueError):
    """可向用户说明的目的地约束冲突。"""


class ServiceUnavailable(JourneyError):
    """必要服务未能返回结果，重试时保留原条件。"""


class HubSelection(JourneyError):
    def __init__(self, purpose, text, choices):
        super().__init__(f"请确认{purpose}“{text}”对应的地点，或补充站名、区域或航站楼后重试。")
        self.hub = dict(
            field="arrival" if purpose == "抵达枢纽" else "departure", query=text, options=choices
        )


class JourneyInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    arrival_time: Clock = Field(description="抵达时间 HH:mm")
    departure_time: Clock = Field(description="离开时间 HH:mm")
    arrival_place: str = Field(default="", max_length=120, description="抵达枢纽（选填）")
    departure_place: str = Field(default="", max_length=120, description="离开枢纽（选填）")
    arrival_id: str = Field(default="", max_length=80)
    departure_id: str = Field(default="", max_length=80)
    people: int = Field(default=1, ge=1, le=50)
    guests: int = Field(default=1, ge=0, le=50)
    rooms: int = Field(default=1, ge=0, le=50)
    no_stay: bool = False

    @model_validator(mode="before")
    @classmethod
    def migrate_empty_stay(cls, data):
        # 允许旧版历史直接重排，但不把旧的寄存设置带到新行程。
        if isinstance(data, dict):
            data = {k: v for k, v in data.items() if k != "policy" and not (k == "stay" and v is None)}
        return data

    @model_validator(mode="after")
    def validate_party(self):
        if (self.arrival_id and not self.arrival_place) or (
            self.departure_id and not self.departure_place
        ):
            raise ValueError("请重新选择抵离枢纽。")
        if self.no_stay:
            self.guests = self.rooms = 0
        elif not 1 <= self.rooms <= self.guests <= self.people:
            raise ValueError("请检查同行人数、住宿人数和房间数")
        return self

    def bounds(self, first: str, last: str):
        start = datetime.fromisoformat(first + "T" + self.arrival_time)
        end = datetime.fromisoformat(last + "T" + self.departure_time)
        if start >= end:
            raise JourneyError("离开时间必须晚于抵达时间")
        if self.no_stay and first != last:
            raise JourneyError("无住宿一日游需要当日抵达并离开")
        if not self.no_stay and first == last:
            raise JourneyError("同日游无需住宿，请核对日期并重新规划")
        return start, end
