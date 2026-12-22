"""目的地停留与住宿约束。所有日期和时间采用北京时间。"""

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

Clock = Annotated[str, Field(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")]


class JourneyError(ValueError):
    """可向用户说明的目的地约束冲突。"""


class ServiceUnavailable(JourneyError):
    """必要服务未能返回结果，重试时保留原条件。"""


class JourneyInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    arrival_time: Clock = Field(description="抵达时间 HH:mm")
    departure_time: Clock = Field(description="离开时间 HH:mm")
    arrival_place: str = Field(default="", max_length=120, description="抵达枢纽（选填）")
    departure_place: str = Field(default="", max_length=120, description="离开枢纽（选填）")
    people: int = Field(default=1, ge=1, le=50)
    guests: int = Field(default=1, ge=0, le=50)
    rooms: int = Field(default=1, ge=0, le=50)
    no_stay: bool = False

    @model_validator(mode="before")
    @classmethod
    def migrate_empty_stay(cls, data):
        # 旧的推荐酒店行程会附带一个空字段，非空的指定酒店输入不再接受。
        if isinstance(data, dict) and data.get("stay") is None and "stay" in data:
            return {k: v for k, v in data.items() if k != "stay"}
        return data

    @model_validator(mode="after")
    def validate_party(self):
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
            raise JourneyError("同日往返请勾选无需住宿")
        return start, end
