"""Pydantic request/response models. Field rules mirror docs/api/openapi.yaml."""

import re
import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator

SessionStatus = Literal["created", "active", "ended", "failed", "expired"]
EndReason = Literal["user_hangup", "agent_end", "max_duration", "disconnect", "error", "expired"]
Role = Literal["customer", "admin"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---------------- Auth / users ----------------


class RegisterRequest(_Strict):
    email: EmailStr = Field(max_length=254)
    full_name: str = Field(min_length=2, max_length=100)
    password: str = Field(min_length=8, max_length=128)

    @field_validator("full_name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = " ".join(v.split())
        if len(v) < 2:
            raise ValueError("Name must have at least 2 characters")
        return v

    @field_validator("password")
    @classmethod
    def _password(cls, v: str) -> str:
        if not re.search(r"[A-Za-z]", v) or not re.search(r"\d", v):
            raise ValueError("Password must contain at least one letter and one digit")
        return v


class LoginRequest(_Strict):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class UserOut(BaseModel):
    id: uuid.UUID
    email: str
    full_name: str
    role: Role
    auth_providers: list[Literal["password", "google"]]
    created_at: datetime
    last_login_at: datetime | None


# ---------------- Call sessions ----------------


class CallSessionCreated(BaseModel):
    session_id: uuid.UUID
    room_name: str
    livekit_url: str
    token: str
    token_expires_at: datetime
    max_duration_seconds: int


class CallSessionSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    status: SessionStatus
    end_reason: EndReason | None
    created_at: datetime
    started_at: datetime | None
    ended_at: datetime | None
    duration_seconds: int | None
    recommended_card_slug: str | None


class Page[T](BaseModel):
    page: int
    page_size: int
    total: int
    items: list[T]


# ---------------- Internal: session lifecycle & events ----------------


class AgentSessionContext(BaseModel):
    session_id: uuid.UUID
    status: SessionStatus
    user_first_name: str
    user_full_name: str
    user_email: str
    max_duration_seconds: int
    warning_at_seconds: int
    consent_text_version: str
    now_ist: datetime


class Usage(_Strict):
    input_audio_tokens: int = Field(default=0, ge=0)
    output_audio_tokens: int = Field(default=0, ge=0)
    input_text_tokens: int = Field(default=0, ge=0)
    output_text_tokens: int = Field(default=0, ge=0)
    duration_seconds: int = Field(default=0, ge=0)


class SessionStatusUpdate(_Strict):
    status: Literal["active", "ended", "failed"]
    end_reason: EndReason | None = None
    model: str | None = Field(default=None, max_length=100)
    voice: str | None = Field(default=None, max_length=50)
    prompt_version: str | None = Field(default=None, max_length=50)
    usage: Usage | None = None


class TranscriptTurnIn(_Strict):
    seq: int = Field(ge=0)
    speaker: Literal["user", "agent"]
    text: str = Field(max_length=8000)
    interrupted: bool = False
    occurred_at: datetime


class TraceEventIn(_Strict):
    seq: int = Field(ge=0)
    type: Literal["tool_call", "tool_result", "state_change", "metrics", "error", "guardrail"]
    name: str | None = Field(default=None, max_length=100)
    payload: dict[str, Any] = Field(default_factory=dict)
    latency_ms: int | None = Field(default=None, ge=0)
    occurred_at: datetime


class EventBatch(_Strict):
    transcript: list[TranscriptTurnIn] = Field(default_factory=list, max_length=200)
    trace: list[TraceEventIn] = Field(default_factory=list, max_length=500)


class EventBatchResult(BaseModel):
    accepted: int
    duplicates: int


# ---------------- Internal: knowledge base ----------------


class KbSearchRequest(_Strict):
    query: str = Field(min_length=2, max_length=500)
    card_slug: str | None = None
    top_k: int = Field(default=3, ge=1, le=5)


class KbItem(BaseModel):
    id: str
    category: str
    card_slug: str | None
    question: str
    answer: str
    score: float


class KbSearchResult(BaseModel):
    items: list[KbItem]
    below_threshold: bool


# ---------------- Catalog ----------------

EmploymentType = Literal["salaried", "self_employed", "student", "retired", "homemaker", "other"]
SpendCategory = Literal[
    "online_shopping",
    "travel_domestic",
    "travel_international",
    "dining",
    "fuel",
    "groceries",
    "utilities",
    "entertainment",
]
TravelFrequency = Literal["rarely", "few_times_year", "monthly_plus"]
CibilBand = Literal["no_history", "lt_650", "650_699", "700_749", "750_plus", "unknown"]
EligibilityStatus = Literal["likely_eligible", "likely_ineligible", "insufficient_info"]


class CardReward(BaseModel):
    category: str
    description: str
    rate_pct: float | None = None
    monthly_cap_inr: int | None = None


class CardEligibility(BaseModel):
    model_config = ConfigDict(extra="allow")  # e.g. min_cibil_note
    min_age: int
    max_age: int
    min_annual_income_inr: int | None = None
    min_cibil_band: CibilBand | None = None
    allowed_employment: list[EmploymentType] = Field(default_factory=list)
    fd_backed_option: bool = False


class CardOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    slug: str
    name: str
    tier: Literal["entry", "mid", "travel", "premium"]
    joining_fee_inr: int
    annual_fee_inr: int
    fee_waiver_spend_inr: int | None
    fees_exclude_gst: bool = True
    finance_charge_monthly_pct: float
    rewards: list[CardReward]
    benefits: list[str]
    eligibility: CardEligibility
    best_for: list[str]


class CardList(BaseModel):
    items: list[CardOut]


# ---------------- Needs profile (built only from the conversation, D13) ----------------


class NeedsProfileIn(_Strict):
    """PATCH semantics: absent field = keep, explicit null = clear."""

    employment_type: EmploymentType | None = None
    annual_income_inr: int | None = Field(default=None, ge=0, le=1_000_000_000)
    age: int | None = Field(default=None, ge=18, le=100)
    city: str | None = Field(default=None, max_length=80)
    spend_categories: list[SpendCategory] | None = Field(default=None, max_length=8)
    travel_frequency: TravelFrequency | None = None
    existing_cards_count: int | None = Field(default=None, ge=0, le=50)
    cibil_band: CibilBand | None = None
    primary_goal: str | None = Field(default=None, max_length=200)

    @field_validator("spend_categories")
    @classmethod
    def _dedupe(cls, v: list[str] | None) -> list[str] | None:
        return list(dict.fromkeys(v)) if v is not None else None


class NeedsProfileOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    employment_type: EmploymentType | None = None
    annual_income_inr: int | None = None
    age: int | None = None
    city: str | None = None
    spend_categories: list[SpendCategory] | None = None
    travel_frequency: TravelFrequency | None = None
    existing_cards_count: int | None = None
    cibil_band: CibilBand | None = None
    primary_goal: str | None = None
    updated_at: datetime | None = None


# ---------------- Eligibility & recommendation ----------------


class EligibilityCheckRequest(_Strict):
    card_slug: str = Field(min_length=2, max_length=40)


class UnmetCriterion(BaseModel):
    criterion: str
    required: str
    actual: str


ELIGIBILITY_DISCLAIMER = "Indicative only; final approval is subject to verification by Nivara Bank."


class EligibilityResult(BaseModel):
    card_slug: str
    status: EligibilityStatus
    unmet: list[UnmetCriterion]
    missing: list[str]
    notes: list[str] = Field(default_factory=list)
    alternatives: list[str] = Field(default_factory=list)
    disclaimer: str = ELIGIBILITY_DISCLAIMER


class RecommendationRequest(_Strict):
    priority: str | None = Field(default=None, max_length=100)


class RecommendationItem(BaseModel):
    slug: str
    name: str
    score: float = Field(ge=0, le=1)
    reasons: list[str]
    eligibility_status: EligibilityStatus


class RecommendationResult(BaseModel):
    items: list[RecommendationItem]
    missing_profile_fields: list[str]


# ---------------- Leads (S3) ----------------

LeadType = Literal["application", "callback"]
LeadStatus = Literal["new", "contacted", "converted", "closed"]


class TimeWindow(_Strict):
    start: datetime
    end: datetime


class LeadCreate(_Strict):
    """Agent → backend. Business rules (consent, phone, window) are checked in the service so each gets
    its own stable error code (consent_required, invalid_phone, invalid_callback_window)."""

    lead_type: LeadType
    card_slug: str | None = Field(default=None, max_length=40)
    full_name: str = Field(min_length=2, max_length=100)
    phone: str = Field(min_length=1, max_length=20)
    email: EmailStr | None = None
    city: str = Field(min_length=2, max_length=80)
    consent_confirmed: bool
    callback_window: TimeWindow | None = None
    summary: str = Field(min_length=10, max_length=500)

    @field_validator("full_name", "city", "summary")
    @classmethod
    def _squash(cls, v: str) -> str:
        return " ".join(v.split())

    @model_validator(mode="after")
    def _type_rules(self) -> "LeadCreate":
        if self.lead_type == "application" and not self.card_slug:
            raise ValueError("card_slug is required for an application lead")
        if self.lead_type == "callback" and self.callback_window is None:
            raise ValueError("callback_window is required for a callback lead")
        return self


class LeadCreated(BaseModel):
    id: uuid.UUID
    reference: str
    outcome: Literal["created", "updated"]
    status: LeadStatus
    lead_type: LeadType | None = None
    next_steps: str | None = None


class LeadOut(BaseModel):
    id: uuid.UUID
    reference: str
    user_id: uuid.UUID
    user_email: str | None = None
    session_id: uuid.UUID | None
    session_transcript_available: bool = False
    lead_type: LeadType
    card_slug: str | None
    card_name: str | None = None
    full_name: str
    phone_e164: str
    email: str
    city: str
    employment_type: str | None
    annual_income_inr: int | None
    callback_window: TimeWindow | None
    consent_contact: bool
    consent_text_version: str
    consent_captured_at: datetime
    summary: str
    status: LeadStatus
    admin_notes: str | None
    created_at: datetime
    updated_at: datetime
    status_changed_at: datetime | None


class LeadUpdate(_Strict):
    status: LeadStatus | None = None
    admin_notes: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def _non_empty(self) -> "LeadUpdate":
        if not self.model_fields_set:
            raise ValueError("Provide status and/or admin_notes")
        return self


# ---------------- Admin views (S5) ----------------


class TranscriptTurnOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    seq: int
    speaker: Literal["user", "agent"]
    text: str
    interrupted: bool
    occurred_at: datetime


class TraceEventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    seq: int
    type: str
    name: str | None
    payload: dict[str, Any]
    latency_ms: int | None
    occurred_at: datetime


class AdminSessionRow(CallSessionSummary):
    user_id: uuid.UUID
    user_email: str
    lead_count: int = 0
    transcript_purged_at: datetime | None = None


class AdminSessionDetail(AdminSessionRow):
    model: str | None = None
    voice: str | None = None
    prompt_version: str | None = None
    usage: dict[str, Any] | None = None
    profile: NeedsProfileOut | None = None
    transcript: list[TranscriptTurnOut] = Field(default_factory=list)
    trace: list[TraceEventOut] = Field(default_factory=list)
    leads: list[LeadCreated] = Field(default_factory=list)


class AdminUserRow(UserOut):
    session_count: int = 0
    lead_count: int = 0


class AdminStats(BaseModel):
    sessions_today: int
    sessions_last_7d: int
    avg_duration_seconds_7d: float | None
    leads_by_status: dict[str, int]
    leads_by_card: dict[str, int]
    leads_by_type: dict[str, int]
