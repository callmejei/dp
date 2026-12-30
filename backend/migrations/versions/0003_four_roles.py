"""Four roles: admin, data engineer, steward and owner"""

import json
import uuid

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

STEWARD = {"name": "Steward review", "rule": "steward", "group": ""}
OLD_DEFAULT = [("Business steward", "steward"), ("Business owner", "business_owner")]


def upgrade() -> None:
    db = op.get_bind()
    # Nobody gets more rights by this change: an administrator gives these groups a new role if they need one.
    db.execute(sa.text("DELETE FROM dps.role_mappings WHERE role IN ('approver', 'auditor')"))

    # Approval steps that an administrator made without the approver role stay as they are.
    rows = db.execute(sa.text("SELECT id, classification, version, steps FROM dps.workflow_definitions WHERE active"))
    for row in rows.all():
        rules = [(x["name"], x["rule"]) for x in row.steps]
        if rules != OLD_DEFAULT and all(rule != "approver" for _, rule in rules):
            continue
        db.execute(sa.text("UPDATE dps.workflow_definitions SET active = false WHERE id = :id"), {"id": row.id})
        db.execute(
            sa.text(
                "INSERT INTO dps.workflow_definitions (id, classification, version, active, steps) "
                "VALUES (:id, :classification, :version, true, CAST(:steps AS jsonb))"
            ),
            {
                "id": str(uuid.uuid4()),
                "classification": row.classification,
                "version": row.version + 1,
                "steps": json.dumps([STEWARD]),
            },
        )

    # Reviews in progress lose the steps that nobody can decide any more, but never end without a decision.
    rows = db.execute(sa.text("SELECT id, current_step, steps FROM dps.approval_requests WHERE status = 'OPEN'"))
    for row in rows.all():
        steps = [x for i, x in enumerate(row.steps) if i < row.current_step or x["rule"] != "approver"]
        if len(steps) <= row.current_step:
            steps.append(STEWARD)
        if steps != row.steps:
            db.execute(
                sa.text("UPDATE dps.approval_requests SET steps = CAST(:steps AS jsonb) WHERE id = :id"),
                {"id": row.id, "steps": json.dumps(steps)},
            )


def downgrade() -> None:
    raise RuntimeError("Restore the backup instead.")
