from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Optional


@dataclass
class Event:
    source: str                     # luma / kktix / accupass / fsc / conference
    source_id: str                  # id inside the source
    title: str
    url: str
    kind: str = "event"             # event = 有時間的活動；news = 公告/新聞
    start: Optional[datetime] = None  # timezone-aware
    end: Optional[datetime] = None
    location: str = ""
    city: str = ""
    country: str = ""               # ISO code, e.g. TW
    online: bool = False
    description: str = ""
    organizer: str = ""
    region: str = "tw"
    tags: List[str] = field(default_factory=list)
    trusted_category: bool = False  # 來源本身已分類為加密貨幣（例如 Luma crypto 分類）

    # filled by the filter step
    relevant: Optional[bool] = None
    categories: List[str] = field(default_factory=list)
    summary: str = ""
    reason: str = ""

    @property
    def uid(self) -> str:
        return "%s:%s" % (self.source, self.source_id)

    @property
    def dedupe_key(self) -> str:
        """Same title + same start date across sources = same event."""
        t = unicodedata.normalize("NFKC", self.title).lower()
        t = re.sub(r"[\W_]+", "", t)[:40]
        d = self.start.strftime("%Y%m%d") if self.start else "nodate"
        return "%s|%s" % (t, d)

    def text_for_matching(self) -> str:
        return " ".join([self.title, self.description, self.organizer, " ".join(self.tags)])
