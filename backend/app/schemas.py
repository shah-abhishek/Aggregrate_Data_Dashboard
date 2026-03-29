from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class DatasetSummary(BaseModel):
    name: str
    title: str | None = None
    organization: str | None = None
    resource_count: int = 0


class DatasetListResponse(BaseModel):
    count: int
    start: int
    rows: int
    datasets: list[DatasetSummary]


class ResourceInfo(BaseModel):
    id: str | None = None
    name: str | None = None
    format: str | None = None
    url: str | None = None


class DatasetDetailResponse(BaseModel):
    name: str | None = None
    title: str | None = None
    notes: str | None = None
    organization: str | None = None
    resources: list[ResourceInfo]


class StartDownloadRequest(BaseModel):
    overwrite: bool = False
    only_formats: list[str] = Field(default_factory=lambda: ["csv"])


class StartDownloadResponse(BaseModel):
    job_id: str
    status: str


class JobStatusResponse(BaseModel):
    id: str
    dataset_id: str
    status: str
    created_at: datetime
    updated_at: datetime
    progress_bytes: int
    progress_total: int | None = None
    manifest_counts: dict[str, int]
    error: str | None = None


class AddSourceLinksRequest(BaseModel):
    links: list[str] = Field(default_factory=list)
    activate: bool = True
