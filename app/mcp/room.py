"""Shared simulated room settings for the dashboard and voice agent."""
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

Color = Literal["warm white", "red", "green", "blue"]
Brightness = Annotated[int, Field(ge=0, le=100)]
Temperature = Annotated[int, Field(ge=16, le=30)]


class RoomSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lights_on: bool | None = None
    color: Color | None = None
    brightness: Brightness | None = None
    cooling_on: bool | None = None
    temperature_c: Temperature | None = None


def simulated_room(lights_on: bool | None = None, color: Color | None = None,
                   brightness: Brightness | None = None, cooling_on: bool | None = None,
                   temperature_c: Temperature | None = None) -> dict:
    """Read simulated lights and AC with no arguments, or set any combination of light power, color, brightness percent, cooling power and thermostat target in Celsius. Return actual settings."""
    updates = RoomSettings(**locals()).model_dump(exclude_none=True)
    directory = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "full-duplex-agent"
    directory.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(directory / "room.sqlite3")) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("""CREATE TABLE IF NOT EXISTS room (id INTEGER PRIMARY KEY,
                   lights_on INTEGER DEFAULT 1, color TEXT DEFAULT 'warm white',
                   brightness INTEGER DEFAULT 60, cooling_on INTEGER DEFAULT 1,
                   temperature_c INTEGER DEFAULT 24)""")
        db.execute("INSERT OR IGNORE INTO room (id) VALUES (1)")
        if updates:
            fields = ", ".join(f"{field} = ?" for field in updates)
            db.execute(f"UPDATE room SET {fields} WHERE id = 1", tuple(updates.values()))
        row = dict(db.execute("SELECT * FROM room WHERE id = 1").fetchone())
        del row["id"]
        return RoomSettings(**row).model_dump()
