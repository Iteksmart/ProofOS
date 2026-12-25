from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import false, BigInteger, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy import false as sa_false
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


def now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


class Org(Base):
    __tablename__ = "orgs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    plan: Mapped[str] = mapped_column(String(20), default="", server_default="assured")  # community | essentials | professional | assured
    license_token: Mapped[str] = mapped_column(Text, default="", server_default="")  # signed by the iTechSmart license server
    license_key: Mapped[str] = mapped_column(String(40), default="", server_default="")
    license_expires_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    licensed_endpoints: Mapped[int | None] = mapped_column(Integer, nullable=True)
    billing_status: Mapped[str] = mapped_column(String(20), default="", server_default="")  # active | past_due | cancelled
    stripe_customer_id: Mapped[str] = mapped_column(String(80), default="", server_default="")
    stripe_subscription_id: Mapped[str] = mapped_column(String(80), default="", server_default="", index=True)
    enroll_key_sha256: Mapped[str] = mapped_column(String(64), default="", server_default="", index=True)  # bulk agent enrollment
    enroll_key_created_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)
    require_mfa: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    recording_retention_days: Mapped[int] = mapped_column(Integer, default=0, server_default="0")  # 0 = keep terminal recordings
    escalate_after_minutes: Mapped[int] = mapped_column(Integer, default=0, server_default="0")  # 0 = off
    escalate_email: Mapped[str] = mapped_column(String(255), default="", server_default="")
    escalate_since: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    payment_link: Mapped[str] = mapped_column(String(500), default="", server_default="")  # the workspace's own payment page for its clients
    payment_instructions: Mapped[str] = mapped_column(String(1000), default="", server_default="")
    auto_invoice: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    require_time_approval: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())  # only approved time is invoiced
    reminder_after_days: Mapped[int] = mapped_column(Integer, default=0, server_default="0")  # 0 = no reminders
    prorate_devices: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    kind: Mapped[str] = mapped_column(String(10), default="business", server_default="business")  # business | home
    weekly_digest: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    digest_sent_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    watch_network: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    network_scanned_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    known_hosts: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")  # seen on the home network
    utc_offset_minutes: Mapped[int] = mapped_column(Integer, default=0, server_default="0")  # the household's local time
    help_token_sha256: Mapped[str] = mapped_column(String(64), default="", server_default="", index=True)
    help_token_enc: Mapped[str] = mapped_column(Text, default="", server_default="")  # so the family can copy it again
    emergency_contact: Mapped[str] = mapped_column(String(500), default="", server_default="")
    trial_ends_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # set once


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    hashed_password: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(50), default="engineer", index=True)
    totp_secret_enc: Mapped[str] = mapped_column(Text, default="", server_default="")  # vault-encrypted
    totp_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    totp_last_step: Mapped[int] = mapped_column(Integer, default=0, server_default="0")  # a code works once
    totp_recovery: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")  # sha256 of unused recovery codes
    session_epoch: Mapped[int] = mapped_column(Integer, default=0, server_default="0")  # raised to end every open session
    disabled_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    removed_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # permanent; always disabled too
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)
    display_name: Mapped[str] = mapped_column(String(255), default="", server_default="")
    given_name: Mapped[str] = mapped_column(String(120), default="", server_default="")
    family_name: Mapped[str] = mapped_column(String(120), default="", server_default="")
    scim_external_id: Mapped[str] = mapped_column(String(255), default="", server_default="")
    # What the identity provider did last: "" = not managed by one | active |
    # off, deleted = turned off by it | gone = deleted by it, but an administrator had already turned them off
    scim_state: Mapped[str] = mapped_column(String(10), default="", server_default="")
    role_from_groups: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())


class Passkey(Base):
    """A public key a person signs in with. See services/passkeys.py."""

    __tablename__ = "passkeys"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    credential_id: Mapped[str] = mapped_column(String(1400), unique=True, index=True)  # base64url, like the next two
    user_handle: Mapped[str] = mapped_column(String(64))
    public_key: Mapped[str] = mapped_column(Text)  # SubjectPublicKeyInfo
    algorithm: Mapped[int] = mapped_column(Integer)
    sign_count: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    name: Mapped[str] = mapped_column(String(120), default="", server_default="")
    synced: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())  # kept in an Apple, Google or password-manager account
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)
    last_used_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class PasskeyChallenge(Base):
    """A random value waiting to be signed, for a few minutes and once. Only its hash is kept."""

    __tablename__ = "passkey_challenges"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # who is adding a passkey; empty for a sign-in
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)


class ScimConnection(Base):
    """A workspace's identity provider (Entra ID, Okta, ...) that adds and turns off people."""

    __tablename__ = "scim_connections"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), unique=True, index=True)
    token_sha256: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    default_role: Mapped[str] = mapped_column(String(50), default="viewer", server_default="viewer")
    created_by: Mapped[str] = mapped_column(String(255), default="", server_default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)
    last_used_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    problem: Mapped[str] = mapped_column(String(500), default="", server_default="")  # the last thing ProofOS refused
    problem_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ScimGroup(Base):
    """A group the identity provider sent. An administrator may give it a ProofOS role."""

    __tablename__ = "scim_groups"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    external_id: Mapped[str] = mapped_column(String(255), default="", server_default="")
    display_name: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(50), default="", server_default="")  # "" = gives no role
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class ScimGroupMember(Base):
    __tablename__ = "scim_group_members"
    __table_args__ = (UniqueConstraint("group_id", "user_id", name="uq_scim_group_member"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("scim_groups.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)


class Device(Base):
    __tablename__ = "devices"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    person: Mapped[str] = mapped_column(String(80), default="", server_default="")  # home workspaces: who uses it
    purchase_year: Mapped[int] = mapped_column(Integer, default=0, server_default="0")  # 0 = not recorded
    bedtime_start: Mapped[int] = mapped_column(Integer, default=-1, server_default="-1")  # local hour; -1 = off
    bedtime_end: Mapped[int] = mapped_column(Integer, default=-1, server_default="-1")
    bedtime_sent_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    bedtime_snooze_until: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    hostname: Mapped[str] = mapped_column(String(255), index=True)
    os: Mapped[str] = mapped_column(String(100), default="")
    ip: Mapped[str] = mapped_column(String(50), default="")
    device_type: Mapped[str] = mapped_column(String(30), default="workstation", index=True)
    status: Mapped[str] = mapped_column(String(20), default="online", index=True)
    cpu: Mapped[float] = mapped_column(Float, default=0.0)
    disk: Mapped[float] = mapped_column(Float, default=0.0)
    mem: Mapped[float] = mapped_column(Float, default=0.0)
    last_seen: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)
    agent_version: Mapped[str] = mapped_column(String(50), default="")
    patch_scan_valid_after: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    secret_hash: Mapped[str] = mapped_column(String(64), default="")
    agent_locked: Mapped[bool] = mapped_column(Boolean, default=False)  # local lockdown reported by the agent
    agent_spooled: Mapped[int] = mapped_column(Integer, default=0)  # results waiting on the endpoint
    agent_exec_enabled: Mapped[bool] = mapped_column(Boolean, default=True)  # server-side remote execution policy
    reboot_required: Mapped[bool] = mapped_column(Boolean, default=False)
    remote_node_id: Mapped[str] = mapped_column(String(200), default="", server_default="")  # MeshCentral node id
    site_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)  # sites.id, one of the customer's offices
    cloud_provider: Mapped[str] = mapped_column(String(10), default="", server_default="")  # aws | azure | gcp (imported)
    cloud_id: Mapped[str] = mapped_column(String(300), default="", server_default="", index=True)
    cloud_region: Mapped[str] = mapped_column(String(80), default="", server_default="")
    customer_id: Mapped[int | None] = mapped_column(ForeignKey("customers.id"), nullable=True, index=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class Ticket(Base):
    __tablename__ = "tickets"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    title: Mapped[str] = mapped_column(String(500))
    body: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="open", index=True)
    priority: Mapped[str] = mapped_column(String(20), default="normal", index=True)
    severity: Mapped[str] = mapped_column(String(10), default="P3", index=True)  # P1..P4 (auto-classified)
    category: Mapped[str] = mapped_column(String(20), default="general", server_default="general")
    assignee: Mapped[str] = mapped_column(String(255), default="", index=True)
    device_id: Mapped[int | None] = mapped_column(ForeignKey("devices.id"), nullable=True, index=True)
    customer_id: Mapped[int | None] = mapped_column(ForeignKey("customers.id"), nullable=True, index=True)
    requester_email: Mapped[str] = mapped_column(String(255), default="", index=True)
    due_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class DeviceMetric(Base):
    """Per-heartbeat telemetry snapshot (CPU/disk/mem history)."""

    __tablename__ = "device_metrics"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id"), index=True)
    cpu: Mapped[float] = mapped_column(Float, default=0.0)
    disk: Mapped[float] = mapped_column(Float, default=0.0)
    mem: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)


class VulnerabilityScan(Base):
    __tablename__ = "vulnerability_scans"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=lambda: uuid.uuid4().hex)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="queued", index=True)
    progress: Mapped[str] = mapped_column(String(255), default="Waiting to start")
    result: Mapped[str] = mapped_column(Text, default="{}")
    error: Mapped[str] = mapped_column(Text, default="")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class DeviceInventory(Base):
    __tablename__ = "device_inventory"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id"), unique=True, index=True)
    payload: Mapped[str] = mapped_column(Text, default="{}")
    collected_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)


class IntegrationConnection(Base):
    __tablename__ = "integration_connections"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    provider: Mapped[str] = mapped_column(String(30))
    token_hash: Mapped[str] = mapped_column(String(64))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    received_count: Mapped[int] = mapped_column(Integer, default=0)
    last_received_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class IntegrationAlertLink(Base):
    __tablename__ = "integration_alert_links"
    __table_args__ = (UniqueConstraint("connection_id", "external_key", name="uq_integration_alert_key"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    connection_id: Mapped[int] = mapped_column(ForeignKey("integration_connections.id"))
    external_key: Mapped[str] = mapped_column(String(64))
    alert_id: Mapped[int] = mapped_column(ForeignKey("alerts.id"))
    status: Mapped[str] = mapped_column(String(20), default="firing")


class TicketComment(Base):
    __tablename__ = "ticket_comments"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("tickets.id"), index=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    author: Mapped[str] = mapped_column(String(255), default="")
    body: Mapped[str] = mapped_column(Text)
    public: Mapped[bool] = mapped_column(Boolean, default=False)  # visible to the customer in the portal
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class Script(Base):
    __tablename__ = "scripts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    name: Mapped[str] = mapped_column(String(255), index=True)
    body: Mapped[str] = mapped_column(Text)
    version: Mapped[str] = mapped_column(String(50), default="1.0.0")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class ScriptRun(Base):
    __tablename__ = "script_runs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id"), index=True)
    script_id: Mapped[int] = mapped_column(ForeignKey("scripts.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    output: Mapped[str] = mapped_column(Text, default="")
    exit_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)
    started_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Automation(Base):
    __tablename__ = "automations"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    trigger: Mapped[str] = mapped_column(String(100), default="ticket.opened", index=True)
    action: Mapped[str] = mapped_column(String(100), default="notify", index=True)  # notify | alert | remediate
    autonomy: Mapped[str] = mapped_column(String(10), default="semi", index=True)  # manual | semi | auto
    condition: Mapped[str] = mapped_column(Text, default="")
    remediation_script_id: Mapped[int | None] = mapped_column(ForeignKey("scripts.id"), nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class IntegrationMetric(Base):
    """Inbound metric point from an external integration (Datadog/Prometheus/Grafana webhook)."""

    __tablename__ = "integration_metrics"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    source: Mapped[str] = mapped_column(String(100), default="prometheus", index=True)
    name: Mapped[str] = mapped_column(String(255), index=True)
    value: Mapped[float] = mapped_column(Float, default=0.0)
    host: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)


class VirtualMachine(Base):
    """A managed VM on a hypervisor host (Hyper-V, KVM/libvirt, VMware, QEMU)."""

    __tablename__ = "virtual_machines"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    host_id: Mapped[int] = mapped_column(ForeignKey("devices.id"), index=True)
    name: Mapped[str] = mapped_column(String(255), index=True)
    hypervisor: Mapped[str] = mapped_column(String(30), default="hyper-v", index=True)  # hyper-v | libvirt | vmware | qemu | other
    state: Mapped[str] = mapped_column(String(20), default="unknown", index=True)  # running | stopped | paused | unknown
    vcpu: Mapped[int] = mapped_column(Integer, default=0)
    memory_mb: Mapped[int] = mapped_column(Integer, default=0)
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class RemoteSession(Base):
    """A proof-audited remote control / KVM session (console or screen)."""

    __tablename__ = "remote_sessions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20), default="console")  # console | kvm
    provider: Mapped[str] = mapped_column(String(30), default="native")  # native | meshcentral | vnc | guacamole
    token: Mapped[str] = mapped_column(String(128), index=True)
    status: Mapped[str] = mapped_column(String(20), default="active", index=True)  # active | ended
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)
    ended_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Interactive terminal recording: JSON lines of {t, d: in|out, data}; hash covers the full stream.
    transcript: Mapped[str] = mapped_column(Text, default="")
    transcript_sha256: Mapped[str] = mapped_column(String(64), default="")
    bytes_in: Mapped[int] = mapped_column(Integer, default=0)
    bytes_out: Mapped[int] = mapped_column(Integer, default=0)
    # Set when the session was started from a ticket; ending it writes a summary note on that ticket.
    ticket_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    opened_by: Mapped[str] = mapped_column(String(255), default="", server_default="")
    approval: Mapped[str] = mapped_column(String(120), default="", server_default="")
    grant_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    expires_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    checksums: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")


class Patch(Base):
    """An OS/third-party update needing deployment (patch management)."""

    __tablename__ = "patches"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id"), index=True)
    name: Mapped[str] = mapped_column(String(255), index=True)
    category: Mapped[str] = mapped_column(String(30), default="os", index=True)  # os | third_party | security | other
    current_version: Mapped[str] = mapped_column(String(100), default="")
    available_version: Mapped[str] = mapped_column(String(100), default="")
    severity: Mapped[str] = mapped_column(String(20), default="moderate", index=True)  # critical | important | moderate | low
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)  # pending | deploying | installed | failed | superseded
    verification: Mapped[str] = mapped_column(String(20), default="", server_default="")  # see services/patch_verify.py
    verified_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    approval: Mapped[str] = mapped_column(String(20), default="unreviewed", index=True)  # unreviewed | approved | rejected | deferred
    approved_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    approved_by: Mapped[str] = mapped_column(String(255), default="", server_default="")
    # Stated in the deploy confirmation so operators always know what happens on failure.
    rollback_behavior: Mapped[str] = mapped_column(Text,
        default="No automatic rollback. A failed install leaves the current package version in place; no automatic reboot is scheduled.",
        server_default="No automatic rollback. A failed install leaves the current package version in place; no automatic reboot is scheduled.")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class SsoConfig(Base):
    """The identity provider a workspace signs in with (SAML 2.0). See services/saml.py."""

    __tablename__ = "sso_configs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), unique=True, index=True)
    key: Mapped[str] = mapped_column(String(32), unique=True, index=True, default="", server_default="")  # in this workspace's sign-in addresses
    entity_id: Mapped[str] = mapped_column(String(255), default="")  # the provider's
    sso_url: Mapped[str] = mapped_column(String(1000), default="", server_default="")
    certificates: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")  # JSON list, base64 DER
    metadata_url: Mapped[str] = mapped_column(String(500), default="")  # empty when the XML was pasted
    metadata_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    required: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())  # everyone but administrators must use it
    tested_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    tested_by: Mapped[str] = mapped_column(String(255), default="", server_default="")
    last_used_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    problem: Mapped[str] = mapped_column(String(500), default="", server_default="")
    problem_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class SsoLogin(Base):
    """One sign-in at a workspace's identity provider, from the request to the finished sign-in. Kept for an hour."""

    __tablename__ = "sso_logins"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # the SAML request ID
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    browser_sha256: Mapped[str] = mapped_column(String(64), default="", server_default="")
    state: Mapped[str] = mapped_column(String(10), default="started", server_default="started")  # test | started | verified | used
    tester_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # an administrator testing: nobody is signed in
    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    verified_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class TraceSpan(Base):
    """Lightweight APM/tracing span for request latency analysis."""

    __tablename__ = "trace_spans"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int | None] = mapped_column(ForeignKey("orgs.id"), nullable=True, index=True)
    trace_id: Mapped[str] = mapped_column(String(64), index=True)
    span_id: Mapped[str] = mapped_column(String(64), index=True)
    name: Mapped[str] = mapped_column(String(255), default="")
    method: Mapped[str] = mapped_column(String(10), default="")
    path: Mapped[str] = mapped_column(String(500), default="")
    status_code: Mapped[int] = mapped_column(Integer, default=0)
    duration_ms: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)


class PushDevice(Base):
    """A registered Firebase Cloud Messaging device token for push notifications."""

    __tablename__ = "push_devices"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    fcm_token: Mapped[str] = mapped_column(String(512), index=True)
    platform: Mapped[str] = mapped_column(String(20), default="web")  # web | android | ios
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class KillSwitch(Base):
    """A workspace's emergency execution kill switch (fail-closed). No row means it was never used."""

    __tablename__ = "kill_switch"
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id", name="fk_kill_switch_org"), primary_key=True, autoincrement=False)
    engaged: Mapped[bool] = mapped_column(Boolean, default=False)
    reason: Mapped[str] = mapped_column(String(255), default="")
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class EnclavePolicy(Base):
    """DLP / IT policy governing a secure workspace (app allowlist, network, DLP rules)."""

    __tablename__ = "enclave_policies"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    name: Mapped[str] = mapped_column(String(255), index=True)
    allowed_apps: Mapped[str] = mapped_column(Text, default="[]")  # JSON list
    blocked_apps: Mapped[str] = mapped_column(Text, default="[]")  # JSON list
    network_allowlist: Mapped[str] = mapped_column(Text, default="[]")  # JSON list of domains/CIDRs
    dlp_rules: Mapped[str] = mapped_column(Text, default="{}")  # JSON: {"patterns":[...], "block_clipboard":bool}
    clipboard_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    watermark_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    ai_governed: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class SecureEnclave(Base):
    """A company-controlled, encrypted secure workspace provisioned on an endpoint."""

    __tablename__ = "secure_enclaves"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id"), index=True)
    policy_id: Mapped[int | None] = mapped_column(ForeignKey("enclave_policies.id"), nullable=True)
    name: Mapped[str] = mapped_column(String(255), default="Secure Workspace")
    status: Mapped[str] = mapped_column(String(20), default="provisioning", index=True)  # provisioning|active|suspended|removed
    encryption_key_id: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class EnclaveEvent(Base):
    """A DLP / policy event reported by the secure-workspace agent."""

    __tablename__ = "enclave_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    enclave_id: Mapped[int] = mapped_column(ForeignKey("secure_enclaves.id"), index=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id"), index=True)
    kind: Mapped[str] = mapped_column(String(40), index=True)  # dlp_blocked|app_blocked|network_blocked|policy_violation|ai_usage|provisioned
    severity: Mapped[str] = mapped_column(String(20), default="info")  # info|warning|critical
    detail: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)


class AutomationRun(Base):
    __tablename__ = "automation_runs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    automation_id: Mapped[int] = mapped_column(ForeignKey("automations.id"), index=True)
    trigger: Mapped[str] = mapped_column(String(100))
    result: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class ProofRecord(Base):
    __tablename__ = "proof_records"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    org_id: Mapped[int | None] = mapped_column(ForeignKey("orgs.id"), nullable=True, index=True)
    what: Mapped[str] = mapped_column(String(100), index=True)
    canonical_bytes: Mapped[str] = mapped_column(Text)
    payload_digest: Mapped[str] = mapped_column(String(64), index=True)
    prev_hash: Mapped[str] = mapped_column(String(64))
    signature: Mapped[str] = mapped_column(Text)
    signing_key_id: Mapped[str] = mapped_column(String(100), default="ed25519:proofos-1")
    anchored: Mapped[bool] = mapped_column(Boolean, default=False)
    anchor_commitment: Mapped[str] = mapped_column(String(128), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)


class StandaloneProofRecord(Base):
    """Schema mirror for the independently operated proof ledger service."""

    __tablename__ = "proof_ledger_records"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    what: Mapped[str] = mapped_column(String(100), index=True)
    canonical_bytes: Mapped[str] = mapped_column(Text)
    payload_digest: Mapped[str] = mapped_column(String(64), index=True)
    prev_hash: Mapped[str] = mapped_column(String(64))
    signature: Mapped[str] = mapped_column(Text)
    signing_key_id: Mapped[str] = mapped_column(String(100), default="ed25519:proofos-1")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)


class RemediationOutcome(Base):
    """Learning loop: records remediation outcomes (success/failure) to inform future routing."""

    __tablename__ = "remediation_outcomes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    action: Mapped[str] = mapped_column(String(100), default="")
    script_id: Mapped[int | None] = mapped_column(ForeignKey("scripts.id"), nullable=True, index=True)
    device_id: Mapped[int | None] = mapped_column(ForeignKey("devices.id"), nullable=True, index=True)
    success: Mapped[bool | None] = mapped_column(Boolean, nullable=True, default=None)  # None = pending
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)


class MonitorCheck(Base):
    __tablename__ = "monitor_checks"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id"), index=True)
    kind: Mapped[str] = mapped_column(String(50), default="ping")
    target: Mapped[str] = mapped_column(String(255), default="")
    status: Mapped[str] = mapped_column(String(20), default="ok", index=True)
    latency_ms: Mapped[float] = mapped_column(Float, default=0.0)
    threshold_ms: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)


class MonitorDefinition(Base):
    """A saved, scheduled probe: ICMP ping, TCP port, HTTP or SNMP GET."""

    __tablename__ = "monitor_definitions"
    run_from: Mapped[str] = mapped_column(String(10), default="server", server_default="server")  # server | agent
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    device_id: Mapped[int | None] = mapped_column(ForeignKey("devices.id"), nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(10))  # ping | tcp | http | snmp
    host: Mapped[str] = mapped_column(String(255), default="")
    port: Mapped[int] = mapped_column(Integer, default=0)
    url: Mapped[str] = mapped_column(String(500), default="")
    expect_status: Mapped[int] = mapped_column(Integer, default=0)
    snmp_oid: Mapped[str] = mapped_column(String(200), default="")
    snmp_community: Mapped[str] = mapped_column(String(100), default="public")
    interval_s: Mapped[int] = mapped_column(Integer, default=60)
    threshold_ms: Mapped[float] = mapped_column(Float, default=0.0)
    failures_to_alert: Mapped[int] = mapped_column(Integer, default=2)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    last_status: Mapped[str] = mapped_column(String(20), default="unknown")
    last_detail: Mapped[str] = mapped_column(String(300), default="")
    last_value: Mapped[str] = mapped_column(String(300), default="")
    last_latency_ms: Mapped[float] = mapped_column(Float, default=0.0)
    last_run_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class AlertMute(Base):
    """A maintenance window: alerts matching it are counted but not raised or notified."""

    __tablename__ = "alert_mutes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    device_id: Mapped[int | None] = mapped_column(ForeignKey("devices.id"), nullable=True, index=True)
    kind: Mapped[str] = mapped_column(String(50), default="")  # empty = any alert kind
    reason: Mapped[str] = mapped_column(String(300), default="")
    starts_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    suppressed: Mapped[int] = mapped_column(Integer, default=0)
    created_by: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class HeldAlert(Base):
    """An alert for something that happens once, waiting for a maintenance window to end. Dropped if the problem clears first."""

    __tablename__ = "held_alerts"
    __table_args__ = (UniqueConstraint("org_id", "fingerprint", name="uq_held_alert"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"))
    device_id: Mapped[int | None] = mapped_column(ForeignKey("devices.id"), nullable=True, index=True)
    mute_id: Mapped[int] = mapped_column(ForeignKey("alert_mutes.id"), index=True)
    kind: Mapped[str] = mapped_column(String(50))
    severity: Mapped[str] = mapped_column(String(20))
    message: Mapped[str] = mapped_column(Text)
    fingerprint: Mapped[str] = mapped_column(String(64))
    occurrences: Mapped[int] = mapped_column(Integer, default=1)
    first_seen_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)
    last_seen_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class DevicePosture(Base):
    """Latest security-posture evaluation of an endpoint (disk encryption, firewall, AV, reboot, agent)."""

    __tablename__ = "device_posture"
    __table_args__ = (UniqueConstraint("device_id", name="uq_device_posture_device"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id"), index=True)
    facts: Mapped[str] = mapped_column(Text, default="{}")
    results: Mapped[str] = mapped_column(Text, default="[]")
    score: Mapped[int] = mapped_column(Integer, default=0)
    compliant: Mapped[bool] = mapped_column(Boolean, default=False)
    evaluated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class TicketArticleLink(Base):
    __tablename__ = "ticket_article_links"
    __table_args__ = (UniqueConstraint("ticket_id", "article_id", name="uq_ticket_article"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("tickets.id"), index=True)
    article_id: Mapped[int] = mapped_column(ForeignKey("articles.id"), index=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class Alert(Base):
    __tablename__ = "alerts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    fingerprint: Mapped[str] = mapped_column(String(64), default="", index=True)  # dedup key; same open fingerprint = one alert
    occurrences: Mapped[int] = mapped_column(Integer, default=1)
    last_seen_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id"), nullable=True, index=True)
    kind: Mapped[str] = mapped_column(String(50), default="device_offline")
    severity: Mapped[str] = mapped_column(String(20), default="warning", index=True)
    message: Mapped[str] = mapped_column(Text, default="")
    acked: Mapped[bool] = mapped_column(Boolean, default=False)
    escalated_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    incident_id: Mapped[int | None] = mapped_column(ForeignKey("alert_incidents.id", name="fk_alerts_incident", ondelete="SET NULL"), nullable=True, index=True)
    no_group: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())  # someone said this one is unrelated
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)


class AlertIncident(Base):
    """Related alerts handled as one problem, with one person responsible."""

    __tablename__ = "alert_incidents"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    scope: Mapped[str] = mapped_column(String(60))  # site:<id> | customer:<id> | device:<id>
    title: Mapped[str] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(20), default="open", server_default="open", index=True)  # open | resolved
    assigned_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    acked_by: Mapped[str] = mapped_column(String(255), default="", server_default="")
    acked_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    notified_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class Approval(Base):
    """Human-approval gate for AI/automation-proposed state-changing actions."""

    __tablename__ = "approvals"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    requester_id: Mapped[str] = mapped_column(String(255), default="")
    requester_kind: Mapped[str] = mapped_column(String(20), default="user")  # user | ai | automation
    kind: Mapped[str] = mapped_column(String(30), default="command")  # command | script | automation | upgrade
    description: Mapped[str] = mapped_column(Text, default="")
    target_type: Mapped[str] = mapped_column(String(30), default="device")
    target_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    payload: Mapped[str] = mapped_column(Text, default="{}")  # JSON of the action to execute on approve
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)  # pending | approved | denied
    decided_by: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    decided_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ClientProfile(Base):
    """Consulting: client/tenant profile."""

    __tablename__ = "client_profiles"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), unique=True, index=True)
    contact_name: Mapped[str] = mapped_column(String(255), default="")
    contact_email: Mapped[str] = mapped_column(String(255), default="")
    phone: Mapped[str] = mapped_column(String(50), default="")
    industry: Mapped[str] = mapped_column(String(100), default="")
    status: Mapped[str] = mapped_column(String(30), default="active", index=True)  # prospect | active | onboarded | churned
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class Project(Base):
    """Consulting: engagement/project for a client."""

    __tablename__ = "projects"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(30), default="planning", index=True)  # planning | active | on_hold | done
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class OnboardingStep(Base):
    """Client onboarding checklist item."""

    __tablename__ = "onboarding_steps"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    title: Mapped[str] = mapped_column(String(255))
    detail: Mapped[str] = mapped_column(Text, default="")
    step_order: Mapped[int] = mapped_column(Integer, default=0)
    done: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class Audit(Base):
    """An infrastructure security/compliance/governance audit run."""

    __tablename__ = "audits"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    kind: Mapped[str] = mapped_column(String(30), default="full")  # security | compliance | governance | full
    score: Mapped[float] = mapped_column(Float, default=0.0)
    summary: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)


class AuditFinding(Base):
    __tablename__ = "audit_findings"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    audit_id: Mapped[int] = mapped_column(ForeignKey("audits.id"), index=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    category: Mapped[str] = mapped_column(String(30), default="security")  # security | compliance | governance
    severity: Mapped[str] = mapped_column(String(20), default="info")  # critical | high | medium | low | info
    title: Mapped[str] = mapped_column(String(255))
    detail: Mapped[str] = mapped_column(Text, default="")


class ConfigurationItem(Base):
    """CMDB configuration item (ServiceNow-style)."""

    __tablename__ = "configuration_items"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    name: Mapped[str] = mapped_column(String(255), index=True)
    ci_type: Mapped[str] = mapped_column(String(50), default="server", index=True)  # server|switch|application|service|database|network|other
    status: Mapped[str] = mapped_column(String(30), default="operational", index=True)  # operational|degraded|offline|retired
    description: Mapped[str] = mapped_column(Text, default="")
    attributes: Mapped[str] = mapped_column(Text, default="{}")  # JSON
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class Article(Base):
    """Knowledge base article (ServiceNow/ITBoost-style)."""

    __tablename__ = "articles"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    title: Mapped[str] = mapped_column(String(255), index=True)
    body: Mapped[str] = mapped_column(Text, default="")
    category: Mapped[str] = mapped_column(String(100), default="general", index=True)
    tags: Mapped[str] = mapped_column(String(500), default="")
    published: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class Secret(Base):
    """Privileged credential / secret vault entry (CyberArk PAM-style). Value encrypted at rest."""

    __tablename__ = "secrets"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    name: Mapped[str] = mapped_column(String(255), index=True)
    category: Mapped[str] = mapped_column(String(100), default="general", index=True)
    value_encrypted: Mapped[str] = mapped_column(Text)
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class TimeEntry(Base):
    """PSA time tracking (ConnectWise-style)."""

    __tablename__ = "time_entries"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    ticket_id: Mapped[int | None] = mapped_column(ForeignKey("tickets.id"), nullable=True, index=True)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id"), nullable=True, index=True)
    minutes: Mapped[int] = mapped_column(Integer, default=0)
    notes: Mapped[str] = mapped_column(Text, default="")
    billable: Mapped[bool] = mapped_column(Boolean, default=True)
    approval: Mapped[str] = mapped_column(String(12), default="pending", server_default="pending")  # pending | approved | rejected
    decided_by: Mapped[str] = mapped_column(String(255), default="", server_default="")
    invoice_id: Mapped[int | None] = mapped_column(ForeignKey("invoices.id", name="fk_time_entries_invoice", ondelete="SET NULL"), nullable=True, index=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class ChangeRequest(Base):
    """ITIL change management (ServiceNow-style)."""

    __tablename__ = "change_requests"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    title: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text, default="")
    risk: Mapped[str] = mapped_column(String(20), default="medium")  # low | medium | high
    impact: Mapped[str] = mapped_column(String(20), default="medium")  # low | medium | high
    plan: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(30), default="draft", index=True)  # draft|submitted|approved|rejected|implemented|failed|rolled_back
    requester_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    rollback_plan: Mapped[str] = mapped_column(Text, default="")
    ticket_id: Mapped[int | None] = mapped_column(ForeignKey("tickets.id"), nullable=True, index=True)
    device_ids: Mapped[str] = mapped_column(Text, default="[]")
    window_start: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    window_end: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    approver_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    approved_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    implemented_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    outcome_notes: Mapped[str] = mapped_column(Text, default="")
    postcheck_status: Mapped[str] = mapped_column(String(12), default="", server_default="")  # "" = not yet | passed | failed | unchecked
    postcheck_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    postcheck_detail: Mapped[str] = mapped_column(Text, default="{}", server_default="{}")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class ItsmLink(Base):
    """Maps an iTechSmart ITSM ticket (TKT-xxxxxx) to a ProofOS ticket, per org."""

    __tablename__ = "itsm_links"
    __table_args__ = (UniqueConstraint("org_id", "itsm_id", name="uq_itsm_links_org_itsm"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    itsm_id: Mapped[str] = mapped_column(String(40), index=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("tickets.id"), index=True)
    itsm_status: Mapped[str] = mapped_column(String(20), default="open")
    itsm_updated_at: Mapped[str] = mapped_column(String(40), default="")
    receipt_id: Mapped[str] = mapped_column(String(80), default="")
    last_synced_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class ServiceNode(Base):
    __tablename__ = "service_nodes"
    __table_args__ = (UniqueConstraint("org_id", "name", name="uq_service_org_name"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    device_id: Mapped[int | None] = mapped_column(ForeignKey("devices.id"), nullable=True)
    description: Mapped[str] = mapped_column(Text, default="")
    people: Mapped[int] = mapped_column(Integer, default=0, server_default="0")  # 0 = not recorded


class ServiceDependency(Base):
    __tablename__ = "service_dependencies"
    __table_args__ = (UniqueConstraint("org_id", "source_id", "target_id", name="uq_service_dependency"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("service_nodes.id"))
    target_id: Mapped[int] = mapped_column(ForeignKey("service_nodes.id"))
    origin: Mapped[str] = mapped_column(String(30), default="manual")
    observed_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class TelemetryEvent(Base):
    __tablename__ = "telemetry_events"
    __table_args__ = (Index("ix_telemetry_events_org_observed", "org_id", "observed_at"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    kind: Mapped[str] = mapped_column(String(10), index=True)
    service: Mapped[str] = mapped_column(String(255), index=True)
    trace_id: Mapped[str] = mapped_column(String(32), default="", index=True)
    span_id: Mapped[str] = mapped_column(String(16), default="")
    parent_span_id: Mapped[str] = mapped_column(String(16), default="")
    name: Mapped[str] = mapped_column(String(255), default="")
    severity: Mapped[str] = mapped_column(String(30), default="INFO")
    body: Mapped[str] = mapped_column(Text, default="")
    duration_ms: Mapped[float] = mapped_column(Float, default=0)
    attributes: Mapped[str] = mapped_column(Text, default="{}")
    observed_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)
    received_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)


class TelemetryMetric(Base):
    """One OTLP metric data point (gauge, sum, or a histogram's mean)."""

    __tablename__ = "telemetry_metrics"
    __table_args__ = (Index("ix_telemetry_metrics_lookup", "org_id", "name", "observed_at"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id", name="fk_telemetry_metrics_org"))
    service: Mapped[str] = mapped_column(String(255))
    name: Mapped[str] = mapped_column(String(255))
    kind: Mapped[str] = mapped_column(String(12), default="gauge", server_default="gauge")
    unit: Mapped[str] = mapped_column(String(40), default="", server_default="")
    value: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    attributes: Mapped[str] = mapped_column(Text, default="{}", server_default="{}")
    observed_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    received_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), index=True)


class Dashboard(Base):
    """A user-built dashboard: an ordered list of panel definitions (JSON)."""

    __tablename__ = "dashboards"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id", name="fk_dashboards_org"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    panels: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")
    created_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class Rollout(Base):
    """A staged rollout of an app change or a patch across rings of endpoints."""

    __tablename__ = "rollouts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id", name="fk_rollouts_org"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(10))  # app | patch
    app_key: Mapped[str] = mapped_column(String(40), default="", server_default="")
    action: Mapped[str] = mapped_column(String(12), default="update", server_default="update")
    patch_name: Mapped[str] = mapped_column(String(255), default="", server_default="")
    reboot: Mapped[str] = mapped_column(String(20), default="if_required", server_default="if_required")
    rings: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")  # JSON list of device-id lists
    ring_percents: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")
    runs: Mapped[str] = mapped_column(Text, default="{}", server_default="{}")  # JSON {device_id: run_id|null}
    current_ring: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    failure_threshold: Mapped[float] = mapped_column(Float, default=5.0, server_default="5")
    soak_minutes: Mapped[int] = mapped_column(Integer, default=60, server_default="60")
    status: Mapped[str] = mapped_column(String(12), default="draft", server_default="draft", index=True)
    note: Mapped[str] = mapped_column(String(500), default="", server_default="")
    created_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ring_started_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)
    completed_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    before: Mapped[str] = mapped_column(Text, default="{}", server_default="{}")  # JSON {device_id: version before the change}
    rollback_of: Mapped[int | None] = mapped_column(Integer, nullable=True)  # the rollout this one reverses


class SecurityReview(Base):
    """One security review of a workspace, run on a schedule (24/7 monitoring) or on demand."""

    __tablename__ = "security_reviews"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id", name="fk_security_reviews_org"), index=True)
    trigger: Mapped[str] = mapped_column(String(20), default="scheduled", server_default="scheduled")
    engine: Mapped[str] = mapped_column(String(80), default="", server_default="")
    model: Mapped[str] = mapped_column(String(120), default="", server_default="")
    risk_level: Mapped[str] = mapped_column(String(10), default="low", server_default="low")
    summary: Mapped[str] = mapped_column(Text, default="", server_default="")
    findings: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")
    signals: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")  # stable facts: what was risky
    new_signals: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")  # risky facts not in the previous review
    facts_sha256: Mapped[str] = mapped_column(String(64), default="", server_default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)


class Connector(Base):
    """An outbound integration that ProofOS calls: ServiceNow, AWS, Azure or GCP. Secrets are vault-encrypted."""

    __tablename__ = "connectors"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id", name="fk_connectors_org"), index=True)
    kind: Mapped[str] = mapped_column(String(20))  # servicenow | aws | azure | gcp
    name: Mapped[str] = mapped_column(String(100))
    config: Mapped[str] = mapped_column(Text, default="{}", server_default="{}")  # non-secret settings (JSON)
    secret_enc: Mapped[str] = mapped_column(Text, default="", server_default="")  # vault-encrypted JSON
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")
    last_sync_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_status: Mapped[str] = mapped_column(String(20), default="never", server_default="never")  # ok | error | never
    last_message: Mapped[str] = mapped_column(String(500), default="", server_default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class ExternalLink(Base):
    """A ProofOS record mirrored in another system (e.g. a ticket as a ServiceNow incident)."""

    __tablename__ = "external_links"
    __table_args__ = (UniqueConstraint("connector_id", "local_kind", "local_id", name="uq_external_link_local"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id", name="fk_external_links_org"), index=True)
    connector_id: Mapped[int] = mapped_column(ForeignKey("connectors.id", name="fk_external_links_connector"), index=True)
    local_kind: Mapped[str] = mapped_column(String(20))  # ticket
    local_id: Mapped[int] = mapped_column(Integer)
    external_id: Mapped[str] = mapped_column(String(100), index=True)  # e.g. ServiceNow sys_id
    external_number: Mapped[str] = mapped_column(String(60), default="", server_default="")  # e.g. INC0010023
    synced_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AccessGrant(Base):
    __tablename__ = "access_grants"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    requester_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    approver_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    capability: Mapped[str] = mapped_column(String(30))
    target_id: Mapped[int] = mapped_column(Integer)
    command: Mapped[str] = mapped_column(Text, default="")
    ticket_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # desktop/files: usable only from this ticket
    reason: Mapped[str] = mapped_column(String(1000))
    minutes: Mapped[int] = mapped_column(Integer, default=15)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    expires_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class RecoveryPolicy(Base):
    __tablename__ = "recovery_policies"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("script_runs.id"), unique=True)
    kind: Mapped[str] = mapped_column(String(10))
    target: Mapped[str] = mapped_column(String(1000))
    expected_status: Mapped[int] = mapped_column(Integer, default=200)
    max_latency_ms: Mapped[float] = mapped_column(Float, default=3000)
    samples_required: Mapped[int] = mapped_column(Integer, default=3)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class RecoveryObservation(Base):
    __tablename__ = "recovery_observations"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    policy_id: Mapped[int] = mapped_column(ForeignKey("recovery_policies.id"), index=True)
    payload: Mapped[str] = mapped_column(Text)
    proof_id: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class PatchPolicy(Base):
    """Automatic patch approval and deployment rules with a maintenance window."""

    __tablename__ = "patch_policies"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    auto_approve: Mapped[str] = mapped_column(Text, default="[]")  # JSON list of severities
    categories: Mapped[str] = mapped_column(Text, default="[]")  # JSON list; empty = all
    device_types: Mapped[str] = mapped_column(Text, default="[]")  # JSON list; empty = all
    customer_id: Mapped[int | None] = mapped_column(ForeignKey("customers.id"), nullable=True)
    window_days: Mapped[str] = mapped_column(Text, default="[0,1,2,3,4,5,6]")  # JSON list, Monday = 0 (UTC)
    window_start_hour: Mapped[int] = mapped_column(Integer, default=22)
    window_end_hour: Mapped[int] = mapped_column(Integer, default=4)
    defer_days: Mapped[int] = mapped_column(Integer, default=0)
    reboot: Mapped[str] = mapped_column(String(20), default="if_required")  # never | if_required | always
    last_run_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class AlertThreshold(Base):
    """Raise an alert when a heartbeat metric stays past a limit for N samples."""

    __tablename__ = "alert_thresholds"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    metric: Mapped[str] = mapped_column(String(10))  # cpu | mem | disk
    limit: Mapped[float] = mapped_column(Float)
    samples: Mapped[int] = mapped_column(Integer, default=3)
    severity: Mapped[str] = mapped_column(String(20), default="warning")
    device_type: Mapped[str] = mapped_column(String(30), default="")  # empty = all types
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class Customer(Base):
    """A client company served from this workspace (MSP model)."""

    __tablename__ = "customers"
    portal_help: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())  # Vybe help in the portal
    __table_args__ = (UniqueConstraint("org_id", "name", name="uq_customer_org_name"),)
    ai_autonomy: Mapped[str] = mapped_column(String(10), default="default", server_default="default")  # default | ask | off
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    domain: Mapped[str] = mapped_column(String(255), default="")
    phone: Mapped[str] = mapped_column(String(50), default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class Site(Base):
    """One of a client's offices or locations."""

    __tablename__ = "sites"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    address: Mapped[str] = mapped_column(String(500), default="", server_default="")


class Contact(Base):
    __tablename__ = "contacts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    email: Mapped[str] = mapped_column(String(255), default="")
    phone: Mapped[str] = mapped_column(String(50), default="")
    role: Mapped[str] = mapped_column(String(100), default="")


class Contract(Base):
    """How a customer is billed: hourly, a monthly retainer with included hours, or a fixed fee."""

    __tablename__ = "contracts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20), default="hourly")  # hourly | retainer | fixed
    hourly_rate: Mapped[float] = mapped_column(Float, default=0.0)
    monthly_fee: Mapped[float] = mapped_column(Float, default=0.0)
    included_hours: Mapped[float] = mapped_column(Float, default=0.0)
    per_device_fee: Mapped[float] = mapped_column(Float, default=0.0)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class Invoice(Base):
    """An issued invoice. Lines and total are frozen and covered by a signed proof record."""

    __tablename__ = "invoices"
    __table_args__ = (UniqueConstraint("org_id", "customer_id", "period", name="uq_invoice_period"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"), index=True)
    period: Mapped[str] = mapped_column(String(7))  # YYYY-MM
    lines: Mapped[str] = mapped_column(Text, default="[]")
    total: Mapped[float] = mapped_column(Float, default=0.0)
    proof_id: Mapped[str] = mapped_column(String(32), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)
    paid_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    paid_note: Mapped[str] = mapped_column(String(255), default="", server_default="")
    reminders_sent: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    last_reminder_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Quote(Base):
    """Priced work offered to a client, who accepts or declines it in their portal."""

    __tablename__ = "quotes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"), index=True)
    title: Mapped[str] = mapped_column(String(255))
    lines: Mapped[str] = mapped_column(Text, default="[]")
    total: Mapped[float] = mapped_column(Float, default=0.0)
    status: Mapped[str] = mapped_column(String(20), default="sent")  # sent | accepted | declined | withdrawn
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)
    decided_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decided_by: Mapped[str] = mapped_column(String(255), default="", server_default="")
    proof_id: Mapped[str] = mapped_column(String(32), default="", server_default="")  # signed record of the client's decision


class CannedReply(Base):
    """A saved answer a technician can drop into a ticket and edit before posting."""

    __tablename__ = "canned_replies"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    title: Mapped[str] = mapped_column(String(120))
    body: Mapped[str] = mapped_column(Text)


class EstateItem(Base):
    """One line of a household's emergency inventory. Never a password."""

    __tablename__ = "estate_items"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20), default="other")  # account | document | subscription | other
    title: Mapped[str] = mapped_column(String(200))
    notes: Mapped[str] = mapped_column(String(1000), default="", server_default="")


class OnCallShift(Base):
    """Who is on call between two times. Escalation emails that person."""

    __tablename__ = "oncall_shifts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    starts_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))


class ProofAnchor(Base):
    """An RFC 3161 timestamp from an independent authority over the proof-chain head."""

    __tablename__ = "proof_anchors"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chain_head: Mapped[str] = mapped_column(String(64), index=True)
    last_record_id: Mapped[str] = mapped_column(String(32))
    record_count: Mapped[int] = mapped_column(Integer)
    imprint: Mapped[str] = mapped_column(String(64))
    tsa_url: Mapped[str] = mapped_column(String(500))
    token: Mapped[str] = mapped_column(Text)
    gen_time: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)


class VulnerabilityFinding(Base):
    """A known vulnerability (OSV) affecting software installed on an endpoint."""

    __tablename__ = "vulnerability_findings"
    __table_args__ = (UniqueConstraint("device_id", "vuln_id", "package", name="uq_vuln_device_package"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id"), index=True)
    package: Mapped[str] = mapped_column(String(255))
    version: Mapped[str] = mapped_column(String(255), default="")
    ecosystem: Mapped[str] = mapped_column(String(100), default="")
    vuln_id: Mapped[str] = mapped_column(String(100), index=True)
    aliases: Mapped[str] = mapped_column(Text, default="[]")
    summary: Mapped[str] = mapped_column(Text, default="")
    severity: Mapped[str] = mapped_column(String(20), default="unknown", index=True)
    fixed_version: Mapped[str] = mapped_column(String(255), default="")
    status: Mapped[str] = mapped_column(String(20), default="open", index=True)  # open | resolved
    first_seen: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)
    last_seen: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class ServiceSlo(Base):
    """Error-rate and latency objectives for a service, evaluated against telemetry."""

    __tablename__ = "service_slos"
    __table_args__ = (UniqueConstraint("org_id", "service", name="uq_slo_org_service"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    service: Mapped[str] = mapped_column(String(255))
    max_error_rate: Mapped[float] = mapped_column(Float, default=0.01)
    max_p95_ms: Mapped[float] = mapped_column(Float, default=0.0)  # 0 = no latency objective
    window_minutes: Mapped[int] = mapped_column(Integer, default=15)
    min_requests: Mapped[int] = mapped_column(Integer, default=20)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class PortalLink(Base):
    """A revocable, expiring link that lets a customer contact see their tickets and invoices."""

    __tablename__ = "portal_links"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"), index=True)
    contact_email: Mapped[str] = mapped_column(String(255), default="")
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    expires_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class SalesLead(Base):
    """A prospect for iTechSmart itself (not a tenant's data): from the website form or added by the owner."""

    __tablename__ = "sales_leads"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str] = mapped_column(String(255), index=True)
    company: Mapped[str] = mapped_column(String(200), default="", server_default="")
    website: Mapped[str] = mapped_column(String(255), default="", server_default="")
    role: Mapped[str] = mapped_column(String(120), default="", server_default="")
    company_type: Mapped[str] = mapped_column(String(40), default="", server_default="")  # msp | internal_it | other
    endpoints_estimate: Mapped[int | None] = mapped_column(Integer, nullable=True)
    message: Mapped[str] = mapped_column(Text, default="", server_default="")
    source: Mapped[str] = mapped_column(String(40), default="website", server_default="website")
    consent: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false())  # asked to be contacted
    status: Mapped[str] = mapped_column(String(20), default="new", server_default="new", index=True)
    score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    score_reasons: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")
    ai_summary: Mapped[str] = mapped_column(Text, default="", server_default="")
    auto_followup: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false())
    sequence_step: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    last_contacted_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    unsubscribe_token: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    org_id: Mapped[int | None] = mapped_column(ForeignKey("orgs.id", name="fk_sales_leads_org"), nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="", server_default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class SalesEmail(Base):
    """A sales email: drafted (by AI or a person), approved by the owner for the exact text, then sent."""

    __tablename__ = "sales_emails"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    lead_id: Mapped[int] = mapped_column(ForeignKey("sales_leads.id", name="fk_sales_emails_lead"), index=True)
    step: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    subject: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    body_sha256: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20), default="draft", server_default="draft", index=True)  # draft|approved|sent|rejected|failed
    drafted_by: Mapped[str] = mapped_column(String(80), default="", server_default="")
    approved_by: Mapped[str] = mapped_column(String(255), default="", server_default="")
    approved_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sent_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error: Mapped[str] = mapped_column(String(500), default="", server_default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class OnboardingEmail(Base):
    """A fixed onboarding email sent to a workspace's admin; each template at most once per workspace."""

    __tablename__ = "onboarding_emails"
    __table_args__ = (UniqueConstraint("org_id", "template", name="uq_onboarding_emails_org_template"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id", name="fk_onboarding_emails_org"), index=True)
    template: Mapped[str] = mapped_column(String(40))
    to_email: Mapped[str] = mapped_column(String(255), default="", server_default="")
    sent_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class NetworkDevice(Base):
    """An agentless network device (switch, router, firewall, printer, access point) polled by a collector agent."""

    __tablename__ = "network_devices"
    __table_args__ = (UniqueConstraint("device_id", name="uq_network_devices_device"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id", name="fk_network_devices_org"), index=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id", name="fk_network_devices_device"))
    collector_id: Mapped[int] = mapped_column(ForeignKey("devices.id", name="fk_network_devices_collector"), index=True)
    host: Mapped[str] = mapped_column(String(255))
    port: Mapped[int] = mapped_column(Integer, default=161, server_default="161")
    snmp_version: Mapped[str] = mapped_column(String(4), default="none", server_default="none")  # none | 2c | 3
    snmp_secret_enc: Mapped[str] = mapped_column(Text, default="", server_default="")  # vault-encrypted JSON
    poll_interval_s: Mapped[int] = mapped_column(Integer, default=300, server_default="300")
    vendor: Mapped[str] = mapped_column(String(80), default="", server_default="")
    model: Mapped[str] = mapped_column(String(255), default="", server_default="")
    sys_name: Mapped[str] = mapped_column(String(255), default="", server_default="")
    sys_descr: Mapped[str] = mapped_column(Text, default="", server_default="")
    sys_object_id: Mapped[str] = mapped_column(String(200), default="", server_default="")
    location: Mapped[str] = mapped_column(String(255), default="", server_default="")
    contact: Mapped[str] = mapped_column(String(255), default="", server_default="")
    uptime_s: Mapped[int | None] = mapped_column(Integer, nullable=True)
    interfaces: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")
    neighbors: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")  # LLDP: [{local_port, remote_name, remote_port, ...}]
    ssh_username: Mapped[str] = mapped_column(String(80), default="", server_default="")  # config backups; empty = off
    ssh_port: Mapped[int] = mapped_column(Integer, default=22, server_default="22")
    ssh_host_key: Mapped[str] = mapped_column(Text, default="", server_default="")  # pinned on first successful backup
    config_platform: Mapped[str] = mapped_column(String(20), default="", server_default="")  # ios, junos, ... (auto from vendor if empty)
    if_up: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    if_down: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    reachable: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    snmp_ok: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    last_error: Mapped[str] = mapped_column(String(300), default="", server_default="")
    last_polled_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_poll_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class StorageSample(Base):
    """Used and total bytes of one volume at one time (from the agent's hourly inventory); drives forecasts."""

    __tablename__ = "storage_samples"
    __table_args__ = (
        Index("ix_storage_samples_device_mount_at", "device_id", "mountpoint", "at"),
        Index("ix_storage_samples_device_volume_at", "device_id", "volume_key", "at"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id", name="fk_storage_samples_org"), index=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id", name="fk_storage_samples_device"))
    mountpoint: Mapped[str] = mapped_column(String(1024))
    volume_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    total_bytes: Mapped[int] = mapped_column(BigInteger)
    used_bytes: Mapped[int] = mapped_column(BigInteger)
    at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class BackupRepository(Base):
    """Where backups are kept (S3-compatible, Backblaze B2, Azure or a local/NAS path). Keys and the encryption
    password are vault-encrypted; the encryption password never leaves the tenant's control in plain form."""

    __tablename__ = "backup_repositories"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id", name="fk_backup_repositories_org"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(10))  # s3 | b2 | azure | local
    location: Mapped[str] = mapped_column(String(500))
    secret_enc: Mapped[str] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class BackupPolicy(Base):
    __tablename__ = "backup_policies"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id", name="fk_backup_policies_org"), index=True)
    repository_id: Mapped[int] = mapped_column(ForeignKey("backup_repositories.id", name="fk_backup_policies_repo"))
    name: Mapped[str] = mapped_column(String(120))
    paths: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")
    excludes: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")
    interval_hours: Mapped[int] = mapped_column(Integer, default=24, server_default="24")
    keep_daily: Mapped[int] = mapped_column(Integer, default=7, server_default="7")
    keep_weekly: Mapped[int] = mapped_column(Integer, default=4, server_default="4")
    keep_monthly: Mapped[int] = mapped_column(Integer, default=6, server_default="6")
    restore_test_days: Mapped[int] = mapped_column(Integer, default=7, server_default="7")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class BackupAssignment(Base):
    __tablename__ = "backup_assignments"
    __table_args__ = (UniqueConstraint("policy_id", "device_id", name="uq_backup_assignments_policy_device"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id", name="fk_backup_assignments_org"))
    policy_id: Mapped[int] = mapped_column(ForeignKey("backup_policies.id", name="fk_backup_assignments_policy"))
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id", name="fk_backup_assignments_device"), index=True)
    next_due_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_restore_test_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_success_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_status: Mapped[str] = mapped_column(String(20), default="never", server_default="never")
    last_snapshot: Mapped[str] = mapped_column(String(80), default="", server_default="")
    last_restore_test_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_restore_test_status: Mapped[str] = mapped_column(String(20), default="never", server_default="never")


class BackupRun(Base):
    """One backup, restore test or restore, run by the agent with restic."""

    __tablename__ = "backup_runs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id", name="fk_backup_runs_org"), index=True)
    assignment_id: Mapped[int] = mapped_column(ForeignKey("backup_assignments.id", name="fk_backup_runs_assignment"))
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id", name="fk_backup_runs_device"), index=True)
    kind: Mapped[str] = mapped_column(String(20))  # backup | restore_test | restore
    status: Mapped[str] = mapped_column(String(20), default="queued", server_default="queued")  # queued|running|success|failed
    requested_by: Mapped[str] = mapped_column(String(255), default="", server_default="")
    snapshot_id: Mapped[str] = mapped_column(String(80), default="", server_default="")
    include: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")
    target: Mapped[str] = mapped_column(String(1024), default="", server_default="")
    stats: Mapped[str] = mapped_column(Text, default="{}", server_default="{}")
    error: Mapped[str] = mapped_column(String(1000), default="", server_default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)
    started_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AutoFixSetting(Base):
    """Per-workspace switch for Nemotron's automatic fixes, and which playbooks may run without a person."""

    __tablename__ = "autofix_settings"
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id", name="fk_autofix_settings_org"), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    playbooks: Mapped[str] = mapped_column(Text, default="[]")  # JSON list of enabled playbook keys
    updated_by: Mapped[str] = mapped_column(String(255), default="")
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class AutoFix(Base):
    """One alert Nemotron acted on: the ticket it opened, what ran, how it was checked, how it ended."""

    __tablename__ = "autofixes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id", name="fk_autofixes_org"), index=True)
    alert_id: Mapped[int] = mapped_column(ForeignKey("alerts.id", name="fk_autofixes_alert"), index=True)
    device_id: Mapped[int | None] = mapped_column(ForeignKey("devices.id", name="fk_autofixes_device"), nullable=True, index=True)
    playbook: Mapped[str] = mapped_column(String(40))
    mode: Mapped[str] = mapped_column(String(10), default="auto")  # auto | approval
    status: Mapped[str] = mapped_column(String(20), default="running", index=True)  # running | awaiting_approval | fixed | failed | declined | skipped
    reason: Mapped[str] = mapped_column(Text, default="")
    detail: Mapped[str] = mapped_column(Text, default="{}")
    ticket_id: Mapped[int | None] = mapped_column(ForeignKey("tickets.id", name="fk_autofixes_ticket"), nullable=True)
    run_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    approval_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AiProviderSetting(Base):
    """A workspace's own AI model (instead of Nemotron): provider, model, endpoint and an encrypted API key."""

    __tablename__ = "ai_provider_settings"
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id", name="fk_ai_provider_settings_org"), primary_key=True)
    provider: Mapped[str] = mapped_column(String(20), default="nemotron")
    model: Mapped[str] = mapped_column(String(120), default="")
    base_url: Mapped[str] = mapped_column(String(300), default="")
    key_enc: Mapped[str] = mapped_column(Text, default="")
    key_hint: Mapped[str] = mapped_column(String(12), default="")
    last_test_ok: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    last_test_detail: Mapped[str] = mapped_column(String(300), default="")
    updated_by: Mapped[str] = mapped_column(String(255), default="")
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class ArticleEvidence(Base):
    """Proof behind a knowledge article: the ticket it came from and the signed records it was written from."""

    __tablename__ = "article_evidence"
    article_id: Mapped[int] = mapped_column(ForeignKey("articles.id", name="fk_article_evidence_article"), primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id", name="fk_article_evidence_org"), index=True)
    ticket_id: Mapped[int | None] = mapped_column(ForeignKey("tickets.id", name="fk_article_evidence_ticket"), nullable=True, index=True)
    proof: Mapped[str] = mapped_column(Text, default="[]")  # JSON [{id, what, when, digest}]
    drafted_by: Mapped[str] = mapped_column(String(80), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class NetworkSshKey(Base):
    """The workspace's SSH key for reading network device configurations. The private half never leaves ProofOS and the collector."""

    __tablename__ = "network_ssh_keys"
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id", name="fk_network_ssh_keys_org"), primary_key=True)
    public_key: Mapped[str] = mapped_column(Text)
    private_key_enc: Mapped[str] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class NetworkConfig(Base):
    """One saved configuration of a network device (only stored when it changed), or a failed attempt."""

    __tablename__ = "network_configs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id", name="fk_network_configs_org"), index=True)
    network_device_id: Mapped[int] = mapped_column(ForeignKey("network_devices.id", name="fk_network_configs_nd", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(12), default="queued", index=True)  # queued | running | success | unchanged | failed
    config: Mapped[str] = mapped_column(Text, default="")
    sha256: Mapped[str] = mapped_column(String(64), default="")
    lines_added: Mapped[int] = mapped_column(Integer, default=0)
    lines_removed: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str] = mapped_column(String(400), default="")
    requested_by: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class WebPushKey(Base):
    """The server's VAPID key pair for Web Push (one per installation)."""

    __tablename__ = "web_push_keys"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    private_key_enc: Mapped[str] = mapped_column(Text)
    public_key: Mapped[str] = mapped_column(String(200))


class WebPushSubscription(Base):
    """One phone or browser that receives ProofOS notifications for a person."""

    __tablename__ = "web_push_subscriptions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id", name="fk_web_push_subs_org"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", name="fk_web_push_subs_user", ondelete="CASCADE"), index=True)
    endpoint: Mapped[str] = mapped_column(String(1000), unique=True)
    p256dh: Mapped[str] = mapped_column(String(200))
    auth: Mapped[str] = mapped_column(String(100))
    label: Mapped[str] = mapped_column(String(120), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)
    last_ok_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class WebPushState(Base):
    """Where notifications got to, per workspace, so nothing is sent twice and old alerts are never replayed."""

    __tablename__ = "web_push_state"
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id", name="fk_web_push_state_org"), primary_key=True)
    last_alert_id: Mapped[int] = mapped_column(Integer, default=0)
    last_approval_id: Mapped[int] = mapped_column(Integer, default=0)


class DnaSnapshot(Base):
    """Continuum Infrastructure DNA: a versioned, hashed blueprint of one endpoint (kept only when it changed)."""

    __tablename__ = "dna_snapshots"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id", name="fk_dna_snapshots_org"), index=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id", name="fk_dna_snapshots_device", ondelete="CASCADE"), index=True)
    sha256: Mapped[str] = mapped_column(String(64))
    manifest: Mapped[str] = mapped_column(Text)
    drift: Mapped[str] = mapped_column(Text, default="{}")  # what changed since the previous snapshot
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)


class ContinuumService(Base):
    """A business service and how it must recover: tier, RTO/RPO targets, endpoints, standby, dependencies, runbook."""

    __tablename__ = "continuum_services"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id", name="fk_continuum_services_org"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    tier: Mapped[str] = mapped_column(String(10), default="cold")  # cold | warm | hot
    rto_s: Mapped[int] = mapped_column(Integer, default=3600)
    rpo_s: Mapped[int] = mapped_column(Integer, default=86400)
    device_ids: Mapped[str] = mapped_column(Text, default="[]")
    standby_device_id: Mapped[int | None] = mapped_column(ForeignKey("devices.id", name="fk_continuum_services_standby"), nullable=True)
    depends_on: Mapped[str] = mapped_column(Text, default="[]")  # other service ids
    runbook: Mapped[str] = mapped_column(Text, default="")
    last_status: Mapped[str] = mapped_column(String(12), default="", server_default="")  # readiness at the last check
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class ContinuumDrill(Base):
    """A recovery drill: restores a sample of each endpoint's latest backup and measures recovery time and data age."""

    __tablename__ = "continuum_drills"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id", name="fk_continuum_drills_org"), index=True)
    service_id: Mapped[int] = mapped_column(ForeignKey("continuum_services.id", name="fk_continuum_drills_service", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(12), default="running", index=True)  # running | passed | failed
    detail: Mapped[str] = mapped_column(Text, default="{}")
    requested_by: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class PowerTarget(Base):
    """Something ProofOS can switch on remotely through a collector: a server's management controller (Redfish:
    iDRAC, iLO, Supermicro, XCC), a Wake-on-LAN network card, or a PoE switch port."""

    __tablename__ = "power_targets"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id", name="fk_power_targets_org"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    method: Mapped[str] = mapped_column(String(10))  # redfish | wol | poe
    collector_id: Mapped[int] = mapped_column(ForeignKey("devices.id", name="fk_power_targets_collector"), index=True)
    device_id: Mapped[int | None] = mapped_column(ForeignKey("devices.id", name="fk_power_targets_device"), nullable=True)
    network_device_id: Mapped[int | None] = mapped_column(ForeignKey("network_devices.id", name="fk_power_targets_nd", ondelete="CASCADE"), nullable=True)
    host: Mapped[str] = mapped_column(String(255), default="")  # controller address (redfish)
    mac: Mapped[str] = mapped_column(String(32), default="")
    broadcast: Mapped[str] = mapped_column(String(64), default="")
    poe_index: Mapped[str] = mapped_column(String(20), default="")  # group.port
    secret_enc: Mapped[str] = mapped_column(Text, default="")  # controller username/password, encrypted
    keep_on: Mapped[bool] = mapped_column(Boolean, default=False)
    last_state: Mapped[str] = mapped_column(String(40), default="")
    last_detail: Mapped[str] = mapped_column(String(300), default="")
    last_checked_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class PowerAction(Base):
    """One power action: who asked, approval if needed, what the collector reported."""

    __tablename__ = "power_actions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id", name="fk_power_actions_org"), index=True)
    target_id: Mapped[int] = mapped_column(ForeignKey("power_targets.id", name="fk_power_actions_target", ondelete="CASCADE"), index=True)
    action: Mapped[str] = mapped_column(String(24))  # status | on | off | force_off | restart | force_restart | cycle | restore_policy_on
    status: Mapped[str] = mapped_column(String(20), default="queued", index=True)  # awaiting_approval | queued | running | success | failed | denied
    requested_by: Mapped[str] = mapped_column(String(255), default="")
    approval_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    result: Mapped[str] = mapped_column(String(400), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SecurityPolicy(Base):
    """Per-workspace endpoint security settings. Detailed capture (redacted command lines) is off by default."""

    __tablename__ = "security_policies"
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id", name="fk_security_policies_org"), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    detail: Mapped[bool] = mapped_column(Boolean, default=False)
    logins: Mapped[bool] = mapped_column(Boolean, default=True)
    auto_response: Mapped[bool] = mapped_column(Boolean, default=False)  # low-impact containment without a person, for high-confidence attacks
    watch_paths: Mapped[str] = mapped_column(Text, default="[]")
    notice_by: Mapped[str] = mapped_column(String(255), default="")  # who confirmed the employee-monitoring notice
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class SecurityEvent(Base):
    """One fact reported by an agent (a new process, a listener, a changed file…), with the rule that judged it."""

    __tablename__ = "security_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id", name="fk_security_events_org"), index=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id", name="fk_security_events_device", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(40), index=True)
    summary: Mapped[str] = mapped_column(String(300))
    data: Mapped[str] = mapped_column(Text, default="{}")
    severity: Mapped[str] = mapped_column(String(10), default="info", index=True)  # info | low | medium | high
    rule: Mapped[str] = mapped_column(String(60), default="")
    incident_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)


class SecurityIncident(Base):
    """Related events on one endpoint, with how sure we are, Nemotron's reading, and what response is proposed."""

    __tablename__ = "security_incidents"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id", name="fk_security_incidents_org"), index=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id", name="fk_security_incidents_device", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    severity: Mapped[str] = mapped_column(String(10), default="medium", index=True)
    status: Mapped[str] = mapped_column(String(12), default="open", index=True)  # open | contained | closed | false_positive
    confidence: Mapped[float] = mapped_column(Float, default=0.3)
    rules: Mapped[str] = mapped_column(Text, default="[]")
    analysis: Mapped[str] = mapped_column(Text, default="")  # Nemotron's reading (advice only)
    analysis_engine: Mapped[str] = mapped_column(String(40), default="")
    ai_verdict: Mapped[str] = mapped_column(String(10), default="")  # Nemotron's own likelihood: low | medium | high ("" = not asked / unreachable)
    ai_actions: Mapped[str] = mapped_column(Text, default="[]")  # response actions Nemotron recommends (from the fixed list only)
    ticket_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    last_event_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)
    closed_by: Mapped[str] = mapped_column(String(255), default="")


class SecurityResponse(Base):
    """One containment step: kill a process, block an address, disable an account, isolate an endpoint."""

    __tablename__ = "security_responses"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id", name="fk_security_responses_org"), index=True)
    incident_id: Mapped[int] = mapped_column(ForeignKey("security_incidents.id", name="fk_security_responses_incident", ondelete="CASCADE"), index=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id", name="fk_security_responses_device", ondelete="CASCADE"), index=True)
    action: Mapped[str] = mapped_column(String(20))  # kill_process | block_ip | disable_account | isolate
    params: Mapped[str] = mapped_column(Text, default="{}")
    mode: Mapped[str] = mapped_column(String(10), default="approval")  # auto | approval
    status: Mapped[str] = mapped_column(String(20), default="proposed", index=True)  # proposed | awaiting_approval | queued | running | success | failed | denied | undone
    approval_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    result: Mapped[str] = mapped_column(String(400), default="")
    requested_by: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class M365Connection(Base):
    """A customer's Microsoft 365 tenant that ProofOS backs up (OneDrive files) through a collector endpoint.
    The app secret is vault-encrypted and is only ever sent to the collector that runs the backup."""

    __tablename__ = "m365_connections"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id", name="fk_m365_connections_org"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    tenant_id: Mapped[str] = mapped_column(String(120))
    client_id: Mapped[str] = mapped_column(String(80))
    secret_enc: Mapped[str] = mapped_column(Text)
    policy_id: Mapped[int | None] = mapped_column(ForeignKey("backup_policies.id", name="fk_m365_connections_policy", ondelete="SET NULL"), nullable=True, index=True)
    include_mail: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    include_sharepoint: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    users_found: Mapped[int] = mapped_column(Integer, default=0)
    last_check: Mapped[str] = mapped_column(String(300), default="")
    last_checked_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class NetworkTrap(Base):
    """An SNMP trap a network device sent to its collector (port down or up, restart, failed SNMP login, other)."""

    __tablename__ = "network_traps"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id", name="fk_network_traps_org"), index=True)
    network_device_id: Mapped[int] = mapped_column(ForeignKey("network_devices.id", name="fk_network_traps_nd", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(30))
    summary: Mapped[str] = mapped_column(String(300), default="")
    detail: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)


class Playbook(Base):
    """Steps that solved a problem once, written down for next time. Only an approved version can be applied to a ticket."""

    __tablename__ = "playbooks"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id", name="fk_playbooks_org"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    problem: Mapped[str] = mapped_column(Text, default="")
    steps: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="draft")  # draft | approved
    version: Mapped[int] = mapped_column(Integer, default=1)
    drafted_by: Mapped[str] = mapped_column(String(20), default="person")  # nemotron | template | person
    source_ticket_id: Mapped[int | None] = mapped_column(ForeignKey("tickets.id", name="fk_playbooks_ticket", ondelete="SET NULL"), nullable=True)
    proof_id: Mapped[str] = mapped_column(String(64), default="")
    approved_by: Mapped[str] = mapped_column(String(255), default="")
    uses: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class FlowWindow(Base):
    """A few minutes of NetFlow/IPFIX totals for one network device: overall volume and its largest conversations."""

    __tablename__ = "flow_windows"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id", name="fk_flow_windows_org"), index=True)
    network_device_id: Mapped[int] = mapped_column(ForeignKey("network_devices.id", name="fk_flow_windows_nd", ondelete="CASCADE"), index=True)
    bytes: Mapped[int] = mapped_column(BigInteger, default=0)
    flows: Mapped[int] = mapped_column(Integer, default=0)
    top: Mapped[str] = mapped_column(Text, default="[]")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)


class ClientReportIssue(Base):
    """A monthly report as it was issued to a client. `content` is frozen; its SHA-256 is in the signed receipt `proof_id`."""

    __tablename__ = "client_report_issues"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id", ondelete="CASCADE"), index=True)
    month: Mapped[str] = mapped_column(String(7))
    content: Mapped[str] = mapped_column(Text)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    proof_id: Mapped[str] = mapped_column(String(64), default="", server_default="")
    created_by: Mapped[str] = mapped_column(String(255), default="", server_default="")
    revoked: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class ClientDocLink(Base):
    """A documentation page that applies to one computer, one service or one of the client's sites."""

    __tablename__ = "client_doc_links"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    doc_id: Mapped[int] = mapped_column(ForeignKey("client_docs.id", ondelete="CASCADE"), index=True)
    device_id: Mapped[int | None] = mapped_column(ForeignKey("devices.id", ondelete="CASCADE"), nullable=True, index=True)
    node_id: Mapped[int | None] = mapped_column(ForeignKey("service_nodes.id", ondelete="CASCADE"), nullable=True, index=True)
    site_id: Mapped[int | None] = mapped_column(ForeignKey("sites.id", name="fk_client_doc_links_site", ondelete="CASCADE"), nullable=True, index=True)


class ClientDoc(Base):
    """One page of documentation about a client. Editing it clears the verification."""

    __tablename__ = "client_docs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    review_every_days: Mapped[int] = mapped_column(Integer, default=180, server_default="180")
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    verified_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    verified_by: Mapped[str] = mapped_column(String(255), default="", server_default="")
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_by: Mapped[str] = mapped_column(String(255), default="", server_default="")


class PortalHelpChat(Base):
    """A portal user's conversation with Vybe. Kept server-side so what is handed to a technician is what was really said."""

    __tablename__ = "portal_help_chats"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id", ondelete="CASCADE"), index=True)
    contact_email: Mapped[str] = mapped_column(String(255), index=True)
    computer: Mapped[str] = mapped_column(String(255), default="", server_default="")
    device_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    messages: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")  # JSON [{"from": "you"|"vybe", "text": ...}]
    status: Mapped[str] = mapped_column(String(12), default="open", server_default="open")  # open | solved | sent
    urgent: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    ticket_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)
