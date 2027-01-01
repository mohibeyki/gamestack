from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .igdb import parse_igdb_ref


class ColumnCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class ColumnUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class ColumnReorder(BaseModel):
    column_ids: list[int]


class CardMove(BaseModel):
    target_column_id: int
    before_card_id: int | None = None
    today: date | None = None
    stamp_finish: bool = True


class CardsMove(BaseModel):
    card_ids: list[int] = Field(min_length=1, max_length=500)
    target_column_id: int
    today: date | None = None
    stamp_finish: bool = True


class CardsDelete(BaseModel):
    card_ids: list[int] = Field(min_length=1, max_length=500)


class CardsClearFinishDate(BaseModel):
    card_ids: list[int] = Field(min_length=1, max_length=500)


class CardsHide(BaseModel):
    card_ids: list[int] = Field(min_length=1, max_length=500)
    hidden: bool


class UpNextUpdate(BaseModel):
    card_ids: list[int]


class CardUpdate(BaseModel):
    notes: str | None = Field(default=None, max_length=20000)
    user_rating: int | None = Field(default=None, ge=1, le=5)
    finish_date: date | None = None
    target: Literal["beat", "complete", "endless"] | None = None
    target_price_cents: int | None = Field(default=None, ge=1, le=100_000_000)
    hidden: bool = False


class AddIGDBGame(BaseModel):
    igdb_id: int = Field(gt=0)
    column_id: int | None = None
    restore: bool = False


class ManualMatch(BaseModel):
    igdb_id: int | None = Field(default=None, gt=0)
    igdb_ref: str | None = Field(default=None, max_length=300)

    @model_validator(mode="after")
    def _one_game(self):
        if (self.igdb_id is None) == (self.igdb_ref is None):
            raise ValueError("Send igdb_id or igdb_ref")
        if self.igdb_ref is not None:
            parse_igdb_ref(self.igdb_ref)
        return self

    @property
    def ref(self) -> int | str:
        return self.igdb_id if self.igdb_id is not None else parse_igdb_ref(self.igdb_ref or "")


class ItemClassification(BaseModel):
    app_type: str

    @field_validator("app_type")
    @classmethod
    def supported_type(cls, value: str) -> str:
        value = value.strip().lower()
        if value not in {"game", "dlc", "other"}:
            raise ValueError("app_type must be game, dlc, or other")
        return value


class SteamCredentials(BaseModel):
    model_config = ConfigDict(extra="forbid")

    steam_id: str | None = Field(default=None, max_length=32)

    @field_validator("steam_id")
    @classmethod
    def valid_steam_id(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return value
        value = value.strip()
        if not value.isdigit() or len(value) != 17:
            raise ValueError("SteamID64 must be a 17-digit number")
        return value


class SteamSettings(BaseModel):
    import_wishlist: bool | None = None


class PSNCredentials(BaseModel):
    npsso: str = Field(max_length=4000)


class NintendoLink(BaseModel):
    link: str = Field(max_length=4000)


class GOGCredentials(BaseModel):
    code: str = Field(max_length=4000)


class GoalsUpdate(BaseModel):
    goal_finished_per_year: int | None = Field(default=None, ge=1, le=1000, strict=True)
    goal_platinums_per_year: int | None = Field(default=None, ge=1, le=1000, strict=True)
