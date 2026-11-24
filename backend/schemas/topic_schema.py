from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel

from schemas.mastery_schema import TopicVariant


class AliasInfo(BaseModel):
    alias_id: int
    alias_label: str
    alias_key: str
    source: str
    note: Optional[str] = None
    created_at: datetime


class TopicInfo(BaseModel):
    topic_id: str
    canonical_topic: str
    normalized_key: str
    original_topic_labels: List[TopicVariant]   # every wording seen in this user's evidence
    aliases: List[AliasInfo]                    # explicit merges into this topic (audit trail)
    merged_into: Optional[str] = None           # topic_id this topic was merged into, if any
    created_at: datetime


class TopicListResponse(BaseModel):
    topics: List[TopicInfo]
