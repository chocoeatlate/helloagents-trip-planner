"""中国境内单目的地、直达行程的约束。所有日期和时间采用北京时间。"""

from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Clock = Annotated[str, Field(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")]
Moment = Annotated[str, Field(pattern=r"^\d{4}-\d\d-\d\dT(?:[01]\d|2[0-3]):[0-5]\d$")]
Money = Annotated[float, Field(ge=0, le=10000000, allow_inf_nan=False, multiple_of=0.01)]
Mode = Literal["智能推荐", "高铁/动车", "普通火车", "飞机", "自驾"]


class Booking(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    mode: Literal["高铁/动车", "普通火车", "飞机"]
    number: str = Field(min_length=2, max_length=16)
    origin: str = Field(min_length=2, max_length=70)
    destination: str = Field(min_length=2, max_length=70)
    departure: Moment
    arrival: Moment
    fare: Money | None = None
    seat: str = Field(default="", max_length=40)
    booked: bool = True
    confirmed: Literal[True]
    advance: int | None = Field(None, ge=10, le=480)
    claim: int | None = Field(None, ge=0, le=240)

    @model_validator(mode="after")
    def check_time(self):
        if datetime.fromisoformat(self.departure) >= datetime.fromisoformat(self.arrival):
            raise ValueError("抵达必须晚于出发，跨夜时请选择次日日期")
        return self


class Stay(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    name: str = Field(min_length=2, max_length=100)
    start: date
    end: date
    nightly: Money | None = None
    checkin: Clock | None = None
    checkout: Clock | None = None
    early_storage: bool = False
    late_storage: bool = False
    night_desk: bool = False


class JourneyInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    origin: str = Field(min_length=2, max_length=40)
    address: str = Field(default="", max_length=120)
    mode: Mode = "智能推荐"
    priority: Literal["综合推荐", "时间优先", "费用优先", "舒适度优先"] = "综合推荐"
    returning: bool = False
    people: int = Field(default=1, ge=1, le=50)
    guests: int = Field(default=1, ge=0, le=50)
    rooms: int = Field(default=1, ge=0, le=50)
    no_stay: bool = False
    allow_drive: bool = False
    parking: str = Field(default="", max_length=100)
    leave: Clock | None = None
    latest: Moment | None = None
    back_after: Clock | None = None
    back_by: Moment | None = None
    outbound: Booking | None = None
    inbound: Booking | None = None
    stay: Stay | None = None
    from_code: str = ""
    to_code: str = ""
    from_station: str = ""
    to_station: str = ""
    out_id: str = ""
    back_id: str = ""
    extras: Money = 0

    @model_validator(mode="after")
    def validate_party(self):
        if self.no_stay:
            if self.stay:
                raise ValueError("无住宿模式与已订酒店冲突")
            self.guests = self.rooms = 0
        elif not 1 <= self.rooms <= self.guests <= self.people:
            raise ValueError("请检查同行人数、住宿人数和房间数")
        if self.inbound and not self.returning:
            raise ValueError("已填返程，请启用返程规划")
        for value in (self.latest, self.back_by):
            if value:
                datetime.fromisoformat(value)
        return self
