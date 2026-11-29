from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class ColumnCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class ColumnUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class ColumnReorder(BaseModel):
    column_ids: list[int]


class CardMove(BaseModel):
    target_column_id: int
    before_card_id: int | None = None


class CardsMove(BaseModel):
    card_ids: list[int] = Field(min_length=1, max_length=500)
    target_column_id: int


class CardsDelete(BaseModel):
    card_ids: list[int] = Field(min_length=1, max_length=500)


class CardsHide(BaseModel):
    card_ids: list[int] = Field(min_length=1, max_length=500)
    hidden: bool


class CardUpdate(BaseModel):
    notes: str | None = Field(default=None, max_length=20000)
    user_rating: int | None = Field(default=None, ge=1, le=5)
    finish_date: date | None = None
    target: Literal["beat", "complete", "endless"] | None = None
    hidden: bool = False  # not nullable: send true to hide the game, false to bring it back


class AddIGDBGame(BaseModel):
    igdb_id: int = Field(gt=0)
    column_id: int | None = None


class ManualMatch(BaseModel):
    igdb_id: int = Field(gt=0)


class ItemClassification(BaseModel):
    app_type: str

    @field_validator("app_type")
    @classmethod
    def supported_type(cls, value: str) -> str:
        value = value.strip().lower()
        if value not in {"game", "dlc", "other"}:
            raise ValueError("app_type must be game, dlc, or other")
        return value


class IGDBCredentials(BaseModel):
    client_id: str | None = Field(default=None, max_length=200)
    client_secret: str | None = Field(default=None, max_length=500)


class SteamCredentials(BaseModel):
    api_key: str | None = Field(default=None, max_length=200)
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
    """Both goals are replaced; one that is missing or null clears that goal."""

    goal_finished_per_year: int | None = Field(default=None, ge=1, le=1000, strict=True)
    goal_platinums_per_year: int | None = Field(default=None, ge=1, le=1000, strict=True)
