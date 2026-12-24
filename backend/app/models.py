"""Domain model.

Shape is driven by what was measured in the live GHL account (see DECISIONS.md):

* A conversation timeline interleaves MESSAGES and CALLS as sibling event types.
  Measured: GHL's Conversations shows inbound call records with audio playback in
  the same thread as SMS. Calls are not a separate feature bolted on later.
* Opportunities sit in exactly one stage of exactly one pipeline.
  Measured pipeline: "Dream Team Roofing AHS", 5 stages, home-warranty shaped.
"""
import enum
from datetime import UTC, date, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    false,
    func,
    true,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

# JSONB on Postgres (indexable, the reason custom fields are JSON at all);
# plain JSON on SQLite so the dev bootstrap still works.
JSONType = JSON().with_variant(JSONB, "postgresql")

# The same, for a NULLABLE json column: `None` is SQL NULL, not the JSON value `null`.
#
# SQLAlchemy's default is the opposite, and it is a trap worth naming. Assigning None to a
# plain JSON column serialises it — the row ends up holding `null` the JSON scalar — so
# `WHERE col IS NOT NULL` is TRUE for every row ever written, and a partial index or a
# "has anyone used this?" count silently answers "all of them". Caught on production the
# day after `ai_call` shipped: 71 rows claimed an AI record and none of them had one.
#
# Use this for any nullable JSON column where "absent" is a real, queryable state.
NullableJSONType = JSON(none_as_null=True).with_variant(
    JSONB(none_as_null=True), "postgresql")

from .db import Base  # noqa: E402  (must follow JSONType: the models below use it)


def utcnow():
    return datetime.now(UTC)


class Role(str, enum.Enum):
    ADMIN = "ADMIN"
    DISPATCHER = "DISPATCHER"
    TECH = "TECH"


class EventType(str, enum.Enum):
    """Thread timeline entry types.

    Measured from GHL's "Filter messages" dropdown (captures/conversations/menus.json),
    which proves the thread is a mixed ACTIVITY timeline, not a message log:
    appointments, opportunity changes and invoices render inline beside SMS and calls.

    GHL groups these as Conversations vs Activities - see IS_ACTIVITY below.
    Types we do not implement in v1 (WhatsApp, AI Action Logs, SLA) are listed so the
    filter UI matches what was measured, rather than quietly showing a shorter menu.
    """
    SMS = "SMS"
    EMAIL = "EMAIL"
    CALL = "CALL"
    NOTE = "NOTE"
    INTERNAL_COMMENT = "INTERNAL_COMMENT"
    WHATSAPP = "WHATSAPP"
    CONTACT = "CONTACT"
    APPOINTMENT = "APPOINTMENT"
    OPPORTUNITY = "OPPORTUNITY"
    PAYMENT = "PAYMENT"
    INVOICE = "INVOICE"


# "Conversations" vs "Activities" split, per the measured filter menu.
CONVERSATION_TYPES = {EventType.SMS, EventType.EMAIL, EventType.CALL,
                      EventType.WHATSAPP, EventType.INTERNAL_COMMENT}
ACTIVITY_TYPES = {EventType.CONTACT, EventType.APPOINTMENT,
                  EventType.OPPORTUNITY, EventType.PAYMENT, EventType.INVOICE}


class Direction(str, enum.Enum):
    INBOUND = "INBOUND"
    OUTBOUND = "OUTBOUND"


class DeliveryStatus(str, enum.Enum):
    """What happened to an outbound message. The owner's question is "did the text
    arrive or not", so these have to stay distinguishable all the way to the screen.

    The live ladder, driven by the BulkVS delivery receipt owen-main relays:

        QUEUED -> SENT -> DELIVERED
                       -> FAILED

    and two states that are not on it:

      * REFUSED — it never left, on purpose, and we know why: SMS is dark pending
        10DLC approval, the destination is not allowlisted, the contact opted out.
        Deliberately NOT folded into FAILED: nothing is broken, and a refusal will
        not fix itself on a retry the way a failure might.
      * LOGGED_ONLY — recorded by `LoggingTransport` and never transmitted. Kept
        distinct and visible so a stubbed message and a real one can never look the
        same in the same thread.

    PENDING predates all of this and is left in place; nothing writes it.
    """
    PENDING = "PENDING"
    # Accepted by owen-main and queued for the carrier. Not yet sent.
    QUEUED = "QUEUED"
    SENT = "SENT"
    DELIVERED = "DELIVERED"
    FAILED = "FAILED"
    # Refused before it left, with a reason in `delivery_detail`.
    REFUSED = "REFUSED"
    # Outbound while only LoggingTransport is wired: recorded, never transmitted.
    LOGGED_ONLY = "LOGGED_ONLY"


# The delivery ladder is FORWARD-ONLY. Carriers re-deliver receipts and deliver them
# out of order, so a late "sent" must never walk a message back from "delivered".
# Mirrors owen-main's `services/sms.OUTBOUND_STATUS_RANK`, which applies the same
# rule to its own copy of the row — two systems ranking the same ladder differently
# would disagree about what a message's final state was.
DELIVERY_RANK = {
    DeliveryStatus.QUEUED: 1,
    DeliveryStatus.SENT: 2,
    DeliveryStatus.DELIVERED: 3,
    DeliveryStatus.FAILED: 3,
}


def advance_delivery(current: "DeliveryStatus | None",
                     new: "DeliveryStatus") -> "DeliveryStatus | None":
    """The status a row should hold after seeing `new`. Keeps `current` unless
    `new` ranks strictly higher, so DELIVERED and FAILED are terminal.

    A status off the ladder (LOGGED_ONLY, REFUSED, PENDING) ranks 0, so a receipt
    can still advance one — that matters: a row written REFUSED by a transport that
    was wrong about the far side should be correctable by the truth from the
    carrier. What cannot happen is a downgrade.
    """
    if DELIVERY_RANK.get(new, 0) > DELIVERY_RANK.get(current, 0):
        return new
    return current


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(120))
    # scrypt$n$r$p$<salt_b64>$<hash_b64> — see app.auth. Empty means "no password
    # set", which must never verify: the seeded users start this way.
    password_hash: Mapped[str] = mapped_column(String(255), default="")
    role: Mapped[Role] = mapped_column(Enum(Role), default=Role.ADMIN)

    # Bumping this invalidates every outstanding JWT for the user, so a password
    # change or a role change takes effect immediately rather than after the
    # 15-minute access-token lifetime.
    token_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # Departing staff are deactivated, not deleted: users.id is referenced by
    # contacts.owner_id, opportunities.owner_id, appointments.assigned_user_id and
    # calendars.user_id, none of which cascade.
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    # GoHighLevel's "Only assigned data" (2026-09-15). On: the user sees only their own
    # jobs and what hangs off them — see app/assigned_access.py. The API turns it on for
    # a user CREATED as a TECH; every user that existed before the column is false,
    # which is exactly their access before it. Ignored for an ADMIN, who always sees all.
    only_assigned_data: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false())
    # My Staff (2026-09-15). Shown in the staff table; stored as `store_phone` stores a
    # contact's. NULL = none recorded.
    phone: Mapped[str | None] = mapped_column(String(40))
    # Set when an ADMIN creates the user or resets their password: until they choose
    # their own, the API answers nothing but "change your password" (auth.require_auth).
    must_change_password: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false())

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ApiToken(Base):
    """A long-lived personal access token, used by the `ghl` CLI.

    The browser uses short-lived JWTs in httpOnly cookies (DECISIONS.md); a CLI
    cannot hold a cookie session, so it authenticates with one of these instead.

    `token_hash` is a plain sha256 of the secret, deliberately NOT a slow KDF: the
    token is 256 bits of `secrets.token_urlsafe`, so it is not dictionary-attackable
    and a KDF would only add latency to every single request.
    """
    __tablename__ = "api_tokens"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    # First few characters of the secret, for display only. Never used to
    # authenticate — it exists so a token can be identified in a list.
    prefix: Mapped[str] = mapped_column(String(24), index=True)
    # Space-separated. Empty = whatever the owner's role allows. Non-empty is a
    # strict narrowing, so a scoped token can never exceed its user's role. The
    # telephony project's ingest token carries exactly "events:write".
    scopes: Mapped[str] = mapped_column(String(255), default="", server_default="")

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    user: Mapped["User"] = relationship()


class Contact(Base):
    __tablename__ = "contacts"
    id: Mapped[int] = mapped_column(primary_key=True)
    first_name: Mapped[str] = mapped_column(String(120), default="")
    last_name: Mapped[str] = mapped_column(String(120), default="")
    email: Mapped[str | None] = mapped_column(String(255), index=True)
    phone: Mapped[str | None] = mapped_column(String(40), index=True)
    business_name: Mapped[str | None] = mapped_column(String(200))
    source: Mapped[str | None] = mapped_column(String(120))

    # Where the roof is. Added 2026-09-11 for the Workiz import, which is the first
    # thing that ever had an address to put anywhere: 856 real client records, every
    # one of them carrying one, and a roofing CRM that cannot say where the job is
    # is missing the field the work is organised around.
    #
    # Four columns rather than one blob because the two exports disagree about the
    # shape: `workiz_jobs.csv` already has City / State / Zip code as separate
    # columns, while `workiz_clients.csv` has a single combined string. Splitting is
    # the only way those two can agree on one record, and a city column is what
    # makes "everything in Palmetto this week" answerable later.
    #
    # All four are NULLABLE and nothing backfills them. Production holds real
    # contacts (CLAUDE.md) which simply have no address, and that is not an error —
    # exactly the stance `phone` takes. Anything the importer cannot confidently
    # split goes into `address_street` whole rather than being dropped.
    address_street: Mapped[str | None] = mapped_column(String(255))
    address_city: Mapped[str | None] = mapped_column(String(120))
    address_state: Mapped[str | None] = mapped_column(String(80))
    address_postal_code: Mapped[str | None] = mapped_column(String(20))

    # Fields the measured Contact Details panel renders (captures/conversations):
    # Owner, Followers, Tags, First/Last name, Email, Phone, Date of birth,
    # Contact source, Contact type (default "Lead"), DND, "Created by:".
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    date_of_birth: Mapped[str | None] = mapped_column(String(40))
    contact_type: Mapped[str] = mapped_column(String(40), default="Lead")
    dnd: Mapped[bool] = mapped_column(Boolean, default=False)
    created_by: Mapped[str | None] = mapped_column(String(80))
    # GHL custom fields are user-defined per location; JSON keeps them without
    # a migration per field. Becomes JSONB on Postgres.
    custom_fields: Mapped[dict] = mapped_column(JSONType, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    tags: Mapped[list["ContactTag"]] = relationship(
        back_populates="contact", cascade="all, delete-orphan")
    opportunities: Mapped[list["Opportunity"]] = relationship(back_populates="contact")
    # No cascade, for the same reason opportunities have none: DELETE
    # /api/contacts detaches both and deletes neither. The relationship exists so
    # the detail payload can NAME the appointments the delete would sever —
    # `appointments.contact_id` is a real foreign key, and a contact that still
    # holds one cannot be deleted at all (see `delete_contact`).
    appointments: Mapped[list["Appointment"]] = relationship(
        back_populates="contact", order_by="Appointment.starts_at")
    owner: Mapped["User | None"] = relationship()

    @property
    def name(self) -> str:
        return (self.first_name + " " + self.last_name).strip()


class Tag(Base):
    __tablename__ = "tags"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    color: Mapped[str] = mapped_column(String(20), default="#eeeeee")


class ContactTag(Base):
    __tablename__ = "contact_tags"
    id: Mapped[int] = mapped_column(primary_key=True)
    contact_id: Mapped[int] = mapped_column(ForeignKey("contacts.id"), index=True)
    tag_id: Mapped[int] = mapped_column(ForeignKey("tags.id"), index=True)
    contact: Mapped[Contact] = relationship(back_populates="tags")
    tag: Mapped[Tag] = relationship()


class Pipeline(Base):
    __tablename__ = "pipelines"
    # The three display modes GoHighLevel's "Set pipeline display colors" offers.
    COLOR_NONE = "none"
    COLOR_DOT = "dot"
    COLOR_TINT = "tint"
    COLOR_MODES = (COLOR_NONE, COLOR_DOT, COLOR_TINT)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(160))
    position: Mapped[int] = mapped_column(Integer, default=0)
    # --- the pipeline modal (2026-09-13) --------------------------------------
    # How the board draws a stage's colour in its column header. "none" is what
    # every pipeline did before this column existed, and is its server default.
    color_mode: Mapped[str] = mapped_column(String(20), default=COLOR_NONE,
                                            server_default=COLOR_NONE)
    # Off: a deal's probability is its stage's. On: each deal carries its own
    # (`Opportunity.probability`). Only the Forecast reads it.
    use_opportunity_probability: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false())
    # NULL for every pipeline that predates the column: nothing recorded when it
    # was last changed, and the list says "—" rather than inventing a date.
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    stages: Mapped[list["Stage"]] = relationship(
        back_populates="pipeline", cascade="all, delete-orphan",
        order_by="Stage.position")


class Stage(Base):
    __tablename__ = "stages"
    id: Mapped[int] = mapped_column(primary_key=True)
    pipeline_id: Mapped[int] = mapped_column(ForeignKey("pipelines.id"), index=True)
    name: Mapped[str] = mapped_column(String(160))
    position: Mapped[int] = mapped_column(Integer, default=0)
    # --- the pipeline modal (2026-09-13) --------------------------------------
    # "#RRGGBB", or NULL for a stage created before stages had colours. Only drawn
    # when the pipeline's `color_mode` is dot or tint.
    color: Mapped[str | None] = mapped_column(String(20))
    # 0-100, or NULL = "no probability set", which the Forecast weights at the
    # pipeline's conversion rate exactly as it did before this column existed.
    probability: Mapped[int | None] = mapped_column(Integer)
    # GoHighLevel's "Show in reports": the funnel icon and the pie icon, two
    # independent switches. A hidden stage still holds its deals and still shows
    # on the board; it only drops out of that report.
    show_in_funnel: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=true())
    show_in_pie: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=true())
    pipeline: Mapped[Pipeline] = relationship(back_populates="stages")


class PipelinePermission(Base):
    """Who may access a pipeline — GoHighLevel's "Manage permissions".

    One row per (pipeline, user) that is ALLOWED. A pipeline with NO rows is open
    to everyone, which is what every pipeline was before this table existed. An
    ADMIN always has access whatever the rows say. This decides whether a user
    can SEE the pipeline and its deals at all; their role still decides what they
    may do with them. Enforced in `app/pipeline_access.py`.
    """
    __tablename__ = "pipeline_permissions"
    __table_args__ = (UniqueConstraint("pipeline_id", "user_id",
                                       name="uq_pipeline_permission"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    pipeline_id: Mapped[int] = mapped_column(ForeignKey("pipelines.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)


class Opportunity(Base):
    __tablename__ = "opportunities"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(255))
    contact_id: Mapped[int | None] = mapped_column(ForeignKey("contacts.id"), index=True)
    pipeline_id: Mapped[int] = mapped_column(ForeignKey("pipelines.id"), index=True)
    stage_id: Mapped[int] = mapped_column(ForeignKey("stages.id"), index=True)
    # Money as integer cents; never float.
    value_cents: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(40), default="open")
    position: Mapped[int] = mapped_column(Integer, default=0)

    # Fields measured on GHL's opportunity detail screen
    # (captures/opportunities/detail_modal.json).
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    business_name: Mapped[str | None] = mapped_column(String(200))
    source: Mapped[str | None] = mapped_column(String(120))
    expected_close_date: Mapped[str | None] = mapped_column(String(40))
    created_by: Mapped[str | None] = mapped_column(String(80))
    # 0-100, or NULL. Read by the Forecast ONLY when the pipeline has "Use
    # opportunity-level probability" switched on; otherwise the stage's applies.
    probability: Mapped[int | None] = mapped_column(Integer)
    # The address of the JOB — the property being worked on (2026-09-14). A customer
    # with six roofs is one contact and six cards, so the contact's address cannot
    # say which roof a card is. Typed like the contact's four columns. Null means
    # "none on the card"; nothing falls back to the contact's address at rest.
    address_street: Mapped[str | None] = mapped_column(String(255))
    address_city: Mapped[str | None] = mapped_column(String(120))
    address_state: Mapped[str | None] = mapped_column(String(80))
    address_postal_code: Mapped[str | None] = mapped_column(String(20))
    # Lead outcome (2026-09-16), CRM-only: why a card closed (lost / abandoned) without ever
    # being booked — one of app/lead_outcomes.OUTCOMES, with a note (required for "Other").
    # Three nullable columns ON the card rather than a table: one value per card, read with
    # the card by the board, the modal, bulk actions and every report, and never a history.
    # NULL for every card that existed before, and nothing backfills them.
    lead_outcome: Mapped[str | None] = mapped_column(String(40))
    lead_outcome_note: Mapped[str | None] = mapped_column(Text)
    lead_outcome_set_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # The live account already carries owen_* custom fields written by the
    # telephony project ("from OWEN"), with owen_call_id documented as the
    # join key. Keeping them as JSONB preserves that contract without a
    # migration per field. See DECISIONS.md.
    custom_fields: Mapped[dict] = mapped_column(JSONType, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    contact: Mapped[Contact | None] = relationship(back_populates="opportunities")
    stage: Mapped[Stage] = relationship()
    pipeline: Mapped[Pipeline] = relationship()
    owner: Mapped["User | None"] = relationship()


class SavedView(Base):
    """A named filter set for the Opportunities board. GHL calls these smart lists.

    OUR design — the `+ List` row and "Manage smart lists" were measured as labels
    only, and no saved-list screen was ever opened on the live account
    (DECISIONS.md, 2026-09-10).

    It holds exactly the filters the board actually has, and nothing speculative:
    a pipeline, the status filter and the search term. `pipeline_id` is nullable
    on purpose — a view that only says "Won, matching 'skylight'" applies to
    whichever pipeline is open, while one that names a pipeline switches to it.

    Views are shared, not per-user, because this is a four-person single-tenant
    CRM and "the list Owen made" is the useful thing. `created_by_id` records who
    made it; it is not an ownership check.

    The board's built-in "Open opportunities" is NOT a row here. It is the default
    state of the board and always available, so there is nothing to delete and no
    seed to keep in step.
    """
    __tablename__ = "saved_views"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    pipeline_id: Mapped[int | None] = mapped_column(ForeignKey("pipelines.id"))
    # Mirrors the board's own filter: open | won | lost | abandoned | all.
    status: Mapped[str] = mapped_column(String(20), default="open",
                                        server_default="open")
    q: Mapped[str] = mapped_column(String(200), default="", server_default="")
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow)

    pipeline: Mapped["Pipeline | None"] = relationship()


class Conversation(Base):
    __tablename__ = "conversations"
    id: Mapped[int] = mapped_column(primary_key=True)
    contact_id: Mapped[int] = mapped_column(ForeignKey("contacts.id"), index=True)
    last_event_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True)
    unread_count: Mapped[int] = mapped_column(Integer, default=0)
    starred: Mapped[bool] = mapped_column(Boolean, default=False)

    contact: Mapped[Contact] = relationship()
    events: Mapped[list["ConversationEvent"]] = relationship(
        back_populates="conversation", cascade="all, delete-orphan",
        order_by="ConversationEvent.occurred_at")


class ConversationEvent(Base):
    """One entry on a thread timeline. SMS, email, call and note are siblings."""
    __tablename__ = "conversation_events"
    # The global call/message search (GET /api/calls, /api/messages) filters on type
    # and orders by recency across every thread at once, which the per-conversation
    # indexes cannot serve.
    __table_args__ = (
        Index("ix_conversation_events_type_occurred", "type", "occurred_at"),
        # The idempotency guarantee for mirrored feeds, declared as a UNIQUE INDEX and
        # NOT as `unique=True` on the column.
        #
        # Both enforce the same thing on both backends, but they are different OBJECTS to
        # Alembic: `unique=True` on a column renders a UniqueConstraint, while the
        # migration adds a unique Index. Declaring one and creating the other makes
        # `uv run alembic check` — the drift gate CLAUDE.md documents — report a phantom
        # drop-and-recreate forever, and hands the next `--autogenerate` a spurious
        # constraint change inside some unrelated migration.
        #
        # The INDEX is the side that moved to match, because the migration ADDs this
        # column to an existing table: `ALTER TABLE ... ADD CONSTRAINT` needs batch mode
        # on SQLite, while a `CREATE UNIQUE INDEX` works unchanged on SQLite and Postgres
        # alike. `Job.dedupe_key` next door keeps `unique=True` and is right to — it is
        # created inside its CREATE TABLE, where a UniqueConstraint costs nothing.
        #
        # Named `uq_` rather than `ix_` deliberately: it is an index, but what a reader
        # needs to know first is that it makes the column unique.
        Index("uq_conversation_events_dedupe_key", "dedupe_key", unique=True),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(
        ForeignKey("conversations.id"), index=True)
    type: Mapped[EventType] = mapped_column(Enum(EventType))
    direction: Mapped[Direction] = mapped_column(Enum(Direction))
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True)

    body: Mapped[str | None] = mapped_column(Text)
    subject: Mapped[str | None] = mapped_column(String(255))

    # CALL only. Populated by the telephony project writing into this schema.
    duration_seconds: Mapped[int | None] = mapped_column(Integer)
    # Measured on GHL's Call report: calls are grouped "by status".
    # completed | no-answer | busy | voicemail | failed
    call_status: Mapped[str | None] = mapped_column(String(30))
    recording_url: Mapped[str | None] = mapped_column(String(500))
    transcript: Mapped[str | None] = mapped_column(Text)

    delivery_status: Mapped[DeliveryStatus | None] = mapped_column(Enum(DeliveryStatus))
    # Why a message is in the state it is in, as a sentence for a person: the
    # refusal owen-main gave, or the carrier's failure reason. Null when the status
    # speaks for itself. The status is what the UI branches on; this is what it
    # prints beside it, so an unanticipated reason still reaches the operator.
    delivery_detail: Mapped[str | None] = mapped_column(Text)
    # The far side's id for this message — owen-main's `message_id`. This is the
    # join key a delivery receipt arrives with, which is why it is indexed:
    # POST /api/events/delivery looks a row up by it on every receipt.
    #
    # NOT unique, and it must not become so: the BulkVS call path deliberately
    # sends the SAME provider_ref on all three lifecycle phases ("calls.id, on
    # EVERY phase — the join key must not depend on which event survived",
    # owen-main integrations/crm/events.py). Deduplicating on it would collapse
    # started/answered/ended into one row and break the live path.
    provider_ref: Mapped[str | None] = mapped_column(String(120), index=True)

    # --- mirrored feeds (2026-09-11) ------------------------------------------
    # An OPT-IN idempotency key. UNIQUE, so a feed that may deliver the same
    # object twice — a poll that re-reads its window, or a job retried after the
    # response to a successful POST was lost — lands on ONE row.
    #
    # Separate from `provider_ref` precisely because that column cannot carry
    # this meaning (see above). NULL for everything that does not opt in, which
    # is every row written before this column existed and every row the BulkVS
    # path writes today; Postgres and SQLite both allow many NULLs in a unique
    # index, so the constraint costs those rows nothing.
    #
    # The uniqueness lives in `__table_args__` as a unique Index, not here as
    # `unique=True` — see the note there for why the two are not interchangeable.
    dedupe_key: Mapped[str | None] = mapped_column(String(200))

    # WHICH system and WHICH line carried this event: "OpenPhone" / "+19417247244".
    # A thread can now hold events from two phone systems at once, and an operator
    # who cannot tell them apart cannot tell which number the customer knows them
    # by. NULL means "not recorded" and renders no chip — never a guess, because
    # every row that predates this column has no observed source.
    source_system: Mapped[str | None] = mapped_column(String(40))
    source_number: Mapped[str | None] = mapped_column(String(40))
    # The AI agent that wrote this event (2026-09-15), shown as "AI: <agent name>". NULL for
    # everything a person, an automation or a feed wrote. A plain integer, not a foreign
    # key: the column is ADDED to a live table, and an agent is archived, never deleted.
    ai_agent_id: Mapped[int | None] = mapped_column(Integer)
    # A call an AI agent ANSWERED, as reported by owen-main (2026-09-22, phase 1 of the
    # voice-agent amendment). `ai_agent_id` above cannot carry this: that column names a
    # CRM agent row, and the voice agent lives in owen-main with no row here until phase 2.
    #
    # One JSON column rather than five typed ones, for the same reason `custom_fields` is
    # JSON: the shape is owned by the feed, it will grow (a run id, a promotion to a CRM
    # agent), and each addition would otherwise be an ALTER on two live tables. Nothing in
    # the CRM queries inside it — it is read whole, by the thread and by the lead-capture
    # panel. Keys written today:
    #   agent    the agent's name as owen-main published it, e.g. "Roofing Receptionist"
    #   version  its version number, so a bad answer can be traced to a prompt
    #   outcome  how the conversation ended: end_call | transfer | default | failed
    #   captured what the agent recorded from the caller (name/address/intent/urgency/...)
    #   campaign the campaign that owns the number, for attribution on a lead made later
    ai_call: Mapped[dict | None] = mapped_column(NullableJSONType)

    conversation: Mapped[Conversation] = relationship(back_populates="events")


class Job(Base):
    """Durable queue. Postgres-backed, no Redis (DECISIONS.md).

    Claimed with SELECT ... FOR UPDATE SKIP LOCKED so multiple workers can drain
    it without double-running a job.
    """
    __tablename__ = "jobs"
    id: Mapped[int] = mapped_column(primary_key=True)
    type: Mapped[str] = mapped_column(String(80), index=True)
    payload: Mapped[dict] = mapped_column(JSONType, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=5)
    run_after: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True)
    last_error: Mapped[str | None] = mapped_column(Text)
    # Set once a job has run to completion, so a retry can never duplicate a send.
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    # Idempotency: one job per (type, key). Prevents a duplicate reminder when the
    # same appointment is saved twice.
    dedupe_key: Mapped[str | None] = mapped_column(String(200), unique=True)


class Calendar(Base):
    """A bookable calendar.

    Measured on GHL: the Calendars filter group lists per-user / per-resource
    calendars ("Luis Candialies's Personal Calendar", "Workiz Jobs (imported)").

    `pipeline_id` is OUR ADDITION — GHL has no pipeline filter on calendars.
    Requested deliberately so appointments can be filtered by the pipeline they
    belong to. Recorded as a deviation in DECISIONS.md.
    """
    __tablename__ = "calendars"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(160))
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    pipeline_id: Mapped[int | None] = mapped_column(ForeignKey("pipelines.id"))
    color: Mapped[str] = mapped_column(String(20), default="#004eeb")

    user: Mapped["User | None"] = relationship()
    pipeline: Mapped["Pipeline | None"] = relationship()


class Appointment(Base):
    __tablename__ = "appointments"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(255))
    calendar_id: Mapped[int | None] = mapped_column(ForeignKey("calendars.id"), index=True)
    contact_id: Mapped[int | None] = mapped_column(ForeignKey("contacts.id"), index=True)
    assigned_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(40), default="confirmed")
    notes: Mapped[str | None] = mapped_column(Text)
    # The deal this visit is for. NULLABLE and deliberately NOT cascaded: deleting
    # an opportunity detaches the booking and leaves it standing, exactly as
    # deleting a contact detaches its opportunities. A booked visit is a promise to
    # a customer and must survive a deal record being tidied up.
    opportunity_id: Mapped[int | None] = mapped_column(
        ForeignKey("opportunities.id"), index=True)
    # GoHighLevel's "Add description" (2026-09-13). Visible to every role, unlike
    # `notes`, which is the modal's STAFF-only "Internal notes".
    description: Mapped[str | None] = mapped_column(Text)
    # "Meeting location", stored as the RESOLVED text: "Calendar default" is the
    # contact's property address at the moment of booking, "Custom" is what was
    # typed. Resolved rather than referenced, so editing the contact's address
    # later does not move a visit that was already booked somewhere.
    location: Mapped[str | None] = mapped_column(Text)
    # The AI agent that booked, rescheduled or cancelled this visit last (2026-09-15).
    ai_agent_id: Mapped[int | None] = mapped_column(Integer)

    contact: Mapped[Contact | None] = relationship(back_populates="appointments")
    calendar: Mapped["Calendar | None"] = relationship()
    opportunity: Mapped["Opportunity | None"] = relationship()


class BlockedTime(Base):
    """GoHighLevel's "Blocked off time" (2026-09-13): a range on a calendar that is
    not an appointment — a crew day off, a supplier run.

    It is its own table rather than an appointment with `status = "blocked"`,
    because it has no contact, no reminders and no report tile. It never sends
    anything and enqueues no job. Booking an appointment over one is allowed, but
    only after the booker has been told and confirms.
    """
    __tablename__ = "blocked_times"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(255))
    calendar_id: Mapped[int] = mapped_column(ForeignKey("calendars.id"), index=True)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    notes: Mapped[str | None] = mapped_column(Text)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())

    calendar: Mapped["Calendar"] = relationship()


class CustomFieldDef(Base):
    """A job question the owner defines himself: "How many stories?", "Where is
    the leak located?", "What type of roof?".

    Three decisions are baked into the shape of this table, all the owner's:

    * **It describes, it does not store.** The answers stay in the existing
      `Opportunity.custom_fields` JSON blob, keyed by `key`. This table says a
      field exists, what type it is and what its options are; nothing here holds a
      customer's answer, so nothing here can destroy one.
    * **It attaches to OPPORTUNITIES, not contacts.** "How old is the roof" is a
      fact about this job — the same customer calling back next year gets their own
      answers. `entity` exists so contact-level fields could be added later without
      a second table; today it is always "opportunity" and nothing writes anything
      else.
    * **A definition can attach to SEVERAL pipelines** (`CustomFieldPipeline`), so
      "Roof type" is defined once and answers stay comparable across pipelines,
      while "AHS claim number" is attached to the warranty pipeline alone.

    There is deliberately **no `required` flag**. An inbound call at 2am must still
    become a deal; a required field would mean a missed lead.

    Deleting is ARCHIVING (`archived_at`). An archived field stops appearing on new
    deals, the answers already recorded survive in the blob and stay readable on the
    deals that hold them, and un-archiving brings it back.
    """
    __tablename__ = "custom_field_defs"

    # The five types the owner asked for, and PARAGRAPH (multi-line text) for the
    # call Checklist (2026-09-14). No multi-select: deliberately deferred.
    TEXT = "text"
    NUMBER = "number"
    DROPDOWN = "dropdown"
    DATE = "date"
    BOOLEAN = "boolean"
    PARAGRAPH = "paragraph"
    TYPES = (TEXT, NUMBER, DROPDOWN, DATE, BOOLEAN, PARAGRAPH)

    # What a yes/no question may show beside its tick (2026-09-14). The value shown
    # is the REAL record's, edited in place — never a copy kept in the answers.
    LINK_CONTACT_EMAIL = "contact_email"
    LINK_OPPORTUNITY_ADDRESS = "opportunity_address"
    LINKS = (LINK_CONTACT_EMAIL, LINK_OPPORTUNITY_ADDRESS)

    id: Mapped[int] = mapped_column(primary_key=True)
    # The key inside `Opportunity.custom_fields`. Derived from the label ONCE, at
    # creation, and then immutable: it is what every recorded answer is filed
    # under, so changing it would orphan every answer already given.
    key: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    label: Mapped[str] = mapped_column(String(160))
    field_type: Mapped[str] = mapped_column(String(20))
    # DROPDOWN only: the list of allowed answers, in the order they are offered.
    options: Mapped[list] = mapped_column(JSONType, default=list)
    entity: Mapped[str] = mapped_column(String(20), default="opportunity",
                                        server_default="opportunity")
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # Set = archived. Never deleted, because the answers are not ours to destroy.
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow)
    # The modal tab this field is drawn under (2026-09-13). NULL = no group, which
    # draws it under "Opportunity details". A field belongs to AT MOST one group;
    # deleting a group sets this back to NULL and touches no answer.
    group_id: Mapped[int | None] = mapped_column(
        ForeignKey("custom_field_groups.id"), index=True)
    # The call Checklist's per-question settings (2026-09-14). All three NULL on
    # every field that existed before, which is exactly "no setting".
    #   script        what the dispatcher says, drawn under the question. Any type.
    #   linked_field  BOOLEAN only: one of LINKS, shown and edited beside the tick.
    #   details_when  DROPDOWN only: the options that open a details box. Its answer
    #                 is stored beside the main one, under "<key>__details".
    script: Mapped[str | None] = mapped_column(Text)
    linked_field: Mapped[str | None] = mapped_column(String(40))
    details_when: Mapped[list | None] = mapped_column(JSONType)

    pipelines: Mapped[list["CustomFieldPipeline"]] = relationship(
        back_populates="field", cascade="all, delete-orphan")


class CustomFieldPipeline(Base):
    """Which pipelines a definition is asked on. One row per attachment.

    A field attached to NO pipeline appears on no deal — attachment is explicit,
    never inferred from an empty set, so detaching the last pipeline cannot
    silently turn a narrow field into a global one.
    """
    __tablename__ = "custom_field_pipelines"
    __table_args__ = (UniqueConstraint("field_id", "pipeline_id",
                                       name="uq_custom_field_pipeline"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    field_id: Mapped[int] = mapped_column(
        ForeignKey("custom_field_defs.id"), index=True)
    pipeline_id: Mapped[int] = mapped_column(
        ForeignKey("pipelines.id"), index=True)

    field: Mapped[CustomFieldDef] = relationship(back_populates="pipelines")


class CustomFieldGroup(Base):
    """A named tab of custom fields in the opportunity modal (2026-09-13).

    GoHighLevel's "Roof Inspection", "Photo Checklist" and "Customer Journey
    Checklist" tabs are groups the owner made himself. A group is a name and a
    position and nothing else: it applies to EVERY pipeline, while the fields in
    it keep their own per-pipeline attachment. It holds no answer, so deleting one
    cannot lose an answer — its fields simply fall back to Opportunity details.
    """
    __tablename__ = "custom_field_groups"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow,
        server_default=func.now())


class OpportunityTask(Base):
    """A to-do on a deal (2026-09-13). Attached to the opportunity AND to its
    contact, so a customer's tasks stay findable if the deal is later detached.

    A task notifies NOBODY. It enqueues no job and sends nothing — there is no
    reminder, no due-date text and no assignee notification, by the owner's rule.
    `completed_at` set means done; clearing it reopens the task.
    """
    __tablename__ = "opportunity_tasks"
    id: Mapped[int] = mapped_column(primary_key=True)
    opportunity_id: Mapped[int] = mapped_column(
        ForeignKey("opportunities.id"), index=True)
    contact_id: Mapped[int | None] = mapped_column(
        ForeignKey("contacts.id"), index=True)
    title: Mapped[str] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text)
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    assigned_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow,
        server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow,
        server_default=func.now())
    # AI Agents (2026-09-15). "normal" for every task that existed before; an escalation
    # makes an "urgent" one. The agent that created a task, shown "AI: <agent name>".
    priority: Mapped[str] = mapped_column(String(20), default="normal",
                                          server_default="normal")
    ai_agent_id: Mapped[int | None] = mapped_column(Integer)

    assignee: Mapped["User | None"] = relationship(foreign_keys=[assigned_user_id])


class OpportunityNote(Base):
    """A staff note on ONE deal (2026-09-13). A customer with three jobs has three
    note lists. STAFF-only on every path, exactly like a NOTE event on a thread
    (DECISIONS.md, 2026-09-10): a TECH cannot read, count or write one."""
    __tablename__ = "opportunity_notes"
    id: Mapped[int] = mapped_column(primary_key=True)
    opportunity_id: Mapped[int] = mapped_column(
        ForeignKey("opportunities.id"), index=True)
    body: Mapped[str] = mapped_column(Text)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow,
        server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow,
        server_default=func.now())
    # The AI agent that wrote this note (2026-09-15); `created_by_id` is then NULL.
    ai_agent_id: Mapped[int | None] = mapped_column(Integer)

    author: Mapped["User | None"] = relationship()


class OpportunityFollower(Base):
    """A staff user following a deal. A link row and nothing else."""
    __tablename__ = "opportunity_followers"
    __table_args__ = (UniqueConstraint("opportunity_id", "user_id",
                                       name="uq_opportunity_follower"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    opportunity_id: Mapped[int] = mapped_column(
        ForeignKey("opportunities.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)


class OpportunityContact(Base):
    """An ADDITIONAL contact on a deal — the spouse, the property manager. The
    primary contact stays `opportunities.contact_id`. At most ten per deal
    (GoHighLevel's "Additional contacts (Max: 10)"), enforced by the API."""
    __tablename__ = "opportunity_contacts"
    __table_args__ = (UniqueConstraint("opportunity_id", "contact_id",
                                       name="uq_opportunity_contact"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    opportunity_id: Mapped[int] = mapped_column(
        ForeignKey("opportunities.id"), index=True)
    contact_id: Mapped[int] = mapped_column(ForeignKey("contacts.id"), index=True)

    contact: Mapped["Contact"] = relationship()


# ---------- number-only threads (2026-09-13) ----------
#
# The owner's rule: "if its a number that is not registered as a contact, it should
# not be saved as contact but the numbers with the conversation must display
# anyways". A call or text from a number no contact holds creates NO Contact and NO
# Opportunity; it lands on a thread that belongs to the NUMBER.
#
# Why two NEW tables rather than a flag on the existing two. `conversations.contact_id`
# and `conversation_events.conversation_id` are both NOT NULL, and the standing
# migration rule is CREATE TABLE / ADD COLUMN only — no ALTER of an existing column.
# So a number-only thread cannot be a `conversations` row (it has no contact to point
# at) and its events cannot be `conversation_events` rows (they have no conversation
# to point at). Everything else follows from that:
#
#   * `number_threads` carries exactly the thread state a conversation carries —
#     unread_count, starred, last_event_at — plus the number itself and the name
#     Quo's own contact book gives it, which is display-only and creates nothing.
#   * `number_thread_events` is `conversation_events` column for column, with the
#     parent swapped. `test_number_threads.py` pins the two column sets equal, so a
#     column added to one and forgotten on the other fails a test instead of being
#     silently dropped when a thread is adopted.
#   * ADOPTION moves every event into `conversation_events` and deletes the number
#     thread, in the same transaction that gave the number a contact
#     (`number_threads.adopt_on_flush`). A number-only thread is a waiting room, not
#     a second kind of history.

class NumberThread(Base):
    """A thread for a phone number that no contact holds. See the block above."""
    __tablename__ = "number_threads"
    id: Mapped[int] = mapped_column(primary_key=True)
    # As `store_phone` stores it: E.164 when it parses, verbatim when it does not.
    phone: Mapped[str] = mapped_column(String(40))
    # The last ten digits — the identity rule shared with contacts, the picker, the
    # CRM link and owen-main. UNIQUE: one number, one thread.
    phone_key: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    # The name Quo's (OpenPhone's) own contact book has for this number, when it has
    # one. Shown labelled "from Quo". Never used to create anything here.
    quo_name: Mapped[str | None] = mapped_column(String(200))
    last_event_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now(), index=True)
    unread_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    starred: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())

    events: Mapped[list["NumberThreadEvent"]] = relationship(
        back_populates="thread", cascade="all, delete-orphan",
        order_by="NumberThreadEvent.occurred_at")


class NumberThreadEvent(Base):
    """One entry on a number-only thread: `ConversationEvent`, parent swapped."""
    __tablename__ = "number_thread_events"
    __table_args__ = (
        Index("ix_number_thread_events_type_occurred", "type", "occurred_at"),
        # The same idempotency guarantee, declared the same way (a unique INDEX, see
        # ConversationEvent). Uniqueness ACROSS the two tables is the ingest's job:
        # `POST /api/events` looks a key up in both before writing either, and
        # adoption skips an event whose key the contact's thread already holds.
        Index("uq_number_thread_events_dedupe_key", "dedupe_key", unique=True),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    number_thread_id: Mapped[int] = mapped_column(
        ForeignKey("number_threads.id"), index=True)
    type: Mapped[EventType] = mapped_column(Enum(EventType))
    direction: Mapped[Direction] = mapped_column(Enum(Direction))
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True)
    body: Mapped[str | None] = mapped_column(Text)
    subject: Mapped[str | None] = mapped_column(String(255))
    duration_seconds: Mapped[int | None] = mapped_column(Integer)
    call_status: Mapped[str | None] = mapped_column(String(30))
    recording_url: Mapped[str | None] = mapped_column(String(500))
    transcript: Mapped[str | None] = mapped_column(Text)
    delivery_status: Mapped[DeliveryStatus | None] = mapped_column(Enum(DeliveryStatus))
    delivery_detail: Mapped[str | None] = mapped_column(Text)
    provider_ref: Mapped[str | None] = mapped_column(String(120), index=True)
    dedupe_key: Mapped[str | None] = mapped_column(String(200))
    source_system: Mapped[str | None] = mapped_column(String(40))
    source_number: Mapped[str | None] = mapped_column(String(40))
    # Column for column with ConversationEvent (test_number_threads pins it). An agent never
    # writes to a number-only thread — it never acts without a contact — so this stays NULL.
    ai_agent_id: Mapped[int | None] = mapped_column(Integer)
    # ...but `ai_call` is the opposite case, and the reason the two columns are separate.
    # A voice agent ANSWERS strangers: a first-time caller has no contact, so the very
    # calls this column exists to record are the ones that land here. See ConversationEvent.
    ai_call: Mapped[dict | None] = mapped_column(NullableJSONType)

    thread: Mapped[NumberThread] = relationship(back_populates="events")


# The columns an event carries that are not its identity or its parent. Adoption and
# conversion copy exactly these, in both directions.
EVENT_PAYLOAD_COLUMNS = (
    "type", "direction", "occurred_at", "body", "subject", "duration_seconds",
    "call_status", "recording_url", "transcript", "delivery_status",
    "delivery_detail", "provider_ref", "dedupe_key", "source_system",
    "source_number", "ai_agent_id", "ai_call",
)


# ---- CompanyCam (2026-09-14) ---------------------------------------------------------
#
# Job photos stay in CompanyCam. What this CRM keeps is only WHICH project belongs to
# which card, how that was decided, what the hourly check last did, and what a human
# still has to look at. No photo, no photo URL and no token is ever stored. See
# app/companycam.py and DECISIONS.md (2026-09-14, CompanyCam).

class CompanyCamLink(Base):
    """One card <-> one CompanyCam project. A project can sit on several cards (a
    repeat customer at one address) and a card can hold several projects."""
    __tablename__ = "companycam_links"
    __table_args__ = (
        UniqueConstraint("opportunity_id", "project_id", name="uq_companycam_link"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    # CASCADE at the database: deleting a deal must never be refused over a photo link,
    # and the link means nothing without its card. Nothing in CompanyCam is touched.
    opportunity_id: Mapped[int] = mapped_column(
        ForeignKey("opportunities.id", ondelete="CASCADE"), index=True)
    # CompanyCam's own id, as text: it is theirs, and nothing here does arithmetic on it.
    project_id: Mapped[str] = mapped_column(String(40), index=True)
    # workiz_job | address | manual | created
    method: Mapped[str] = mapped_column(String(20))
    # The project's name when it was linked, so the contact panel and the review page
    # can say which project this is without a round trip. Display only.
    project_name: Mapped[str | None] = mapped_column(String(255))
    linked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())
    linked_by: Mapped[str | None] = mapped_column(String(200))
    # An ADMIN's unlink. The row is kept so the address rule never links the same
    # project back onto this card on the next sweep; every read skips it.
    unlinked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CompanyCamReviewItem(Base):
    """A project that matched a card by customer NAME only. Never linked on that
    evidence; listed for an admin, who may link it by hand or dismiss it."""
    __tablename__ = "companycam_review_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    project_name: Mapped[str | None] = mapped_column(String(255))
    project_address: Mapped[str | None] = mapped_column(String(500))
    candidate_opportunity_ids: Mapped[list] = mapped_column(JSONType, default=list,
                                                           server_default="[]")
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())
    dismissed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CompanyCamSyncState(Base):
    """The hourly check's heartbeat. One row (id 1), readable by the operator through
    `python -m app.companycam_link status` and `GET /api/companycam/status`."""
    __tablename__ = "companycam_sync_state"
    id: Mapped[int] = mapped_column(primary_key=True)
    last_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_full_sweep_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Unix seconds: projects updated at or after this are re-examined next hour.
    modified_cursor: Mapped[int | None] = mapped_column(Integer)
    last_counts: Mapped[dict | None] = mapped_column(JSONType)
    last_error: Mapped[str | None] = mapped_column(Text)


class CompanyCamProjectRequest(Base):
    """A card that should get a CompanyCam project: created by hand or by an AHS
    email with an address, or given its first address. The worker searches
    CompanyCam first and links what is already there; it creates only when nothing
    is. UNIQUE per card: one card can never ask twice."""
    __tablename__ = "companycam_project_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    opportunity_id: Mapped[int] = mapped_column(
        ForeignKey("opportunities.id", ondelete="CASCADE"), unique=True, index=True)
    # created (Add opportunity / API) | address_saved | ahs_email
    origin: Mapped[str] = mapped_column(String(20))
    # pending | creating | linked | created | skipped | failed
    state: Mapped[str] = mapped_column(String(20), default="pending",
                                       server_default="pending", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    project_id: Mapped[str | None] = mapped_column(String(40))
    last_error: Mapped[str | None] = mapped_column(Text)
    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# ---- AI Agents, phase 1: the foundation (2026-09-15) -------------------------------------
#
# GoHighLevel's AI Agents module, built so a text follow-up (phase 2), a voice receptionist
# on owen-main (phase 3) and outbound (phase 4) are configuration plus small additions. See
# app/ai/ and DECISIONS.md (2026-09-15, AI Agents).
#
# Two rules shape every table below:
#
#   * A run, a suggestion or a log line refers to a contact, a deal, a conversation or an
#     appointment by a PLAIN INTEGER, never a foreign key. Logs are kept indefinitely and a
#     contact can be deleted (DELETE /api/contacts detaches or deletes what points at it,
#     and must not learn about a new table to keep working). A deleted subject leaves a log
#     that still reads — the label is kept beside the id.
#   * Nothing here holds a provider API key in clear. `ai_connections.api_key_encrypted` is
#     a Fernet token under AI_SECRETS_KEY; only the last four characters are kept readable.

class AiSettings(Base):
    """One row (id 1): the global "Pause all AI agents" switch and the on-call phone an
    emergency escalation texts. No row = not paused, no on-call phone."""
    __tablename__ = "ai_settings"
    id: Mapped[int] = mapped_column(primary_key=True)
    paused: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    on_call_phone: Mapped[str | None] = mapped_column(String(40))
    # The overall daily spending cap for every agent together (2026-10-21, app/registry), in
    # micro-dollars. NULL = the registry's default ($25).
    overall_daily_cap_micros: Mapped[int | None] = mapped_column(Integer)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))


class AiConnection(Base):
    """An AI provider account: Anthropic, OpenAI, DeepSeek, or any OpenAI-compatible server."""
    __tablename__ = "ai_connections"
    ANTHROPIC = "anthropic"
    OPENAI = "openai"
    DEEPSEEK = "deepseek"
    COMPATIBLE = "openai_compatible"
    PROVIDERS = (ANTHROPIC, OPENAI, DEEPSEEK, COMPATIBLE)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    provider: Mapped[str] = mapped_column(String(30))
    # OpenAI-compatible only. NULL = the provider's own endpoint.
    base_url: Mapped[str | None] = mapped_column(String(500))
    api_key_encrypted: Mapped[str] = mapped_column(Text)
    api_key_last4: Mapped[str] = mapped_column(String(8), default="", server_default="")
    default_model: Mapped[str] = mapped_column(String(200))
    # US dollars per 1M tokens, as MICRO-dollars (5.00 -> 5_000_000) so money is never a
    # float. NULL = price unknown, and a run's cost is then unknown rather than zero.
    price_input_micros: Mapped[int | None] = mapped_column(Integer)
    price_output_micros: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))


class AiFolder(Base):
    __tablename__ = "ai_folders"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())


class AiAgent(Base):
    """An agent. What it IS lives in `draft` (edited freely) and in its published
    versions (frozen). What it is DOING — its mode — is a column, because switching an
    agent off must never need a publish."""
    __tablename__ = "ai_agents"
    OFF = "off"
    SUGGEST = "suggest"
    AUTO = "auto"
    MODES = (OFF, SUGGEST, AUTO)
    TEXT = "text"
    VOICE = "voice"
    CHANNELS = (TEXT, VOICE)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    folder_id: Mapped[int | None] = mapped_column(ForeignKey("ai_folders.id"), index=True)
    channel: Mapped[str] = mapped_column(String(20), default=TEXT, server_default=TEXT)
    description: Mapped[str | None] = mapped_column(Text)
    # Every agent starts Off, and nothing but an explicit change turns one on. The mode
    # governs what the agent may WRITE in the CRM — never whether it answers the phone.
    mode: Mapped[str] = mapped_column(String(20), default=OFF, server_default=OFF)
    # VOICE only (phase 2c, 2026-09-25): does it answer calls? A switch of its own, because
    # "answers the phone" and "may write here" are different facts — the imported live
    # receptionist is answering=True with mode Off. False for every new agent and for every
    # text agent (the API refuses it there). `ai/push.py` makes owen-main match it.
    answering_calls: Mapped[bool] = mapped_column(Boolean, default=False,
                                                  server_default=false())
    draft: Mapped[dict] = mapped_column(JSONType, default=dict)
    published_version_id: Mapped[int | None] = mapped_column(Integer)
    draft_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    # Deleting an agent archives it: its runs, suggestions and versions still read.
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AiAgentVersion(Base):
    """An IMMUTABLE published config. Nothing updates a row. A VOICE version is mapped to
    owen-main's `agent_versions` shape by `ai/voice.py` and pushed; how that push stands is
    `AiVoicePush`, never a column here."""
    __tablename__ = "ai_agent_versions"
    __table_args__ = (UniqueConstraint("agent_id", "version", name="uq_ai_agent_version"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    agent_id: Mapped[int] = mapped_column(ForeignKey("ai_agents.id"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    config: Mapped[dict] = mapped_column(JSONType)
    published_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())
    published_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))


class AiVoicePush(Base):
    """Where a published VOICE version stands on the phone system (phase 2b, 2026-09-25).

    Its own table, because a version is immutable and a push is not: it is attempted,
    retried, refused, superseded. One row per version, written by `ai/push.py` only.
    `status` is what the screen says — it never claims "live" until owen-main answered
    with the version it stored."""
    __tablename__ = "ai_voice_pushes"
    PENDING = "pending"          # queued, not yet answered
    RETRYING = "retrying"        # could not reach owen-main; the queue will try again
    REFUSED = "refused"          # owen-main said no (validation, unknown agent) — no retry
    FAILED = "failed"            # retries used up, or the link is not configured
    LIVE = "live"                # owen-main confirmed THIS version is the one answering
    # owen-main confirmed this version is NOT the one answering: stored while answering was
    # off, or the agent deactivated (phase 2c). `owen_answering` says whether another is.
    NOT_ANSWERING = "not_answering"
    SUPERSEDED = "superseded"    # a newer version was published before this one landed
    STATUSES = (PENDING, RETRYING, REFUSED, FAILED, LIVE, NOT_ANSWERING, SUPERSEDED)
    PUSH = "push"                # send the version, activate = the agent's answering_calls
    DEACTIVATE = "deactivate"    # "Answering calls" switched off: clear owen-main's pointer

    id: Mapped[int] = mapped_column(primary_key=True)
    version_id: Mapped[int] = mapped_column(ForeignKey("ai_agent_versions.id"), unique=True)
    agent_id: Mapped[int] = mapped_column(Integer, index=True)
    status: Mapped[str] = mapped_column(String(20), default=PENDING, server_default=PENDING)
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    pushed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    owen_agent_id: Mapped[str | None] = mapped_column(String(64))
    owen_version_id: Mapped[str | None] = mapped_column(String(64))
    owen_version: Mapped[int | None] = mapped_column(Integer)
    # True when the version came FROM owen-main (the import) rather than being pushed to it.
    imported: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # What the last queued request for this version is (phase 2c): PUSH or DEACTIVATE.
    op: Mapped[str] = mapped_column(String(20), default=PUSH, server_default=PUSH)
    # owen-main's last ANSWER about the agent as a whole: is any version answering, and
    # which. Reality, never what the CRM asked for. None until owen-main has answered.
    owen_answering: Mapped[bool | None] = mapped_column(Boolean)
    owen_active_version: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())


class AiAgentRequest(Base):
    """A change a caller asked a VOICE agent for during a call (2026-10-06, Retell C3):
    reschedule, cancel or something else. The agent changes nothing itself; the CRM filed it
    as an urgent task on the card (`task_id`) or a Dispatch item (`dispatch_item_id`).

    The idempotency record AND the audit of what agents passed on: `key` is a hash of
    (owen_call_id, kind, request), so a retried request is one task. Written only by
    `app/agent_requests.py`; never updated. An unknown caller's request writes no row."""
    __tablename__ = "ai_agent_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    owen_call_id: Mapped[str] = mapped_column(String(120), index=True)
    agent_id: Mapped[int | None] = mapped_column(Integer)
    agent_name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(20))
    request: Mapped[str] = mapped_column(Text)
    caller_number: Mapped[str] = mapped_column(String(40))
    # crm | zuper — how the caller was recognised (app/agent_context.identify)
    source: Mapped[str] = mapped_column(String(10))
    contact_id: Mapped[int | None] = mapped_column(Integer)
    opportunity_id: Mapped[int | None] = mapped_column(Integer)
    task_id: Mapped[int | None] = mapped_column(Integer)
    dispatch_item_id: Mapped[int | None] = mapped_column(Integer)
    # task | dispatch
    filed_as: Mapped[str] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())


class AiKnowledgeBase(Base):
    __tablename__ = "ai_knowledge_bases"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AiKbItem(Base):
    """One FAQ, article or file. A file keeps its EXTRACTED TEXT, name, type and size —
    not its bytes: this CRM has no file store (CompanyCam photos stay in CompanyCam)."""
    __tablename__ = "ai_kb_items"
    FAQ = "faq"
    ARTICLE = "article"
    FILE = "file"
    KINDS = (FAQ, ARTICLE, FILE)

    id: Mapped[int] = mapped_column(primary_key=True)
    kb_id: Mapped[int] = mapped_column(ForeignKey("ai_knowledge_bases.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20))
    # FAQ: the question. Article: its title. File: the file name.
    title: Mapped[str] = mapped_column(String(500))
    # FAQ: the answer. Article: its text. File: the text extracted from it.
    body: Mapped[str] = mapped_column(Text, default="")
    content_type: Mapped[str | None] = mapped_column(String(120))
    size_bytes: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))


class AiKbChunk(Base):
    """A searchable piece of an item. `terms` is the normalised word list the lexical
    retriever matches (" roof leak warranty "), so search works the same on SQLite and
    Postgres without an extension. An embeddings retriever can add its own table later."""
    __tablename__ = "ai_kb_chunks"
    id: Mapped[int] = mapped_column(primary_key=True)
    item_id: Mapped[int] = mapped_column(
        ForeignKey("ai_kb_items.id", ondelete="CASCADE"), index=True)
    kb_id: Mapped[int] = mapped_column(Integer, index=True)
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    text: Mapped[str] = mapped_column(Text)
    terms: Mapped[str] = mapped_column(Text, default="", server_default="")


class AiKnowledgeGap(Base):
    """A question an agent could not answer from its knowledge, deduplicated."""
    __tablename__ = "ai_knowledge_gaps"
    OPEN = "open"
    RESOLVED = "resolved"
    DISMISSED = "dismissed"

    id: Mapped[int] = mapped_column(primary_key=True)
    question_key: Mapped[str] = mapped_column(String(500), unique=True, index=True)
    question: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default=OPEN, server_default=OPEN,
                                        index=True)
    count: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    agent_id: Mapped[int | None] = mapped_column(Integer)
    last_run_id: Mapped[int | None] = mapped_column(Integer)
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())
    resolved_item_id: Mapped[int | None] = mapped_column(Integer)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))


class AiRun(Base):
    """One time an agent was triggered — including the times it decided not to act."""
    __tablename__ = "ai_runs"
    __table_args__ = (Index("ix_ai_runs_agent_created", "agent_id", "created_at"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    agent_id: Mapped[int] = mapped_column(Integer, index=True)
    agent_name: Mapped[str] = mapped_column(String(120), default="", server_default="")
    version_id: Mapped[int | None] = mapped_column(Integer)
    version: Mapped[int | None] = mapped_column(Integer)
    # missed_call | inbound_text | stage_entered | appointment_booked |
    # appointment_rescheduled | appointment_cancelled | manual | test
    trigger: Mapped[str] = mapped_column(String(40))
    trigger_ref: Mapped[str | None] = mapped_column(String(120))
    contact_id: Mapped[int | None] = mapped_column(Integer, index=True)
    opportunity_id: Mapped[int | None] = mapped_column(Integer, index=True)
    appointment_id: Mapped[int | None] = mapped_column(Integer)
    conversation_id: Mapped[int | None] = mapped_column(Integer)
    subject_label: Mapped[str | None] = mapped_column(String(300))
    mode: Mapped[str] = mapped_column(String(20))
    is_test: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # queued | running | completed | escalated | refused | error | skipped | cancelled
    outcome: Mapped[str] = mapped_column(String(20), default="queued",
                                         server_default="queued", index=True)
    reason: Mapped[str | None] = mapped_column(Text)
    connection_id: Mapped[int | None] = mapped_column(Integer)
    provider: Mapped[str | None] = mapped_column(String(30))
    model: Mapped[str | None] = mapped_column(String(200))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    output_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    cache_write_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    cache_read_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # Micro-dollars. NULL = unknown (no price on the connection), never "free".
    cost_micros: Mapped[int | None] = mapped_column(Integer)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    run_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now(), index=True)
    created_by_id: Mapped[int | None] = mapped_column(Integer)

    steps: Mapped[list["AiRunStep"]] = relationship(
        back_populates="run", cascade="all, delete-orphan", order_by="AiRunStep.position")


class AiRunStep(Base):
    """One line of a run's transcript: the prompt, a message, a tool call, its result, an
    action taken / suggested / refused / that a test run WOULD have taken."""
    __tablename__ = "ai_run_steps"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("ai_runs.id", ondelete="CASCADE"),
                                        index=True)
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # system | user | assistant | tool_call | tool_result | action | note
    kind: Mapped[str] = mapped_column(String(20))
    text: Mapped[str | None] = mapped_column(Text)
    tool_name: Mapped[str | None] = mapped_column(String(60))
    tool_call_id: Mapped[str | None] = mapped_column(String(120))
    data: Mapped[dict | None] = mapped_column(JSONType)
    # executed | suggested | refused | would — for kind "action"
    action_status: Mapped[str | None] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())

    run: Mapped[AiRun] = relationship(back_populates="steps")


class AiSuggestion(Base):
    """A write a Suggest-mode agent wanted to make, waiting for a person."""
    __tablename__ = "ai_suggestions"
    PENDING = "pending"
    APPROVED = "approved"
    DISMISSED = "dismissed"
    FAILED = "failed"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(Integer, index=True)
    agent_id: Mapped[int] = mapped_column(Integer, index=True)
    action: Mapped[str] = mapped_column(String(60))
    args: Mapped[dict] = mapped_column(JSONType, default=dict)
    summary: Mapped[str] = mapped_column(Text, default="")
    contact_id: Mapped[int | None] = mapped_column(Integer, index=True)
    opportunity_id: Mapped[int | None] = mapped_column(Integer, index=True)
    status: Mapped[str] = mapped_column(String(20), default=PENDING,
                                        server_default=PENDING, index=True)
    result: Mapped[dict | None] = mapped_column(JSONType)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))


class AiAgentThread(Base):
    """An agent's state on one customer's conversation: how many texts it has sent there
    (max messages) and whether a staff reply put it to sleep."""
    __tablename__ = "ai_agent_threads"
    __table_args__ = (UniqueConstraint("agent_id", "contact_id", name="uq_ai_agent_thread"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    agent_id: Mapped[int] = mapped_column(Integer, index=True)
    contact_id: Mapped[int] = mapped_column(Integer, index=True)
    messages_sent: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    asleep_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    asleep_reason: Mapped[str | None] = mapped_column(String(200))
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AiTemplate(Base):
    """A saved agent config to start new agents from. None ship with the product."""
    __tablename__ = "ai_templates"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(Text)
    channel: Mapped[str] = mapped_column(String(20), default="text", server_default="text")
    config: Mapped[dict] = mapped_column(JSONType, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))


class AiAlert(Base):
    """An in-app alert — the bell. This CRM had no notification mechanism, so this is a
    minimal one: a row per recipient, read or not. Only escalations write one today."""
    __tablename__ = "ai_alerts"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    kind: Mapped[str] = mapped_column(String(30))
    title: Mapped[str] = mapped_column(String(300))
    body: Mapped[str | None] = mapped_column(Text)
    urgent: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    run_id: Mapped[int | None] = mapped_column(Integer)
    agent_id: Mapped[int | None] = mapped_column(Integer)
    contact_id: Mapped[int | None] = mapped_column(Integer)
    opportunity_id: Mapped[int | None] = mapped_column(Integer)
    task_id: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now(), index=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# ---- picture messages (MMS), 2026-09-16 ----------------------------------------------
#
# The CRM keeps its OWN copy of every picture, unlike a mirrored call recording, which is
# streamed from owen-main every time it is played. The reason is the difference between the
# two sources: OpenPhone holds a recording for as long as the account exists, while a
# CARRIER MMS media link EXPIRES — days, sometimes hours. A thread that relayed the bytes on
# demand would show the roof for a week and a broken picture for ever after, which is the
# opposite of what a job record is for.
#
# THE BYTES ARE NOT IN THIS TABLE. They live on disk under `MEDIA_ROOT`, content-addressed
# by sha256, and this row records where. Postgres would carry a few gigabytes of JPEG in the
# WAL, in every base backup and in every `pg_dump` the operator takes to look at 800
# contacts. `app/attachments.py` owns the directory; nothing else reads or writes it.

class MessageAttachment(Base):
    """One picture on one message, on either kind of thread.

    ONE table for both thread kinds rather than the parallel pair `ConversationEvent` /
    `NumberThreadEvent` use. Those two are parallel because they are whole timelines with
    their own routes, filters and permissions; an attachment has none of that — it is a file
    and a status — and two tables would mean two of every query, two of every cap check and
    two chances for them to disagree about what "stored" means.

    Exactly one of the two parent columns is set, and BOTH are null for a DRAFT: a picture
    the composer has uploaded and nobody has sent yet. A draft becomes an outbound
    attachment when the send succeeds, and is deleted when the operator removes it.
    """
    __tablename__ = "message_attachments"
    __table_args__ = (
        # Idempotency for a re-delivered inbound MMS: owen-main hands us the same message
        # twice, `POST /api/events` returns the existing event, and this index means the
        # second attempt to create its pictures writes nothing rather than doubling them.
        # NULLs are distinct in a unique index on both backends, so every draft (both
        # parents NULL) is still its own row.
        Index("uq_message_attachments_conv_event_position",
              "conversation_event_id", "position", unique=True),
        Index("uq_message_attachments_number_event_position",
              "number_thread_event_id", "position", unique=True),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_event_id: Mapped[int | None] = mapped_column(
        ForeignKey("conversation_events.id"), index=True)
    number_thread_event_id: Mapped[int | None] = mapped_column(
        ForeignKey("number_thread_events.id"), index=True)
    # 0-based, and the order the carrier sent them in. What the viewer's next/previous walks.
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    direction: Mapped[Direction] = mapped_column(
        Enum(Direction), default=Direction.INBOUND, server_default="INBOUND")

    # PENDING -> STORED, or FAILED / REFUSED. A draft the composer holds is DRAFT.
    #   PENDING  the text has landed, the picture has not been fetched yet
    #   STORED   the bytes are on disk under `storage_path`
    #   FAILED   the fetch did not work and may on a retry (a timeout, owen-main down)
    #   REFUSED  it will never work: too big, or not an image. `detail` says which.
    # Plain strings rather than an Enum: a status added later must not need an ALTER TYPE
    # against a live Postgres, which is exactly what the owner's migration rule forbids.
    status: Mapped[str] = mapped_column(String(20), default="PENDING",
                                        server_default="PENDING")
    # A sentence for a person, never a wire body: "That picture is 8.2 MB — the limit is 5 MB."
    detail: Mapped[str | None] = mapped_column(Text)

    # WHERE owen-main can be asked for this picture: "<owen message id>/<index>". The CRM
    # never holds a carrier URL — this is a locator on the link, resolved by
    # `crmlink.fetch_message_media`. Null on an outbound picture, which we already have.
    source_ref: Mapped[str | None] = mapped_column(String(200), index=True)

    content_type: Mapped[str | None] = mapped_column(String(80))
    byte_size: Mapped[int | None] = mapped_column(Integer)
    # The file's identity AND its name on disk: `<sha[:2]>/<sha>` under MEDIA_ROOT. Two
    # messages carrying the same picture share one file, and deleting one must not orphan
    # the other — which is why deletion counts the rows holding a sha before unlinking.
    sha256: Mapped[str | None] = mapped_column(String(64), index=True)
    storage_path: Mapped[str | None] = mapped_column(String(200))
    # What to call it in a download. The carrier rarely sends one; then it is derived from
    # the type ("photo-3.jpg"), never invented from the customer's words.
    filename: Mapped[str | None] = mapped_column(String(200))

    # Who uploaded an OUTBOUND picture. Null on everything inbound.
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now(), index=True)
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


ATTACHMENT_PENDING = "PENDING"
ATTACHMENT_STORED = "STORED"
ATTACHMENT_FAILED = "FAILED"
ATTACHMENT_REFUSED = "REFUSED"
ATTACHMENT_DRAFT = "DRAFT"


# ---- Zuper two-way sync (2026-09-16) -------------------------------------------------------
#
# The owner's roles: this CRM is the hub for agents, texting, calls, technicians and
# scheduling; Zuper owns quotes, invoices, payments and reports. See app/zuper/ (its
# __init__.py is the map) and DECISIONS.md (2026-09-16, Zuper).
#
# Eight NEW tables and nothing else in the schema touched. Every reference to a CRM record
# is a PLAIN INTEGER, never a foreign key, for the reason the AI tables give: a contact or a
# deal can be deleted (and, from 2026-09-16, deleted by the sync itself), and no delete path
# may learn about a new table to keep working. A Zuper record is referred to by its uid.

class ZuperSettings(Base):
    """One row (id 1): the switch, the Workiz cutover date and the setup check."""
    __tablename__ = "zuper_settings"
    id: Mapped[int] = mapped_column(primary_key=True)
    # The Settings → Zuper switch. Syncing needs this AND ZUPER_SYNC_ENABLED AND a passed
    # setup check; switching it off pauses everything at once.
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # "YYYY-MM-DD" in America/New_York. NULL = Workiz still in use (Workiz wins its fields,
    # and the importer still runs). On and after this day the importer refuses to run.
    workiz_cutover_date: Mapped[str | None] = mapped_column(String(10))
    # When the switch was first turned on: the daily digests start from here (no backfill).
    enabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    setup_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    setup_passed: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # [{"key", "title", "state": pass|fail|confirm_by_hand, "sentences": [...]}]
    setup_results: Mapped[list | None] = mapped_column(JSONType)
    # {item key: {"by": email, "at": iso}} — an ADMIN's "confirmed by hand" for what the
    # Zuper API cannot report (notification switches, the tag, the company's time zone).
    confirmations: Mapped[dict | None] = mapped_column(JSONType)
    # Set only for a dedicated CRM Sync user: events it caused are echoes. None for a person key.
    sync_user_uid: Mapped[str | None] = mapped_column(String(64))
    # {lead source name: source uid}, learned by the setup check when Zuper lists them.
    lead_sources: Mapped[dict | None] = mapped_column(JSONType)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_by_id: Mapped[int | None] = mapped_column(Integer)


class ZuperMapping(Base):
    """One CRM record <-> one Zuper record, and what the two last agreed on.

    `base` is the field view both sides held after the last sync: a field that differs
    from it on one side changed on that side, which is how a latest-edit-wins merge can
    tell an edit from a stale value. `state` "creating" is written and committed BEFORE a
    create request, so a crash between Zuper answering and our commit is followed by a
    search, never a second create.
    """
    __tablename__ = "zuper_mappings"
    __table_args__ = (
        UniqueConstraint("crm_type", "crm_id", name="uq_zuper_mapping_crm"),
        UniqueConstraint("zuper_type", "zuper_uid", name="uq_zuper_mapping_zuper"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    # contact | opportunity | appointment | note | task | pipeline | stage
    crm_type: Mapped[str] = mapped_column(String(20), index=True)
    crm_id: Mapped[int] = mapped_column(Integer)
    # customer | job | appointment | job_note | service_task | category | status
    zuper_type: Mapped[str] = mapped_column(String(20))
    zuper_uid: Mapped[str | None] = mapped_column(String(64), index=True)
    # The Zuper job a note, task, appointment or status hangs under (a category for a status).
    parent_uid: Mapped[str | None] = mapped_column(String(64), index=True)
    # queued (Send to Zuper pressed; the card is already a locked mirror) | creating (committed
    # just before the create request) | linked | failed (a send that did not reach Zuper) |
    # deleted
    state: Mapped[str] = mapped_column(String(20), default="linked", server_default="linked")
    base: Mapped[dict | None] = mapped_column(JSONType)
    crm_hash: Mapped[str | None] = mapped_column(String(64))
    zuper_hash: Mapped[str | None] = mapped_column(String(64))
    zuper_updated_at: Mapped[str | None] = mapped_column(String(40))
    last_pushed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_pulled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ZuperSyncState(Base):
    """One row (id 1): the heartbeat of the sweep, pushes, webhooks and the initial load."""
    __tablename__ = "zuper_sync_state"
    id: Mapped[int] = mapped_column(primary_key=True)
    last_sweep_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_sweep_finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_sweep_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Zuper records updated at or after this (minus an overlap) are read by the next sweep.
    sweep_cursor: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # {module: true | false} — does filter.updated_at_from actually narrow that list?
    filter_checks: Mapped[dict | None] = mapped_column(JSONType)
    last_push_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_pull_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_webhook_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    last_error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_counts: Mapped[dict | None] = mapped_column(JSONType)
    # The initial load's last report (counts and ids only), for Settings → Zuper.
    load_report: Mapped[dict | None] = mapped_column(JSONType)
    # "YYYY-MM-DD": the last day whose digest notes were written.
    last_digest_day: Mapped[str | None] = mapped_column(String(10))
    # "YYYY-MM-DD": the last America/New_York day the history pass ran (2026-09-30).
    last_history_day: Mapped[str | None] = mapped_column(String(10))


class ZuperWebhookDelivery(Base):
    """A raw webhook delivery, stored BEFORE anything is done with it. Zuper's payload shape
    and signing are undocumented, so the body is kept verbatim and processed idempotently:
    processing re-reads the record from Zuper rather than trusting the payload."""
    __tablename__ = "zuper_webhook_inbox"
    id: Mapped[int] = mapped_column(primary_key=True)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now(), index=True)
    body: Mapped[str] = mapped_column(Text)
    # The same delivery twice (a retry) is one row.
    body_sha256: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    content_type: Mapped[str | None] = mapped_column(String(120))
    event: Mapped[str | None] = mapped_column(String(120))
    module: Mapped[str | None] = mapped_column(String(60))
    record_uid: Mapped[str | None] = mapped_column(String(64))
    # none | valid | unchecked (a signature header arrived and no secret is configured)
    signature: Mapped[str] = mapped_column(String(20), default="none", server_default="none")
    # pending | processed | ignored | failed
    status: Mapped[str] = mapped_column(String(20), default="pending", server_default="pending",
                                        index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    outcome: Mapped[str | None] = mapped_column(String(200))
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)


class ZuperConflict(Base):
    """An overwrite the sync made of a value one side had changed: which record, which field,
    the rule that decided, the side written to, and the value there before and after."""
    __tablename__ = "zuper_conflict_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now(), index=True)
    crm_type: Mapped[str] = mapped_column(String(20))
    crm_id: Mapped[int | None] = mapped_column(Integer)
    zuper_uid: Mapped[str | None] = mapped_column(String(64))
    field: Mapped[str] = mapped_column(String(120))
    # zuper_money | workiz_before_cutover | zuper_schedule_after_cutover | latest_edit |
    # crm_owned | crm_cannot_hold | invoice_paid | mirrored_cancel
    rule: Mapped[str] = mapped_column(String(40))
    # crm | zuper | workiz
    winner: Mapped[str] = mapped_column(String(10))
    # crm | zuper — the side whose value was replaced
    written_to: Mapped[str] = mapped_column(String(10))
    before: Mapped[dict | list | str | int | None] = mapped_column(JSONType)
    after: Mapped[dict | list | str | int | None] = mapped_column(JSONType)


class ZuperDeleteSnapshot(Base):
    """A full, restorable copy of a record taken BEFORE the sync mirrored its delete.

    `batch` groups a record with its own children deleted in the same moment (a deal and its
    notes), so Restore brings the group back together, parents first."""
    __tablename__ = "zuper_delete_snapshots"
    id: Mapped[int] = mapped_column(primary_key=True)
    batch: Mapped[str] = mapped_column(String(40), index=True)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now(), index=True)
    # crm_to_zuper (deleted in the CRM, mirrored to Zuper) | zuper_to_crm
    direction: Mapped[str] = mapped_column(String(20))
    crm_type: Mapped[str] = mapped_column(String(20))
    crm_id: Mapped[int] = mapped_column(Integer)
    zuper_type: Mapped[str | None] = mapped_column(String(20))
    zuper_uid: Mapped[str | None] = mapped_column(String(64))
    # {"record": {...columns}, "children": {...ids / rows}}
    snapshot: Mapped[dict] = mapped_column(JSONType, default=dict)
    # pending | mirrored | skipped | failed | restored | restore_failed
    state: Mapped[str] = mapped_column(String(20), default="pending", server_default="pending",
                                       index=True)
    mirrored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)
    restored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    restored_by_id: Mapped[int | None] = mapped_column(Integer)
    restore_detail: Mapped[str | None] = mapped_column(Text)


class ZuperDocument(Base):
    """A quote or an invoice as Zuper last reported it — the read-only money panel's cache.
    Numbers, status, money and dates only: no customer details are copied."""
    __tablename__ = "zuper_documents"
    QUOTE = "quote"
    INVOICE = "invoice"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(10))
    zuper_uid: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    number: Mapped[str | None] = mapped_column(String(60))
    status: Mapped[str | None] = mapped_column(String(40))
    total_cents: Mapped[int | None] = mapped_column(Integer)
    balance_cents: Mapped[int | None] = mapped_column(Integer)
    issued_on: Mapped[str | None] = mapped_column(String(20))
    due_on: Mapped[str | None] = mapped_column(String(20))
    job_uid: Mapped[str | None] = mapped_column(String(64), index=True)
    customer_uid: Mapped[str | None] = mapped_column(String(64), index=True)
    opportunity_id: Mapped[int | None] = mapped_column(Integer, index=True)
    contact_id: Mapped[int | None] = mapped_column(Integer, index=True)
    zuper_updated_at: Mapped[str | None] = mapped_column(String(40))
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())
    # Zuper reported it deleted (its soft delete): kept, but no longer shown or counted.
    removed_in_zuper: Mapped[bool] = mapped_column(Boolean, default=False,
                                                   server_default=false())


class ZuperStatusHistory(Base):
    """One column move of a Zuper job, exactly as Zuper recorded it (2026-09-30, the KPI
    reports). APPEND-ONLY: written the first time the sync sees the move, never updated, never
    deleted — so a later rename, board split or bulk script in Zuper cannot rewrite what
    happened here. Time in a column = the next move's `changed_at` minus this one's."""
    __tablename__ = "zuper_status_history"
    id: Mapped[int] = mapped_column(primary_key=True)
    history_uid: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    job_uid: Mapped[str] = mapped_column(String(64), index=True)
    job_number: Mapped[str | None] = mapped_column(String(40))
    category_uid: Mapped[str | None] = mapped_column(String(64))
    category_name: Mapped[str | None] = mapped_column(String(120))
    status_uid: Mapped[str | None] = mapped_column(String(64))
    status_name: Mapped[str | None] = mapped_column(String(120))
    status_type: Mapped[str | None] = mapped_column(String(40))
    changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    done_by_uid: Mapped[str | None] = mapped_column(String(64))
    done_by_name: Mapped[str | None] = mapped_column(String(120))
    # The stage checklist answered on this move, as first seen: [{question, answer, type}].
    checklist: Mapped[list | None] = mapped_column(NullableJSONType)
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())


class ZuperProposalLine(Base):
    """One signed Good / Better / Best proposal, and what the CRM did about it (2026-10-02):
    copied the accepted option onto its job's line items, or why not. One row per proposal, so
    an option is never added twice; never deleted."""
    __tablename__ = "zuper_proposal_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    estimate_uid: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    estimate_no: Mapped[str | None] = mapped_column(String(40))
    option_name: Mapped[str | None] = mapped_column(String(200))
    job_uid: Mapped[str | None] = mapped_column(String(64), index=True)
    job_number: Mapped[str | None] = mapped_column(String(40))
    # added | already_on_job | job_has_other_upgrade | zero_option | no_job | refused
    outcome: Mapped[str] = mapped_column(String(40))
    amount: Mapped[float | None] = mapped_column(Float)
    detail: Mapped[dict | None] = mapped_column(NullableJSONType)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())


class ZuperRecordVersion(Base):
    """A full copy of one Zuper record — a job, a quote/proposal, an invoice, a payment or a
    commission — kept each time its content changes (2026-09-30, the KPI reports). A new row is
    added only when the record differs from its latest copy; nothing is ever updated or
    deleted, so every earlier state stays readable."""
    __tablename__ = "zuper_record_versions"
    __table_args__ = (Index("ix_zuper_record_versions_module_uid", "module", "zuper_uid"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    module: Mapped[str] = mapped_column(String(20))
    zuper_uid: Mapped[str] = mapped_column(String(64))
    zuper_updated_at: Mapped[str | None] = mapped_column(String(40))
    content_hash: Mapped[str] = mapped_column(String(64))
    record: Mapped[dict] = mapped_column(JSONType)
    captured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now(), index=True)


class ZuperDigest(Base):
    """The daily activity note written to a customer's job: counts only, never a message."""
    __tablename__ = "zuper_digests"
    __table_args__ = (UniqueConstraint("contact_id", "day", name="uq_zuper_digest"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    contact_id: Mapped[int] = mapped_column(Integer, index=True)
    day: Mapped[str] = mapped_column(String(10))
    opportunity_id: Mapped[int | None] = mapped_column(Integer)
    job_uid: Mapped[str | None] = mapped_column(String(64))
    counts: Mapped[dict] = mapped_column(JSONType, default=dict)
    note_uid: Mapped[str | None] = mapped_column(String(64))
    # pending | posted | failed
    state: Mapped[str] = mapped_column(String(20), default="pending", server_default="pending")
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# ---- Dispatch (2026-09-30): what the office has to do next, read from Zuper + the calls ----
#
# app/dispatch/ reads Zuper's three pipelines every few minutes (READS ONLY) and keeps a
# snapshot per job here; the rules turn snapshot + calls into the Dispatch page's items, and a
# few of those ring the bell. Nothing here is a record of the business — every table can be
# rebuilt from Zuper by the next read, except an item's Done / Wrong, which is staff's answer.

class DispatchJob(Base):
    """The latest read of one Zuper job on a pipeline the Dispatch page watches."""
    __tablename__ = "dispatch_jobs"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_uid: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    job_number: Mapped[str | None] = mapped_column(String(40))
    title: Mapped[str | None] = mapped_column(String(300))
    board: Mapped[str | None] = mapped_column(String(120), index=True)
    status: Mapped[str | None] = mapped_column(String(120))
    status_type: Mapped[str | None] = mapped_column(String(40))
    status_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status_by: Mapped[str | None] = mapped_column(String(120))
    customer_uid: Mapped[str | None] = mapped_column(String(64))
    customer_name: Mapped[str | None] = mapped_column(String(200))
    # Last ten digits of every number on the Zuper customer: the join to calls and texts.
    phones: Mapped[list | None] = mapped_column(NullableJSONType)
    # The Zuper customer's MOBILE number (last ten digits), the one a reminder text goes to
    # (app/reminders, 2026-10-08). `phones` lost which number was which.
    mobile: Mapped[str | None] = mapped_column(String(10))
    address: Mapped[str | None] = mapped_column(String(300))
    city: Mapped[str | None] = mapped_column(String(120))
    lat: Mapped[float | None] = mapped_column(Float)
    lng: Mapped[float | None] = mapped_column(Float)
    scheduled_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    scheduled_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    assigned: Mapped[list | None] = mapped_column(NullableJSONType)
    technician: Mapped[str | None] = mapped_column(String(120))
    zuper_created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    zuper_updated_at: Mapped[str | None] = mapped_column(String(40))
    is_open: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    # Notes (read when the job changes, and every pass while it has a visit today).
    notes_read_for: Mapped[str | None] = mapped_column(String(40))
    notes_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    last_note_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Pictures posted on the visit DAY (America/New_York date in `photo_day`).
    photo_day: Mapped[str | None] = mapped_column(String(10))
    photos_today: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    first_photo_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_photo_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_photo_by: Mapped[str | None] = mapped_column(String(120))
    # The LAST VISIT's pictures, kept past midnight (review 2026-10-01): "the visit is done,
    # call the customer" must outlive the day the pictures were posted. Never reset by a day.
    visit_photo_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    visit_photo_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    visit_photo_by: Mapped[str | None] = mapped_column(String(120))
    # The job's own fields as Zuper shows them ({label: value}), from the whole job — what the
    # AI compares a call against (phase 2).
    fields: Mapped[dict | None] = mapped_column(NullableJSONType)
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DispatchCall(Base):
    """A call made or taken inside Zuper (Zuper Connect), as its call history lists it. The
    Quo calls are already in the CRM (conversation_events); these are the other half."""
    __tablename__ = "dispatch_calls"
    id: Mapped[int] = mapped_column(primary_key=True)
    call_uid: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    occurred_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    direction: Mapped[str | None] = mapped_column(String(20))
    status: Mapped[str | None] = mapped_column(String(30))
    duration_seconds: Mapped[int | None] = mapped_column(Integer)
    number: Mapped[str | None] = mapped_column(String(20), index=True)
    staff_name: Mapped[str | None] = mapped_column(String(120))
    job_uids: Mapped[list | None] = mapped_column(NullableJSONType)
    # Zuper's own summary of the recording; it arrives some time after the call ends.
    summary: Mapped[str | None] = mapped_column(Text)
    # Our own transcript of the recording (2026-10-19, the auto-reply): made only for a customer
    # the auto-reply is about to answer, never in bulk. "" = tried and there was nothing to hear.
    transcript: Mapped[str | None] = mapped_column(Text)


class DispatchNote(Base):
    """A note on a Zuper job, kept as text (2026-10-08) so the assistant can read what a
    technician dictated on site. Read with the job (reader.read_jobs); never written to Zuper."""
    __tablename__ = "dispatch_notes"
    id: Mapped[int] = mapped_column(primary_key=True)
    note_uid: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    job_uid: Mapped[str] = mapped_column(String(64), index=True)
    job_number: Mapped[str | None] = mapped_column(String(40))
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    by_name: Mapped[str | None] = mapped_column(String(120))
    note_type: Mapped[str | None] = mapped_column(String(30))
    text: Mapped[str | None] = mapped_column(Text)
    attachments: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    removed: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())


class DispatchPlan(Base):
    """A week plan as it was made (2026-10-08): what was asked and what came out, so the chat,
    the calendar and the Excel show the SAME plan. A draft: nothing in it is booked. Read by
    the person who made it and an ADMIN."""
    __tablename__ = "dispatch_plans"
    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now(), index=True)
    created_by_id: Mapped[int | None] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(20), default="page", server_default="page")
    params: Mapped[dict | None] = mapped_column(NullableJSONType)
    result: Mapped[dict | None] = mapped_column(NullableJSONType)


class DispatchAvailability(Base):
    """What a customer said about when they can or cannot have the visit (2026-10-08), read by
    the AI from ALL their calls and texts and kept, with the quotes, so every plan respects it:
    "I'm away next week", "only after 3 PM", "not Tuesdays".

    `limits` = {not_before, blocked: [{from, to}], only_days, not_days, after, before,
    technician} (dates ISO, days Mon..Sat, times HH:MM). Re-read only when the customer's
    calls and texts change (`fingerprint`). An office correction (`source` = "office") stands
    until the office clears it; new messages after it only flag `newer_messages`."""
    __tablename__ = "dispatch_availability"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_uid: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    job_number: Mapped[str | None] = mapped_column(String(40))
    limits: Mapped[dict | None] = mapped_column(NullableJSONType)
    summary: Mapped[str | None] = mapped_column(Text)
    evidence: Mapped[list | None] = mapped_column(NullableJSONType)
    confidence: Mapped[str | None] = mapped_column(String(10))
    source: Mapped[str] = mapped_column(String(10), default="ai", server_default="ai")
    fingerprint: Mapped[str | None] = mapped_column(String(80))
    newer_messages: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    model: Mapped[str | None] = mapped_column(String(120))
    error: Mapped[str | None] = mapped_column(String(500))
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    edited_by_id: Mapped[int | None] = mapped_column(Integer)
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DispatchActivity(Base):
    """One line of Zuper's account activity log (GET /activities/recent): who moved,
    rescheduled, assigned or DELETED what, and when (2026-10-08). Append-only.

    `automatic` marks a line our own scripts wrote (via API_KEY): the key belongs to a person's
    login, so Zuper shows those lines under that person's name (verified live 2026-10-08)."""
    __tablename__ = "dispatch_activity"
    id: Mapped[int] = mapped_column(primary_key=True)
    activity_uid: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    user_name: Mapped[str | None] = mapped_column(String(120))
    user_uid: Mapped[str | None] = mapped_column(String(64))
    activity_type: Mapped[str | None] = mapped_column(String(30))
    module: Mapped[str | None] = mapped_column(String(40))
    message: Mapped[str | None] = mapped_column(Text)
    job_uid: Mapped[str | None] = mapped_column(String(64), index=True)
    job_number: Mapped[str | None] = mapped_column(String(40))
    # Where the change came from, as Zuper records it (metadata.request_source.type): WEB_APP
    # (the office), zuper_v3_android / zuper_v3_ios (the field app), API_KEY (our scripts).
    via: Mapped[str | None] = mapped_column(String(40))
    automatic: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    meta: Mapped[dict | None] = mapped_column(NullableJSONType)


class DispatchItem(Base):
    """One thing the office has to do, as the rules found it. `key` names the evidence (the
    job and the event that caused it), so the same evidence is one item however often it is
    seen, and new evidence is a new item. open -> done | wrong (staff) | resolved (the
    rules stopped finding it, e.g. Zuper was updated)."""
    __tablename__ = "dispatch_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    kind: Mapped[str] = mapped_column(String(40))
    queue: Mapped[str] = mapped_column(String(30), index=True)
    job_uid: Mapped[str | None] = mapped_column(String(64), index=True)
    job_number: Mapped[str | None] = mapped_column(String(40))
    board: Mapped[str | None] = mapped_column(String(120))
    phone: Mapped[str | None] = mapped_column(String(20))
    title: Mapped[str] = mapped_column(String(300))
    why: Mapped[str | None] = mapped_column(Text)
    todo: Mapped[str | None] = mapped_column(Text)
    evidence: Mapped[dict | None] = mapped_column(NullableJSONType)
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    urgent: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    state: Mapped[str] = mapped_column(String(20), default="open", server_default="open",
                                       index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_by_id: Mapped[int | None] = mapped_column(Integer)
    close_note: Mapped[str | None] = mapped_column(Text)
    # Phase 2: the AI's explanation — {zuper_steps: [...], say, note, confidence} — written once
    # per item, or why it could not be (`ai_error`).
    ai: Mapped[dict | None] = mapped_column(NullableJSONType)
    ai_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ai_error: Mapped[str | None] = mapped_column(Text)


class DispatchEvent(Base):
    """An alert the Dispatch page has already rung, by key — so a bell rings once."""
    __tablename__ = "dispatch_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    kind: Mapped[str] = mapped_column(String(40))
    job_uid: Mapped[str | None] = mapped_column(String(64))
    # False when it was recorded without ringing (the first pass after a deploy).
    rang: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())


class DispatchState(Base):
    """The reader's heartbeat (one row)."""
    __tablename__ = "dispatch_state"
    id: Mapped[int] = mapped_column(primary_key=True)
    seeded: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    last_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    last_error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    calls_read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_counts: Mapped[dict | None] = mapped_column(NullableJSONType)


class DispatchSettings(Base):
    """The Dispatch page's own settings (one row): the AI that explains items (phase 2) and the
    booking rules. AI is OFF until an ADMIN picks a connection and switches it on."""
    __tablename__ = "dispatch_settings"
    id: Mapped[int] = mapped_column(primary_key=True)
    ai_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    connection_id: Mapped[int | None] = mapped_column(Integer)
    model: Mapped[str] = mapped_column(String(120), default="gpt-6-luna",
                                       server_default="gpt-6-luna")
    daily_cap: Mapped[int] = mapped_column(Integer, default=300, server_default="300")
    # [{name, does: [inspection, repair], prefers, days: [0..5], start "07:30", end "17:00",
    #   max, home: [lat, lng] | null}] — None = the owner's defaults (dispatch/booking.py).
    technicians: Mapped[list | None] = mapped_column(NullableJSONType)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_by_id: Mapped[int | None] = mapped_column(Integer)
    # Phase 3 (2026-10-01): "let the agent make the change in Zuper". ALL OFF by default; an
    # ADMIN turns one on with a typed confirmation, every flip is a dispatch_write_log row, and
    # none of them writes anything unless the server's DISPATCH_ZUPER_WRITES is on as well.
    writes_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    write_fields: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    write_address: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    write_note: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    write_booking: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    write_stage: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # The auto-reply (2026-10-19, app/autoreply): a polite text to a customer whose Zuper text
    # or missed call sat unanswered. OFF by default, and while `autoreply_test_only` (the
    # default) it answers ONLY the test customers in autoreply/config.TEST_CUSTOMERS. The
    # server's ZUPER_AUTOREPLY_ENABLED is the second key. `autoreply_enabled_at` is when it was
    # last switched on: nothing that started waiting before it is ever answered (the backlog).
    autoreply_enabled: Mapped[bool] = mapped_column(Boolean, default=False,
                                                    server_default=false())
    autoreply_enabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    autoreply_test_only: Mapped[bool] = mapped_column(Boolean, default=True,
                                                      server_default=true())
    autoreply_daily_cap: Mapped[int] = mapped_column(Integer, default=30, server_default="30")
    autoreply_connection_id: Mapped[int | None] = mapped_column(Integer)
    autoreply_model: Mapped[str | None] = mapped_column(String(120))
    # The connection that transcribes Zuper call recordings (an OpenAI one). None = summaries
    # only, no transcripts.
    autoreply_transcribe_connection_id: Mapped[int | None] = mapped_column(Integer)
    # Its heartbeat: when the last pass ran and what stopped it, if anything.
    autoreply_last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    autoreply_last_error: Mapped[str | None] = mapped_column(Text)


class DispatchSuggestion(Base):
    """A change the AI believes Zuper needs — a job field, the job address, a note — with the
    evidence. Approve means "correct, I'll do it in Zuper", Wrong counts against the AI. It
    closes itself (`done_in_zuper`) when Zuper shows the value. Phase 3: a person may tell the
    agent to apply it (dispatch/writes.py) — only when the server and an ADMIN allow it."""
    __tablename__ = "dispatch_suggestions"
    id: Mapped[int] = mapped_column(primary_key=True)
    item_id: Mapped[int | None] = mapped_column(Integer, index=True)
    job_uid: Mapped[str] = mapped_column(String(64), index=True)
    job_number: Mapped[str | None] = mapped_column(String(40))
    board: Mapped[str | None] = mapped_column(String(120))
    # field | address | note
    kind: Mapped[str] = mapped_column(String(20))
    field: Mapped[str] = mapped_column(String(200))
    current: Mapped[str | None] = mapped_column(Text)
    proposed: Mapped[str] = mapped_column(Text)
    evidence: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(20), default="explain", server_default="explain")
    # open | approved | wrong | done_in_zuper | applied | apply_failed (phase 3: the agent
    # made the change / tried and could not confirm it — never retried by itself)
    state: Mapped[str] = mapped_column(String(20), default="open", server_default="open",
                                       index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by_id: Mapped[int | None] = mapped_column(Integer)
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    applied_by_id: Mapped[int | None] = mapped_column(Integer)
    apply_result: Mapped[str | None] = mapped_column(Text)


class DispatchWriteLog(Base):
    """Everything about the Dispatch page changing Zuper (phase 3, 2026-10-01), one row each:
    a switch flipped (who, old -> new) and every change the agent was told to make (what was
    sent, whether Zuper then showed it, the sentence the office read). Never updated, never
    deleted — it is the record of what the CRM did to the business's source of truth."""
    __tablename__ = "dispatch_write_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now(), index=True)
    user_id: Mapped[int | None] = mapped_column(Integer)
    # switch | field | address | note | booking | stage
    action: Mapped[str] = mapped_column(String(20))
    # a switch's name, or the job field / stage / "visit" the change was about
    target: Mapped[str | None] = mapped_column(String(200))
    old_value: Mapped[str | None] = mapped_column(Text)
    new_value: Mapped[str | None] = mapped_column(Text)
    job_uid: Mapped[str | None] = mapped_column(String(64), index=True)
    job_number: Mapped[str | None] = mapped_column(String(40))
    suggestion_id: Mapped[int | None] = mapped_column(Integer)
    # ok | failed | refused (nothing sent) | None for a switch
    result: Mapped[str | None] = mapped_column(String(20))
    sentence: Mapped[str | None] = mapped_column(Text)


class DispatchAiRun(Base):
    """One request to the AI provider from the Dispatch page — the daily cap counts these."""
    __tablename__ = "dispatch_ai_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(20))           # explain | chat
    item_id: Mapped[int | None] = mapped_column(Integer)
    user_id: Mapped[int | None] = mapped_column(Integer)
    model: Mapped[str | None] = mapped_column(String(120))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    output_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    ok: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now(), index=True)


class AutoReply(Base):
    """One decision of the auto-reply (2026-10-19, app/autoreply) about one unanswered stretch
    of a Zuper Connect conversation: the text it sent, or why it sent nothing.

    `(conversation_uid, trigger_uid)` is UNIQUE — the message that opened the stretch — so a
    stretch is answered at most once, whatever crashes or races in between. A row is written
    (state "sending") BEFORE the send and committed, so a crash after Zuper accepted the text
    can never lead to a second one."""
    __tablename__ = "autoreply_log"
    __table_args__ = (UniqueConstraint("conversation_uid", "trigger_uid",
                                       name="uq_autoreply_stretch"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_uid: Mapped[str] = mapped_column(String(64), index=True)
    trigger_uid: Mapped[str] = mapped_column(String(64))
    trigger_kind: Mapped[str] = mapped_column(String(20))     # text | missed_call | voicemail
    trigger_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    customer_uid: Mapped[str | None] = mapped_column(String(64), index=True)
    customer_name: Mapped[str | None] = mapped_column(String(200))
    phone: Mapped[str | None] = mapped_column(String(10), index=True)   # last ten digits
    job_uid: Mapped[str | None] = mapped_column(String(64))
    job_number: Mapped[str | None] = mapped_column(String(40))
    # sending | sent | failed | skipped. "sending" left behind = a crash mid-send: never retried.
    state: Mapped[str] = mapped_column(String(12))
    reason: Mapped[str | None] = mapped_column(Text)
    reply: Mapped[str | None] = mapped_column(Text)
    after_hours: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    upset: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    needs_person: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # "model" (written by the AI) | "template" (the fixed wording: AI unavailable or refused)
    written_by: Mapped[str | None] = mapped_column(String(12))
    model: Mapped[str | None] = mapped_column(String(120))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    output_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    message_uid: Mapped[str | None] = mapped_column(String(64))  # Zuper's id of what we sent
    note_state: Mapped[str | None] = mapped_column(String(12))   # added | failed | no_job
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now(), index=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)


class DispatchChat(Base):
    """One conversation with the Dispatch assistant (2026-10-01). Kept for good: a "deleted"
    chat is only `archived` (hidden from its owner's list) so the owner can review how the
    assistant answers and improve it."""
    __tablename__ = "dispatch_chats"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(Integer, index=True)
    title: Mapped[str] = mapped_column(String(200), default="New chat",
                                       server_default="New chat")
    archived: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now(), index=True)


class DispatchChatMessage(Base):
    """A message in a Dispatch chat: the person's question, or the assistant's answer with
    every tool it used to get there (`steps`: tool, args, result), its model and tokens, and
    the person's thumbs up / down (`rating`, `feedback_note`)."""
    __tablename__ = "dispatch_chat_messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    chat_id: Mapped[int] = mapped_column(Integer, index=True)
    role: Mapped[str] = mapped_column(String(20))              # user | assistant
    content: Mapped[str] = mapped_column(Text)
    steps: Mapped[list | None] = mapped_column(NullableJSONType)
    suggestion_ids: Mapped[list | None] = mapped_column(NullableJSONType)
    error: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    model: Mapped[str | None] = mapped_column(String(120))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    output_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # Files the answer produced for download (a comparison workbook): [{label, url}].
    downloads: Mapped[list | None] = mapped_column(NullableJSONType)
    rating: Mapped[int | None] = mapped_column(Integer)            # 1 | -1
    feedback_note: Mapped[str | None] = mapped_column(Text)
    feedback_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())


class DispatchChatFile(Base):
    """A spreadsheet uploaded into a Dispatch chat (2026-10-01): kept with the chat, read from
    top to bottom (dispatch/sheets.py) and compared with Zuper (dispatch/compare.py). Only the
    parsed rows are kept, not the file."""
    __tablename__ = "dispatch_chat_files"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(Integer, index=True)
    chat_id: Mapped[int | None] = mapped_column(Integer, index=True)
    message_id: Mapped[int | None] = mapped_column(Integer, index=True)
    filename: Mapped[str] = mapped_column(String(255))
    size: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    total_rows: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    sheets: Mapped[list] = mapped_column(JSONType)          # [{name, columns, rows: [...]}]
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())


class ReminderSettings(Base):
    """Appointment reminder texts from Zuper's job status (app/reminders, 2026-10-08): the
    ADMIN's switch and the heartbeat (one row). `mode` is off | test | on; nothing is sent
    unless ZUPER_REMINDERS_ENABLED is also set on the server."""
    __tablename__ = "reminder_settings"
    id: Mapped[int] = mapped_column(primary_key=True)
    mode: Mapped[str] = mapped_column(String(10), default="off", server_default="off")
    # The "inspection report submitted to AHS" text (2026-10-09): its own off | test | on.
    ahs_submitted_mode: Mapped[str] = mapped_column(String(10), default="off",
                                                    server_default="off")
    # "AHS authorized the repair" (2026-10-09): its own off | test | on.
    ahs_approved_mode: Mapped[str] = mapped_column(String(10), default="off",
                                                   server_default="off")
    # When the remembered columns (reminder_stage_watch) were last brought up to date.
    stage_watch_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # {kind: ISO time} — when each column text last ran. A kind switched on, or idle 30+ min,
    # has no recent time, so its next pass only records (nobody already there is texted).
    stage_watch_kinds: Mapped[dict | None] = mapped_column(NullableJSONType)
    # Test mode texts only these numbers (last ten digits); the rest are recorded "would send".
    test_numbers: Mapped[list | None] = mapped_column(NullableJSONType)
    # {"day_before": {"en": ..., "es": ...}, "four_hour": {...}} — a missing one is the default.
    templates: Mapped[dict | None] = mapped_column(NullableJSONType)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_by: Mapped[int | None] = mapped_column(Integer)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    last_error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_counts: Mapped[dict | None] = mapped_column(NullableJSONType)


class AppointmentReminder(Base):
    """One reminder decision, written BEFORE the text is handed over and never retried: its
    unique `key` (job + visit start + kind) is what makes a reminder go out at most once, and a
    rescheduled visit is a new key. Never deleted."""
    __tablename__ = "appointment_reminders"
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    job_uid: Mapped[str] = mapped_column(String(64), index=True)
    job_number: Mapped[str | None] = mapped_column(String(40))
    board: Mapped[str | None] = mapped_column(String(120))
    status: Mapped[str | None] = mapped_column(String(120))     # the Zuper column at the time
    kind: Mapped[str] = mapped_column(String(20))               # day_before | four_hour
    visit_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    phone: Mapped[str | None] = mapped_column(String(10))
    language: Mapped[str | None] = mapped_column(String(2))
    # sending | sent | refused | failed | suppressed | skipped | would_send
    state: Mapped[str] = mapped_column(String(20), index=True)
    reason: Mapped[str | None] = mapped_column(Text)
    body: Mapped[str | None] = mapped_column(Text)
    contact_id: Mapped[int | None] = mapped_column(Integer)
    number_thread_id: Mapped[int | None] = mapped_column(Integer)
    event_id: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now(), index=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ReminderStageWatch(Base):
    """The column each AHS - Inspection job was in at the last pass, so a MOVE into "Submit To
    AHS…" / "Awaiting AHS Decision" can be told from a job that was already there."""
    __tablename__ = "reminder_stage_watch"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_uid: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    board: Mapped[str | None] = mapped_column(String(120))
    status: Mapped[str | None] = mapped_column(String(120))
    seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())


class CustomerLanguage(Base):
    """The language a customer is texted in, per phone number (last ten digits): worked out from
    what they wrote and said to us (`source` auto), or set by a person (`manual`, never
    overwritten). No row = English."""
    __tablename__ = "customer_languages"
    id: Mapped[int] = mapped_column(primary_key=True)
    phone_key: Mapped[str] = mapped_column(String(10), unique=True, index=True)
    language: Mapped[str] = mapped_column(String(2), default="en", server_default="en")
    source: Mapped[str] = mapped_column(String(10), default="auto", server_default="auto")
    # {"es": n, "en": n} — how many texts / calls read as each language.
    evidence: Mapped[dict | None] = mapped_column(NullableJSONType)
    set_by: Mapped[int | None] = mapped_column(Integer)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())


class ReminderSwitchLog(Base):
    """Every change to the reminder settings: who, when, what, old -> new. Never deleted."""
    __tablename__ = "reminder_switch_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now(), index=True)
    user_id: Mapped[int | None] = mapped_column(Integer)
    field: Mapped[str] = mapped_column(String(40))
    old_value: Mapped[str | None] = mapped_column(Text)
    new_value: Mapped[str | None] = mapped_column(Text)


# ---- the agent registry, 2026-10-21 (app/registry) ------------------------------------
#
# Every bot and automation in one list, each with a scope of work. WHAT an entry is (its
# purpose, channels, never-list, the actions it can take) is code: `registry/catalog.py`.
# What a person DECIDED about it is here: which of the ten roles it belongs to, who answers
# for it, its spending cap, whether it is a test agent, and the level of each action.

class AgentRegistryEntry(Base):
    """A person's settings for one registry entry. No row = the catalog's defaults."""
    __tablename__ = "agent_registry"
    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    role: Mapped[int | None] = mapped_column(Integer)
    owner_user_id: Mapped[int | None] = mapped_column(Integer)
    is_test: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # Micro-dollars a New York day. NULL = no cap of its own (the overall cap still applies).
    daily_cap_micros: Mapped[int | None] = mapped_column(Integer)
    notes: Mapped[str | None] = mapped_column(Text)
    # The entry's own settings, when its catalog entry declares some (2026-10-21: the call
    # follow-up's wait, wording, caller ID, test numbers). NULL = the catalog's defaults.
    config: Mapped[dict | None] = mapped_column(NullableJSONType)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_by_id: Mapped[int | None] = mapped_column(Integer)


class AgentPermission(Base):
    """The level one action of one entry is at: never | shadow | approve | auto. No row = the
    catalog's default. Changed only by an ADMIN; every change is an AgentRegistryLog row."""
    __tablename__ = "agent_permissions"
    __table_args__ = (UniqueConstraint("entry_key", "action", name="uq_agent_permission"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    entry_key: Mapped[str] = mapped_column(String(80), index=True)
    action: Mapped[str] = mapped_column(String(40))
    level: Mapped[str] = mapped_column(String(12))
    changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())
    changed_by_id: Mapped[int | None] = mapped_column(Integer)
    reason: Mapped[str | None] = mapped_column(Text)


class AgentRegistryLog(Base):
    """Append-only: every change a person made in the registry, and every failure alert it
    raised. Never updated, never deleted."""
    __tablename__ = "agent_registry_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now(), index=True)
    entry_key: Mapped[str] = mapped_column(String(80), index=True)
    user_id: Mapped[int | None] = mapped_column(Integer)
    # level | role | owner | test | cap | notes | overall_cap | failure | cap_reached
    what: Mapped[str] = mapped_column(String(20))
    target: Mapped[str | None] = mapped_column(String(80))
    old_value: Mapped[str | None] = mapped_column(Text)
    new_value: Mapped[str | None] = mapped_column(Text)
    reason: Mapped[str | None] = mapped_column(Text)


class CallFollowup(Base):
    """The call follow-up (2026-10-21, app/followup): one row per team call to a customer that
    went unanswered and that the agent is following up — the text, then the AI call. Unique on
    the call that started it, so a pass can never act on it twice. Never deleted."""
    __tablename__ = "call_followups"
    id: Mapped[int] = mapped_column(primary_key=True)
    trigger_key: Mapped[str] = mapped_column(String(160), unique=True)
    phone: Mapped[str] = mapped_column(String(10), index=True)
    trigger_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    trigger_source: Mapped[str | None] = mapped_column(String(20))   # Quo | Zuper | CRM line
    staff: Mapped[str | None] = mapped_column(String(120))
    customer_uid: Mapped[str | None] = mapped_column(String(64))
    customer_name: Mapped[str | None] = mapped_column(String(200))
    job_uid: Mapped[str | None] = mapped_column(String(64))
    job_number: Mapped[str | None] = mapped_column(String(40))
    # open | done | skipped | expired
    state: Mapped[str] = mapped_column(String(12), default="open", server_default="open",
                                       index=True)
    reason: Mapped[str | None] = mapped_column(Text)
    text_body: Mapped[str | None] = mapped_column(Text)
    # shadow | sending | sent | failed | skipped
    text_state: Mapped[str | None] = mapped_column(String(12))
    text_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # shadow | requested | failed | skipped
    call_state: Mapped[str | None] = mapped_column(String(12))
    call_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    call_ref: Mapped[str | None] = mapped_column(String(64))
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now(), index=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class InspectionCheck(Base):
    """The inspection-documentation agent (2026-10-21, app/inspection_docs): one row per finished
    visit it checked - what was found and where, what is missing, the Dispatch item it raised,
    the text and the call to the technician. Unique per job, day and visit kind. Never deleted."""
    __tablename__ = "inspection_checks"
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(160), unique=True)
    job_uid: Mapped[str] = mapped_column(String(64), index=True)
    job_number: Mapped[str | None] = mapped_column(String(40))
    board: Mapped[str | None] = mapped_column(String(120))
    customer_name: Mapped[str | None] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(12))                  # inspection | repair
    visit_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    technician: Mapped[str | None] = mapped_column(String(120))
    tech_phone: Mapped[str | None] = mapped_column(String(10))
    # waiting | documented | flagged | resolved | expired
    state: Mapped[str] = mapped_column(String(12), default="waiting", server_default="waiting",
                                       index=True)
    missing: Mapped[list | None] = mapped_column(NullableJSONType)
    found: Mapped[dict | None] = mapped_column(NullableJSONType)
    photos: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    videos: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    item_id: Mapped[int | None] = mapped_column(Integer)
    text_state: Mapped[str | None] = mapped_column(String(12))     # shadow|sent|failed|skipped
    text_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    text_body: Mapped[str | None] = mapped_column(Text)
    call_state: Mapped[str | None] = mapped_column(String(12))     # shadow|requested|failed|skipped
    call_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    call_ref: Mapped[str | None] = mapped_column(String(64))
    note: Mapped[str | None] = mapped_column(Text)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now(), index=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class InspectionReport(Base):
    """The post-inspection report (2026-10-21, app/inspection_report): a DRAFT for the office to
    review - the pictures the vision model picked (copies in the CRM's media store), their
    captions, a title, a summary and findings. "Approved" means a person checked it; nothing is
    sent to anyone. One per job and visit day. Never deleted."""
    __tablename__ = "inspection_reports"
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(160), unique=True)
    job_uid: Mapped[str] = mapped_column(String(64), index=True)
    job_number: Mapped[str | None] = mapped_column(String(40))
    customer_name: Mapped[str | None] = mapped_column(String(200))
    address: Mapped[str | None] = mapped_column(String(300))
    board: Mapped[str | None] = mapped_column(String(120))
    visit_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    technician: Mapped[str | None] = mapped_column(String(120))
    language: Mapped[str] = mapped_column(String(2), default="en", server_default="en")
    title: Mapped[str | None] = mapped_column(String(200))
    summary: Mapped[str | None] = mapped_column(Text)
    findings: Mapped[list | None] = mapped_column(NullableJSONType)
    # [{sha, caption, taken_at}] in report order; `candidates` = every picture it looked at.
    photos: Mapped[list | None] = mapped_column(NullableJSONType)
    candidates: Mapped[list | None] = mapped_column(NullableJSONType)
    # The approved guides shown at the end (2026-10-22): keys of inspection_report/guides.py.
    guides: Mapped[list | None] = mapped_column(NullableJSONType)
    # building | draft | approved | discarded | failed
    state: Mapped[str] = mapped_column(String(12), default="building",
                                       server_default="building", index=True)
    error: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(String(120))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    output_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    cost_micros: Mapped[int | None] = mapped_column(Integer)
    item_id: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now(), index=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_by_id: Mapped[int | None] = mapped_column(Integer)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TechBriefing(Base):
    """The field technician briefing (2026-10-21, app/tech_briefing): ONE day-before text per
    technician and day - tomorrow's visits with what was found and what to bring. Recorded
    before it is sent; never re-sent. Never deleted."""
    __tablename__ = "tech_briefings"
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(200), unique=True)
    technician: Mapped[str] = mapped_column(String(120))
    phone: Mapped[str | None] = mapped_column(String(10))
    brief_date: Mapped[date] = mapped_column(Date, index=True)
    job_numbers: Mapped[list | None] = mapped_column(NullableJSONType)
    body: Mapped[str | None] = mapped_column(Text)
    # building | shadow | sending | sent | failed | skipped
    state: Mapped[str] = mapped_column(String(12), default="building", server_default="building")
    note: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(String(120))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    output_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now(), index=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# ---- payments & collections, 2026-10-21 (app/payments) ----------------------------------
# What a customer agreed to pay and when, whether each part was paid, the proof, what the
# agent suggests from Zuper and from customers' screenshots, and every change (for Undo).
# Money in cents, as integers. Nothing here is written to Zuper.

class PaymentAgreement(Base):
    __tablename__ = "payment_agreements"
    id: Mapped[int] = mapped_column(primary_key=True)
    contact_id: Mapped[int | None] = mapped_column(Integer, index=True)
    opportunity_id: Mapped[int | None] = mapped_column(Integer)
    job_uid: Mapped[str | None] = mapped_column(String(64), index=True)
    job_number: Mapped[str | None] = mapped_column(String(40))
    board: Mapped[str | None] = mapped_column(String(120))
    customer_name: Mapped[str | None] = mapped_column(String(200))
    phone: Mapped[str | None] = mapped_column(String(10), index=True)
    quoted_cents: Mapped[int | None] = mapped_column(Integer)      # None = not quoted
    agreed_cents: Mapped[int | None] = mapped_column(Integer)      # None = not agreed yet
    description: Mapped[str | None] = mapped_column(Text)
    terms: Mapped[str | None] = mapped_column(String(300))
    # quoted | agreed | collecting | paid | cancelled
    state: Mapped[str] = mapped_column(String(12), default="quoted", server_default="quoted",
                                       index=True)
    notes: Mapped[str | None] = mapped_column(Text)
    created_by_id: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PaymentMilestone(Base):
    __tablename__ = "payment_milestones"
    id: Mapped[int] = mapped_column(primary_key=True)
    agreement_id: Mapped[int] = mapped_column(Integer, index=True)
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    label: Mapped[str] = mapped_column(String(120))
    amount_cents: Mapped[int] = mapped_column(Integer)
    # before_start | after_completion | on_date
    due_rule: Mapped[str] = mapped_column(String(20), default="on_date", server_default="on_date")
    due_on: Mapped[date | None] = mapped_column(Date)
    # pending | paid | waived
    state: Mapped[str] = mapped_column(String(10), default="pending", server_default="pending")
    paid_cents: Mapped[int | None] = mapped_column(Integer)
    paid_on: Mapped[date | None] = mapped_column(Date)
    method: Mapped[str | None] = mapped_column(String(60))
    marked_by_id: Mapped[int | None] = mapped_column(Integer)
    # manual | chat | zuper | screenshot
    source: Mapped[str | None] = mapped_column(String(12))
    reminders_sent: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    last_reminded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PaymentProof(Base):
    __tablename__ = "payment_proofs"
    id: Mapped[int] = mapped_column(primary_key=True)
    agreement_id: Mapped[int] = mapped_column(Integer, index=True)
    milestone_id: Mapped[int | None] = mapped_column(Integer)
    message_attachment_id: Mapped[int | None] = mapped_column(Integer, unique=True)
    sha: Mapped[str | None] = mapped_column(String(64))
    content_type: Mapped[str | None] = mapped_column(String(40))
    ai_reading: Mapped[dict | None] = mapped_column(NullableJSONType)
    # to_review | accepted | rejected | not_payment
    state: Mapped[str] = mapped_column(String(12), default="to_review",
                                       server_default="to_review")
    created_by_id: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())


class PaymentSuggestion(Base):
    __tablename__ = "payment_suggestions"
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(160), unique=True)     # the evidence, once
    agreement_id: Mapped[int] = mapped_column(Integer, index=True)
    milestone_id: Mapped[int | None] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(12))                # zuper | screenshot
    amount_cents: Mapped[int | None] = mapped_column(Integer)
    paid_on: Mapped[date | None] = mapped_column(Date)
    evidence: Mapped[str | None] = mapped_column(Text)
    proof_id: Mapped[int | None] = mapped_column(Integer)
    # open | accepted | dismissed
    state: Mapped[str] = mapped_column(String(10), default="open", server_default="open",
                                       index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())
    decided_by_id: Mapped[int | None] = mapped_column(Integer)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PaymentChange(Base):
    """Append-only: every change to an agreement or its milestones, with the values before and
    after, so the latest one can be undone. Never deleted."""
    __tablename__ = "payment_changes"
    id: Mapped[int] = mapped_column(primary_key=True)
    agreement_id: Mapped[int] = mapped_column(Integer, index=True)
    user_id: Mapped[int | None] = mapped_column(Integer)
    via: Mapped[str] = mapped_column(String(12))                   # page | chat | suggestion
    summary: Mapped[str] = mapped_column(Text)
    before: Mapped[dict | None] = mapped_column(NullableJSONType)
    after: Mapped[dict | None] = mapped_column(NullableJSONType)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now(), index=True)
    undone_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    undone_by_id: Mapped[int | None] = mapped_column(Integer)


class PaymentChatMessage(Base):
    __tablename__ = "payment_chat_messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(Integer, index=True)
    role: Mapped[str] = mapped_column(String(10))                  # user | assistant
    text: Mapped[str] = mapped_column(Text)
    steps: Mapped[list | None] = mapped_column(NullableJSONType)
    change_ids: Mapped[list | None] = mapped_column(NullableJSONType)
    error: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now(), index=True)


# ---- insights (agent #10), 2026-10-22 (app/insights) -------------------------------------
# What the conversations say (one AI reading per call / text, each tag with its exact quote),
# the daily KPI snapshot for trends, and the KPIs a person pinned from "Ask".

class ConversationRead(Base):
    """A call or text the tagger has read - so it is read ONCE."""
    __tablename__ = "conversation_reads"
    id: Mapped[int] = mapped_column(primary_key=True)
    source_ref: Mapped[str] = mapped_column(String(120), unique=True)
    read_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())
    tags: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class ConversationSignal(Base):
    __tablename__ = "conversation_signals"
    __table_args__ = (UniqueConstraint("source_ref", "tag", name="uq_signal_source_tag"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(String(20))             # quo | crm_line | zuper_connect
    source_ref: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(10))               # call | text
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    phone: Mapped[str | None] = mapped_column(String(10), index=True)
    inbound: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    job_uid: Mapped[str | None] = mapped_column(String(64), index=True)
    job_number: Mapped[str | None] = mapped_column(String(40))
    board: Mapped[str | None] = mapped_column(String(120))
    customer_name: Mapped[str | None] = mapped_column(String(200))
    technician: Mapped[str | None] = mapped_column(String(120))
    # still_leaking | callback_request | complaint | upsell_interest | payment_issue | praise |
    # schedule_change
    tag: Mapped[str] = mapped_column(String(30), index=True)
    quote: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())


class InsightSnapshot(Base):
    __tablename__ = "insight_snapshots"
    id: Mapped[int] = mapped_column(primary_key=True)
    day: Mapped[date] = mapped_column(Date, unique=True)
    values: Mapped[dict | None] = mapped_column(NullableJSONType)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())


class InsightSavedKpi(Base):
    """A KPI a person asked for and pinned: the tool call, recomputed live on every view."""
    __tablename__ = "insight_saved_kpis"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    spec: Mapped[dict] = mapped_column(JSONType)
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_by_id: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())


class ReviewRequest(Base):
    """Agent #9, Reviews & QC (2026-10-22, app/reviews): one finished job's satisfaction check.
    Recorded BEFORE each text or call is sent, never retried. `state`:
    planned | asked | improve | needs_person | done | no_reply | skipped."""
    __tablename__ = "review_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_uid: Mapped[str] = mapped_column(String(64), unique=True)
    job_number: Mapped[str | None] = mapped_column(String(40))
    board: Mapped[str | None] = mapped_column(String(120))
    customer_uid: Mapped[str | None] = mapped_column(String(64))
    customer_name: Mapped[str | None] = mapped_column(String(200))
    phone: Mapped[str | None] = mapped_column(String(20), index=True)
    technician: Mapped[str | None] = mapped_column(String(120))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    state: Mapped[str] = mapped_column(String(20), index=True)
    reason: Mapped[str | None] = mapped_column(String(300))
    asked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    asked_body: Mapped[str | None] = mapped_column(Text)
    # sending | sent | shadow | failed
    asked_state: Mapped[str | None] = mapped_column(String(20))
    score: Mapped[int | None] = mapped_column(Integer)
    reply: Mapped[str | None] = mapped_column(Text)
    replied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    leak: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    improve: Mapped[str | None] = mapped_column(Text)
    link_sent: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # every text after the first, oldest first: [{"at", "body", "state"}]
    texts: Mapped[list | None] = mapped_column(NullableJSONType)
    seen_uids: Mapped[list | None] = mapped_column(NullableJSONType)
    call_state: Mapped[str | None] = mapped_column(String(20))
    call_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    item_id: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())


class WeatherPoint(Base):
    """A job's spot on the National Weather Service's map (2026-10-22, app/weather): its 2.5 km
    forecast grid and its forecast / county zones (which official alerts name). Looked up once
    per rounded position and kept."""
    __tablename__ = "weather_points"
    id: Mapped[int] = mapped_column(primary_key=True)
    point_key: Mapped[str] = mapped_column(String(40), unique=True)
    lat: Mapped[float] = mapped_column(Float)
    lng: Mapped[float] = mapped_column(Float)
    grid_url: Mapped[str | None] = mapped_column(String(300))
    zones: Mapped[list | None] = mapped_column(NullableJSONType)
    error: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())


class WeatherGrid(Base):
    """One NWS forecast grid's hourly forecast: {"<UTC hour ISO>": [rain chance %, rain mm]},
    the last 48 hours kept as they pass. `nws_updated_at` is when the NWS made the forecast."""
    __tablename__ = "weather_grids"
    id: Mapped[int] = mapped_column(primary_key=True)
    grid_url: Mapped[str] = mapped_column(String(300), unique=True)
    hours: Mapped[dict | None] = mapped_column(NullableJSONType)
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    nws_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(String(300))


class WeatherAlert(Base):
    """An official NWS alert for Florida, as first seen - kept so a storm that has PASSED can
    still be matched to the roofs it covered."""
    __tablename__ = "weather_alerts"
    id: Mapped[int] = mapped_column(primary_key=True)
    alert_id: Mapped[str] = mapped_column(String(300), unique=True)
    event: Mapped[str] = mapped_column(String(120))
    severity: Mapped[str | None] = mapped_column(String(30))
    headline: Mapped[str | None] = mapped_column(Text)
    area: Mapped[str | None] = mapped_column(Text)
    zones: Mapped[list | None] = mapped_column(NullableJSONType)
    onset: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ends: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    first_seen: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())



class OwenAiThread(Base):
    """One conversation with Owen AI, the owner's own assistant (2026-11-02, app/owen_ai).
    `kind`: daily (one per day), job (one per Zuper job, `job_uid`), task (anything else).
    `session_id` is the Claude Code session the next message resumes."""
    __tablename__ = "owen_ai_threads"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    kind: Mapped[str] = mapped_column(String(10), default="task", server_default="task")
    title: Mapped[str] = mapped_column(String(200), default="New chat",
                                       server_default="New chat")
    job_uid: Mapped[str | None] = mapped_column(String(64), index=True)
    job_number: Mapped[str | None] = mapped_column(String(40))
    day: Mapped[date | None] = mapped_column(Date, index=True)
    session_id: Mapped[str | None] = mapped_column(String(80))
    # A sub-chat the main chat `parent_id` started for one customer (2026-11-19,
    # app/owen_ai/delegate.py); None = a chat Owen opened himself.
    parent_id: Mapped[int | None] = mapped_column(Integer, index=True)
    archived: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now(), index=True)


class OwenAiMessage(Base):
    """A message in an Owen AI thread. A user message is QUEUED until the runner claims it
    (RUNNING), then DONE or ERROR; the answer is its own `assistant` row, with every tool call
    (`steps`: tool, input, result excerpt), cost and duration."""
    __tablename__ = "owen_ai_messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    thread_id: Mapped[int] = mapped_column(Integer, index=True)
    role: Mapped[str] = mapped_column(String(20))                 # user | assistant
    content: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(10), default="done", server_default="done",
                                        index=True)              # queued|running|done|error
    steps: Mapped[list | None] = mapped_column(NullableJSONType)
    error: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(String(120))
    cost_usd: Mapped[float | None] = mapped_column(Float)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    num_turns: Mapped[int | None] = mapped_column(Integer)
    # chat = the owner's message (resumes the thread's Claude session); audit = one job of a
    # scheduled sweep (always a FRESH session, never saved on the thread) (2026-11-03).
    kind: Mapped[str] = mapped_column(String(10), default="chat", server_default="chat")
    job_uid: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class OwenAiAlert(Base):
    """Something wrong with a job that Owen AI found (2026-11-03): a customer not called, a
    visit not confirmed the day before, a proposal not sent... One OPEN row per (job, rule):
    a later sweep that finds it again only refreshes `last_seen_at` and the evidence; one that
    finds it fixed resolves it. `rule_id` is the playbook's (owen-ai/knowledge/
    ahs-simple-flow-playbook.md). Severity: urgent | today | watch."""
    __tablename__ = "owen_ai_alerts"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_uid: Mapped[str] = mapped_column(String(64), index=True)
    job_number: Mapped[str | None] = mapped_column(String(40))
    rule_id: Mapped[str] = mapped_column(String(40), index=True)
    severity: Mapped[str] = mapped_column(String(10))
    title: Mapped[str] = mapped_column(String(300))
    evidence: Mapped[str | None] = mapped_column(Text)
    action: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(10), default="open", server_default="open",
                                        index=True)              # open | resolved | dismissed
    resolution: Mapped[str | None] = mapped_column(Text)
    times_seen: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class OwenAiProposalDraft(Base):
    """A Good/Better/Best proposal Owen AI prepared for one Zuper job (2026-11-09,
    app/owen_ai/proposals.py). Nothing reaches Zuper until the owner presses Approve: then, and
    only then, the server creates it as a DRAFT (`target` "new") or fills the empty draft Zuper
    made for the job (`target` "fill:<estimate_uid>"), reads it back and records it. It is
    never sent. Status: pending | approved | creating | created | rejected | failed. `options`:
    [{name, option_description, is_recommended, price, deposit, warranty, scope_html,
    product{code, uid, name, type, uom}}]; `spec`: what Claude sent plus the Zuper facts the
    body is built from (customer, property, addresses, layout)."""
    __tablename__ = "owen_ai_proposal_drafts"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_uid: Mapped[str] = mapped_column(String(64), index=True)
    job_number: Mapped[str | None] = mapped_column(String(40))
    customer_name: Mapped[str | None] = mapped_column(String(200))
    template_key: Mapped[str] = mapped_column(String(20))         # tile|flat|custom|replacement
    template_uid: Mapped[str] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(300))
    options: Mapped[list] = mapped_column(JSONType)
    spec: Mapped[dict] = mapped_column(JSONType)
    status: Mapped[str] = mapped_column(String(10), default="pending", server_default="pending",
                                        index=True)
    target: Mapped[str] = mapped_column(String(80), default="new", server_default="new")
    estimate_uid: Mapped[str | None] = mapped_column(String(64))
    estimate_number: Mapped[str | None] = mapped_column(String(40))
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by: Mapped[str | None] = mapped_column(String(200))
    thread_id: Mapped[int | None] = mapped_column(Integer, index=True)
    # Optional step pictures (2026-11-09, app/owen_ai/pictures.py), only on a CREATED draft and
    # only when the owner asks: generating | ready | attaching | attached | failed | discarded.
    # `pictures`: {files {GOOD: name}, plan, calls [{option, tokens, cost_usd}], uploaded {GOOD:
    # url}}. The cost is what OpenAI charged for the last generation, in US dollars.
    pictures_status: Mapped[str | None] = mapped_column(String(12))
    pictures: Mapped[dict | None] = mapped_column(JSONType)
    pictures_cost_usd: Mapped[float | None] = mapped_column(Float)
    pictures_error: Mapped[str | None] = mapped_column(Text)
    pictures_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class OwenAiLeadDraft(Base):
    """A new customer + job Owen AI prepared from a lead Owen pasted (2026-11-19,
    app/owen_ai/leads.py). Nothing reaches Zuper until the owner presses Approve: then the
    server creates the customer (or uses the existing one recorded in `spec.customer_uid`), the
    job on `board` with no status (it lands in the board's first column), and the lead's
    message as a private note, and reads them back. Status: pending | creating | created |
    rejected | failed. `spec`: the customer, address, note and what the duplicate check found."""
    __tablename__ = "owen_ai_lead_drafts"
    id: Mapped[int] = mapped_column(primary_key=True)
    customer_name: Mapped[str] = mapped_column(String(200))
    board: Mapped[str] = mapped_column(String(120))
    category_uid: Mapped[str] = mapped_column(String(64))
    job_title: Mapped[str] = mapped_column(String(300))
    spec: Mapped[dict] = mapped_column(JSONType)
    status: Mapped[str] = mapped_column(String(10), default="pending", server_default="pending",
                                        index=True)
    customer_uid: Mapped[str | None] = mapped_column(String(64))
    job_uid: Mapped[str | None] = mapped_column(String(64))
    job_number: Mapped[str | None] = mapped_column(String(40))
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by: Mapped[str | None] = mapped_column(String(200))
    thread_id: Mapped[int | None] = mapped_column(Integer, index=True)


class OwenAiChangeSet(Base):
    """A list of changes Owen AI proposed to make in Zuper (2026-11-21, app/owen_ai/changes.py):
    a column move, a visit's time, the technicians, a job field or address, the customer's
    details, a note, pictures for the gallery. Nothing reaches Zuper until Owen answers in the
    SAME chat, in a later message, that it should be done — then `apply_zuper_changes` makes
    them and reads each one back. `changes`: one dict per change (kind, job, before, after, the
    request it needs, then status + result). Status: pending | applying | applied | partial |
    failed | superseded | expired. `proposed_message_id`: the user message being answered when
    it was proposed — only a later message of Owen's can say "do it"."""
    __tablename__ = "owen_ai_change_sets"
    id: Mapped[int] = mapped_column(primary_key=True)
    thread_id: Mapped[int] = mapped_column(Integer, index=True)
    proposed_message_id: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(12), default="pending", server_default="pending",
                                        index=True)
    why: Mapped[str | None] = mapped_column(Text)
    changes: Mapped[list] = mapped_column(JSONType)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    applied_message_id: Mapped[int | None] = mapped_column(Integer)
    owen_said: Mapped[str | None] = mapped_column(Text)


class OwenAiUpload(Base):
    """A picture Owen dropped in an Owen AI chat (2026-11-21). The file is on the pictures
    volume, named by its SHA-256 (owen_ai/uploads.py); `message_id` is set once it was sent with
    a message. Owen AI can look at it and, on Owen's OK, add it to a job's gallery."""
    __tablename__ = "owen_ai_uploads"
    id: Mapped[int] = mapped_column(primary_key=True)
    thread_id: Mapped[int] = mapped_column(Integer, index=True)
    message_id: Mapped[int | None] = mapped_column(Integer, index=True)
    file_name: Mapped[str] = mapped_column(String(200))
    content_type: Mapped[str] = mapped_column(String(40))
    size: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())


class JobAccount(Base):
    """What one Zuper job's line items and technician pay should be, with the proof (2026-12-23,
    app/accounting). `facts`: what Owen AI stated, each with its quote and whether code found the
    quote in `evidence`; `person_facts`: what a person set, which always wins. `expected`,
    `differences` and `questions` are calculated by app/accounting/rules.py. Nothing here is
    written to Zuper. state: waiting | reading | in_progress | question | ready | approved |
    matches | excluded | error."""
    __tablename__ = "job_accounts"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_uid: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    job_number: Mapped[str | None] = mapped_column(String(40), index=True)
    customer_name: Mapped[str | None] = mapped_column(String(200))
    board: Mapped[str | None] = mapped_column(String(120))
    stage: Mapped[str | None] = mapped_column(String(120))
    state: Mapped[str] = mapped_column(String(12), default="waiting", server_default="waiting",
                                       index=True)
    facts: Mapped[dict | None] = mapped_column(NullableJSONType)
    person_facts: Mapped[dict | None] = mapped_column(NullableJSONType)
    proof_questions: Mapped[list | None] = mapped_column(NullableJSONType)
    summary: Mapped[str | None] = mapped_column(Text)
    evidence: Mapped[str | None] = mapped_column(Text)
    pages_read: Mapped[list | None] = mapped_column(NullableJSONType)
    zuper: Mapped[dict | None] = mapped_column(NullableJSONType)    # lines, commissions, ... now
    expected: Mapped[dict | None] = mapped_column(NullableJSONType)
    differences: Mapped[list | None] = mapped_column(NullableJSONType)
    questions: Mapped[list | None] = mapped_column(NullableJSONType)
    fingerprint: Mapped[str | None] = mapped_column(String(64))
    error: Mapped[str | None] = mapped_column(Text)
    asked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_by_id: Mapped[int | None] = mapped_column(Integer)
    approved_hash: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())


class JobAccountInput(Base):
    """What a person loaded about a job for its accounting: a note, or a picture (parts, a
    receipt, an agreement). Kept by job number, so it may be loaded before the job is read."""
    __tablename__ = "job_account_inputs"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_number: Mapped[str] = mapped_column(String(40), index=True)
    source: Mapped[str] = mapped_column(String(12), default="note", server_default="note")
    text: Mapped[str | None] = mapped_column(Text)          # source: note | picture | file
    file_name: Mapped[str | None] = mapped_column(String(200))
    content_type: Mapped[str | None] = mapped_column(String(40))
    sha256: Mapped[str | None] = mapped_column(String(64))
    created_by_id: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())
    removed: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())


class JobAccountEvent(Base):
    """What happened to a job's accounting: read, corrected, approved, rejected, matched...
    Append-only: the record of who decided what, and what Owen AI got wrong."""
    __tablename__ = "job_account_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(Integer, index=True)
    kind: Mapped[str] = mapped_column(String(20))
    user_id: Mapped[int | None] = mapped_column(Integer)
    detail: Mapped[dict | None] = mapped_column(NullableJSONType)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())


class OwenAiReport(Base):
    """An after-inspection report Owen AI made for one Zuper job (2026-11-12,
    app/owen_ai/saved_reports.py). Everything in it can be changed after it is made — on the
    Owen AI page or by asking Owen AI — and every change is a new OwenAiReportVersion; any
    version can be restored. `facts`: the Zuper facts (customer, address, date, the proposal's
    options and warranties) read when it was made, so an edit renders without asking Zuper.
    Its files (the report's own copies of its photos, the option pictures, each version's
    HTML/PDF) live in saved_reports.store_dir()/<id>. Never sent to anyone."""
    __tablename__ = "owen_ai_reports"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_uid: Mapped[str] = mapped_column(String(64), index=True)
    job_number: Mapped[str | None] = mapped_column(String(40))
    customer: Mapped[str | None] = mapped_column(String(200))
    current_version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    facts: Mapped[dict] = mapped_column(JSONType)
    created_by: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())


class OwenAiReportVersion(Base):
    """One saved state of an OwenAiReport. `spec`: the report's content with photo paths
    relative to the report's folder ('lib/021-3fa9c1d2.jpg'). `source`: ai | page | restore.
    `pictures`: per option {file, hash, state current|stale|uploaded|missing}. `cost_usd`:
    what OpenAI charged for pictures made for this version."""
    __tablename__ = "owen_ai_report_versions"
    __table_args__ = (UniqueConstraint("report_id", "number", name="uq_owen_ai_report_version"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    report_id: Mapped[int] = mapped_column(
        ForeignKey("owen_ai_reports.id", ondelete="CASCADE"), index=True)
    number: Mapped[int] = mapped_column(Integer)
    spec: Mapped[dict] = mapped_column(JSONType)
    source: Mapped[str] = mapped_column(String(10))
    author: Mapped[str | None] = mapped_column(String(200))
    note: Mapped[str | None] = mapped_column(String(300))
    pictures: Mapped[dict | None] = mapped_column(NullableJSONType)
    warnings: Mapped[list | None] = mapped_column(NullableJSONType)
    has_pdf: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    cost_usd: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())


# ---- Follow-ups (2026-11-11, app/cadences) ---------------------------------------------------
#
# Hatch-style follow-up of a customer who did not answer: a SEQUENCE of steps (text, call me,
# AI call) runs per phone number until the customer texts or calls back, someone reaches them,
# or a person stops it. Never deleted: a stopped one is history.


class FollowupSequence(Base):
    """A saved series of steps. `board` names the Zuper board it is the default for (None = the
    general one). `steps`: [{"type": "text"|"call_me"|"ai_call", "delay_minutes": int} or
    {..., "delay_days": int, "at": "HH:MM"}, "template": str (text steps)}]. Only an ADMIN edits
    one; a running follow-up keeps the copy it started with."""
    __tablename__ = "followup_sequences"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    board: Mapped[str | None] = mapped_column(String(120))
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    steps: Mapped[list] = mapped_column(JSONType)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Followup(Base):
    """One customer (one phone number, last ten digits) being followed up. At most one OPEN per
    number. `step_index` is the next step to run; == len(steps) means every step ran and it is
    waiting out the last grace period before closing as "No response"."""
    __tablename__ = "followups"
    id: Mapped[int] = mapped_column(primary_key=True)
    phone: Mapped[str] = mapped_column(String(10), index=True)
    # open | paused | stopped | no_response
    state: Mapped[str] = mapped_column(String(12), default="open", server_default="open",
                                       index=True)
    stop_reason: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(10), default="manual", server_default="manual")
    # The unanswered call that opened it ("phone|source|iso time"); NULL for a manual one.
    trigger_key: Mapped[str | None] = mapped_column(String(160), unique=True)
    customer_uid: Mapped[str | None] = mapped_column(String(64))
    customer_name: Mapped[str | None] = mapped_column(String(200))
    job_uid: Mapped[str | None] = mapped_column(String(64))
    job_number: Mapped[str | None] = mapped_column(String(40))
    board: Mapped[str | None] = mapped_column(String(120), index=True)
    contact_id: Mapped[int | None] = mapped_column(Integer)
    sequence_id: Mapped[int | None] = mapped_column(Integer)
    sequence_name: Mapped[str | None] = mapped_column(String(120))
    steps: Mapped[list] = mapped_column(JSONType)
    step_index: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    next_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    # When the current "call me" step came due and the assignee was told (once per step).
    due_alerted_step: Mapped[int | None] = mapped_column(Integer)
    assigned_user_id: Mapped[int | None] = mapped_column(Integer, index=True)
    assigned_label: Mapped[str | None] = mapped_column(String(120))
    note: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[str | None] = mapped_column(String(120))
    # The Connect conversation last read for this number, and its newest activity then.
    connect_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now(), index=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class FollowupEvent(Base):
    """The follow-up's timeline: every attempt (ours, the team's, the AI's), every reply, every
    step and every change a person made. `key` makes evidence read twice land once. `state` on a
    send: shadow | sending | sent | failed | skipped | requested."""
    __tablename__ = "followup_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    followup_id: Mapped[int] = mapped_column(Integer, index=True)
    key: Mapped[str | None] = mapped_column(String(200), unique=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    kind: Mapped[str] = mapped_column(String(24))
    state: Mapped[str | None] = mapped_column(String(12))
    step: Mapped[int | None] = mapped_column(Integer)
    text: Mapped[str | None] = mapped_column(Text)
    who: Mapped[str | None] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())


# ---- WhatsApp groups (2026-12-23, app/whatsapp) ------------------------------------------

class WhatsappGroup(Base):
    """A WhatsApp group an ADMIN chose to save. A group nobody chose has no row, and its
    messages never leave the browser."""
    __tablename__ = "whatsapp_groups"
    id: Mapped[int] = mapped_column(primary_key=True)
    # WhatsApp's own id ("1203…@g.us"): renaming the group does not make a new one.
    wa_id: Mapped[str] = mapped_column(String(120), unique=True)
    name: Mapped[str] = mapped_column(String(300))
    kind: Mapped[str] = mapped_column(String(12))          # job | crew | office | supplier
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    # Seen by ADMINs only (an office group, unless an admin opens it to Dispatch).
    private: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # The one job of a `job` group.
    job_uid: Mapped[str | None] = mapped_column(String(64))
    created_by_id: Mapped[int | None] = mapped_column(Integer)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())


class WhatsappMessage(Base):
    """One message of a saved group. Never erased by an edit or a deletion in WhatsApp: a
    deleted message keeps its words and is marked."""
    __tablename__ = "whatsapp_messages"
    __table_args__ = (
        UniqueConstraint("group_id", "wa_id", name="uq_whatsapp_messages_group_wa"),
        Index("ix_whatsapp_messages_group_sent", "group_id", "sent_at"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("whatsapp_groups.id"))
    wa_id: Mapped[str] = mapped_column(String(200))
    sender_id: Mapped[str | None] = mapped_column(String(120))
    sender_name: Mapped[str | None] = mapped_column(String(200))
    sender_phone: Mapped[str | None] = mapped_column(String(20))
    from_me: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    kind: Mapped[str] = mapped_column(String(20))          # text | image | video | audio | …
    body: Mapped[str | None] = mapped_column(Text)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    edited: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    deleted: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    quoted_wa_id: Mapped[str | None] = mapped_column(String(200))
    # The Zuper job it is about, and why: group | number | phone | address | reply | person.
    job_uid: Mapped[str | None] = mapped_column(String(64), index=True)
    job_how: Mapped[str | None] = mapped_column(String(12))
    # A guess a person must accept: the job the same sender wrote about minutes earlier.
    suggested_job_uid: Mapped[str | None] = mapped_column(String(64))
    # NULL = no file. waiting (WhatsApp has not downloaded it) | stored | refused.
    media_state: Mapped[str | None] = mapped_column(String(10))
    media_detail: Mapped[str | None] = mapped_column(String(200))
    media_type: Mapped[str | None] = mapped_column(String(80))
    media_name: Mapped[str | None] = mapped_column(String(200))
    media_size: Mapped[int | None] = mapped_column(Integer)
    media_sha: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now())
