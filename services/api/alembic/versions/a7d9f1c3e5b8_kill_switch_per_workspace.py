"""kill switch: one for each workspace instead of one for everybody"""
import sqlalchemy as sa
from alembic import op

revision = "a7d9f1c3e5b8"
down_revision = "e1a3c5d7f9b2"
branch_labels = None
depends_on = None


def _table(name: str, *columns):
    return op.create_table(name, *columns, sa.Column("engaged", sa.Boolean(), nullable=False), sa.Column("reason", sa.String(255), nullable=False),
                           sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False))


def upgrade() -> None:
    bind = op.get_bind()
    old = bind.execute(sa.text("SELECT engaged, reason, updated_at FROM kill_switch WHERE id = 1")).first()
    op.drop_table("kill_switch")
    new = _table("kill_switch", sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id", name="fk_kill_switch_org"), primary_key=True, autoincrement=False))
    if old is not None and old.engaged:  # it stopped everyone; it keeps doing so until each workspace releases it
        for (org_id,) in bind.execute(sa.text("SELECT id FROM orgs")).all():
            bind.execute(new.insert().values(org_id=org_id, engaged=True, reason=old.reason, updated_at=sa.func.now()))


def downgrade() -> None:
    bind = op.get_bind()
    engaged = bind.execute(sa.text("SELECT reason FROM kill_switch WHERE engaged ORDER BY org_id")).first()
    op.drop_table("kill_switch")
    old = _table("kill_switch", sa.Column("id", sa.Integer(), primary_key=True))
    if engaged is not None:  # stopping too much is safer than starting what someone stopped
        bind.execute(old.insert().values(id=1, engaged=True, reason=engaged.reason, updated_at=sa.func.now()))
