"""目的地停留与住宿约束。所有日期和时间采用北京时间。"""

from datetime import date, datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

Clock = Annotated[str, Field(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")]
Money = Annotated[float, Field(ge=0, le=10000000, allow_inf_nan=False, multiple_of=0.01)]


class JourneyError(ValueError):
    """可向用户说明的目的地约束冲突。"""


class ServiceUnavailable(JourneyError):
    """必要服务未能返回结果，重试时保留原条件。"""


class Stay(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    name: str = Field(min_length=2, max_length=100)
    start: date
    end: date
    booked: bool = True
    nightly: Money | None = None
    checkin: Clock | None = None
    checkout: Clock | None = None
    early_storage: bool = False
    late_storage: bool = False
    night_desk: bool = False

    @model_validator(mode="after")
    def check_dates(self):
        if self.end <= self.start:
            raise ValueError("退房日期必须晚于入住日期")
        return self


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
    stay: Stay | None = None

    @model_validator(mode="after")
    def validate_party(self):
        if self.no_stay:
            if self.stay:
                raise ValueError("无住宿模式与已订酒店冲突")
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
        if not self.no_stay and first == last and not self.stay:
            raise JourneyError("同日往返请勾选无需住宿，凌晨到店请填写已确认的前一晚住宿")
        return start, end
