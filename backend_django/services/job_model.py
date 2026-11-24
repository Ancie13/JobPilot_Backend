from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, HttpUrl


class Job(BaseModel):
    model_config = ConfigDict(extra="ignore")

    source: str
    source_id: str
    title: str
    company: str | None = None
    location: str | None = None
    url: HttpUrl
    description: str = ""
    published_at: datetime | None = None
    remote: bool | None = None
    employment_type: str | list[str] | None = None
    tags: list[str] = Field(default_factory=list)
    salary_text: str | None = None

