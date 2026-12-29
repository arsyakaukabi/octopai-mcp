"""What the tools return."""

from pydantic import BaseModel, Field


class Asset(BaseModel):
    asset_key: str
    name: str
    full_path: str
    kind: str
    tool: str | None
    connection: str | None


class SearchResult(BaseModel):
    assets: list[Asset]
    has_more: bool
    cursor: str | None = Field(description="Pass this back to get the next page.")
    note: str | None = None


class AssetDetails(Asset):
    data_type: str | None
    direct_inputs: int | None
    direct_outputs: int | None
    is_faked: bool | None = Field(description="Octopai's own flag. Details of such assets may be incomplete.")
    updated: str | None
    details_found: bool = Field(description="False: the fields below could not be looked up, so null means unknown.")
    description: str | None = None
    calculation_description: str | None = None
    expression: str | None = None
    owner: str | None = None
    steward: str | None = None
    status: str | None = Field(None, description="Null when no status was set.")
    note: str | None = None


class Node(BaseModel):
    id: int
    asset_key: str
    full_path: str
    kind: str
    tool: str | None
    hops: int


class Truncation(BaseModel):
    truncated: bool
    truncation_reasons: list[str]
    note: str | None = None


class Lineage(Truncation):
    nodes: list[Node] = Field(description="Node 1 is the requested asset.")
    edges: list[tuple[int, int]] = Field(description="[from, to] node IDs, in the direction data flows.")


class Group(BaseModel):
    kind: str
    tool: str | None
    count: int


class AffectedAsset(BaseModel):
    asset_key: str
    full_path: str
    kind: str
    hops: int


class AffectedReport(BaseModel):
    asset_key: str
    report: str
    hops: int
    path: list[str] = Field(description="Shortest path from the changed asset to the report.")


class Impact(Truncation):
    affected_count: int = Field(description="A minimum when truncated is true.")
    affected_by_kind: list[Group]
    report_count: int
    reports: list[AffectedReport]
    other_assets: list[AffectedAsset] = Field(description="Affected assets that are not reports, nearest first.")
    omitted_from_lists: int


class Source(BaseModel):
    asset_key: str
    full_path: str
    kind: str
    tool: str | None
    hops: int
    has_unseen_inputs: bool = Field(description="True: it has more inputs that are not in this result.")
    path: list[str] = Field(description="Shortest path from this source to the requested asset.")


class Sources(Truncation):
    upstream_count: int
    source_count: int
    sources: list[Source]
    omitted_from_lists: int


class Connection(BaseModel):
    id: str
    name: str | None
    tool: str | None
    type: str | None


class Connections(BaseModel):
    connections: list[Connection]
