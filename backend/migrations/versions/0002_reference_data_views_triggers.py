"""Reference data (roles, permissions, queues with SLA policy, BANKING77 intents), the authorized_active_chunks view
and the append-only audit trigger.

Revision ID: 0002
Revises: 0001
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ROLES = [(1, "CUSTOMER", "Creates and follows own tickets"), (2, "AGENT", "Works tickets in an authorized queue"),
         (3, "ADMIN", "Administrator / manager")]

PERMISSIONS = {
    "tickets.create": ("CUSTOMER",),
    "tickets.read": ("CUSTOMER", "AGENT", "ADMIN"),
    "tickets.reply": ("CUSTOMER", "AGENT", "ADMIN"),
    "tickets.reopen": ("CUSTOMER", "ADMIN"),
    "feedback.submit": ("CUSTOMER",),
    "knowledge.search_public": ("CUSTOMER", "AGENT", "ADMIN"),
    "tickets.reply_internal": ("AGENT", "ADMIN"),
    "tickets.transition": ("AGENT", "ADMIN"),
    "tickets.claim": ("AGENT",),
    "tickets.escalate": ("AGENT", "ADMIN"),
    "matches.read": ("AGENT", "ADMIN"),
    "matches.decide": ("AGENT", "ADMIN"),
    "duplicates.review": ("AGENT", "ADMIN"),
    "knowledge.search_internal": ("AGENT", "ADMIN"),
    "knowledge.draft": ("AGENT", "ADMIN"),
    "predict.use": ("AGENT", "ADMIN"),
    "tickets.assign": ("ADMIN",),
    "users.manage": ("ADMIN",),
    "knowledge.publish": ("ADMIN",),
    "analytics.read": ("ADMIN",),
    "audit.read": ("ADMIN",),
    "models.read": ("ADMIN",),
    "reports.create": ("ADMIN",),
    "jobs.manage": ("ADMIN",),
}

# (id, code, name, first-response minutes, resolution hours, customer selectable). Fictional SLA policy.
QUEUES = [
    (1, "CARDS", "Cards & Security", 60, 24, True),
    (2, "PAYMENTS", "Payments & Refunds", 120, 48, True),
    (3, "CASH", "Cash & ATM", 120, 72, True),
    (4, "TRANSFERS", "Transfers & FX", 120, 48, True),
    (5, "ACCOUNT", "Account & Identity", 240, 72, True),
    (6, "ESCALATIONS", "Escalations", 30, 24, False),
    (7, "TRIAGE", "Manual triage", 240, 72, False),
]

# (id, BANKING77 intent, routing queue, has curated articles). Ids are the dataset label + 1.
INTENTS = [
    (1, 'activate_my_card', 'CARDS', False),
    (2, 'age_limit', 'ACCOUNT', False),
    (3, 'apple_pay_or_google_pay', 'CARDS', False),
    (4, 'atm_support', 'CASH', False),
    (5, 'automatic_top_up', 'PAYMENTS', False),
    (6, 'balance_not_updated_after_bank_transfer', 'TRANSFERS', False),
    (7, 'balance_not_updated_after_cheque_or_cash_deposit', 'PAYMENTS', False),
    (8, 'beneficiary_not_allowed', 'TRANSFERS', False),
    (9, 'cancel_transfer', 'TRANSFERS', False),
    (10, 'card_about_to_expire', 'CARDS', False),
    (11, 'card_acceptance', 'CARDS', False),
    (12, 'card_arrival', 'CARDS', True),
    (13, 'card_delivery_estimate', 'CARDS', False),
    (14, 'card_linking', 'CARDS', False),
    (15, 'card_not_working', 'CARDS', False),
    (16, 'card_payment_fee_charged', 'PAYMENTS', True),
    (17, 'card_payment_not_recognised', 'CARDS', False),
    (18, 'card_payment_wrong_exchange_rate', 'TRANSFERS', False),
    (19, 'card_swallowed', 'CASH', False),
    (20, 'cash_withdrawal_charge', 'CASH', True),
    (21, 'cash_withdrawal_not_recognised', 'CARDS', False),
    (22, 'change_pin', 'CARDS', False),
    (23, 'compromised_card', 'CARDS', True),
    (24, 'contactless_not_working', 'CARDS', False),
    (25, 'country_support', 'ACCOUNT', False),
    (26, 'declined_card_payment', 'PAYMENTS', True),
    (27, 'declined_cash_withdrawal', 'CASH', False),
    (28, 'declined_transfer', 'TRANSFERS', False),
    (29, 'direct_debit_payment_not_recognised', 'PAYMENTS', False),
    (30, 'disposable_card_limits', 'CARDS', False),
    (31, 'edit_personal_details', 'ACCOUNT', False),
    (32, 'exchange_charge', 'TRANSFERS', False),
    (33, 'exchange_rate', 'TRANSFERS', True),
    (34, 'exchange_via_app', 'TRANSFERS', False),
    (35, 'extra_charge_on_statement', 'PAYMENTS', False),
    (36, 'failed_transfer', 'TRANSFERS', True),
    (37, 'fiat_currency_support', 'TRANSFERS', False),
    (38, 'get_disposable_virtual_card', 'CARDS', False),
    (39, 'get_physical_card', 'CARDS', False),
    (40, 'getting_spare_card', 'CARDS', False),
    (41, 'getting_virtual_card', 'CARDS', False),
    (42, 'lost_or_stolen_card', 'CARDS', True),
    (43, 'lost_or_stolen_phone', 'ACCOUNT', False),
    (44, 'order_physical_card', 'CARDS', False),
    (45, 'passcode_forgotten', 'ACCOUNT', True),
    (46, 'pending_card_payment', 'PAYMENTS', True),
    (47, 'pending_cash_withdrawal', 'CASH', False),
    (48, 'pending_top_up', 'PAYMENTS', False),
    (49, 'pending_transfer', 'TRANSFERS', False),
    (50, 'pin_blocked', 'CARDS', True),
    (51, 'receiving_money', 'TRANSFERS', False),
    (52, 'Refund_not_showing_up', 'PAYMENTS', False),
    (53, 'request_refund', 'PAYMENTS', True),
    (54, 'reverted_card_payment?', 'PAYMENTS', False),
    (55, 'supported_cards_and_currencies', 'CARDS', False),
    (56, 'terminate_account', 'ACCOUNT', True),
    (57, 'top_up_by_bank_transfer_charge', 'PAYMENTS', False),
    (58, 'top_up_by_card_charge', 'PAYMENTS', False),
    (59, 'top_up_by_cash_or_cheque', 'PAYMENTS', False),
    (60, 'top_up_failed', 'PAYMENTS', True),
    (61, 'top_up_limits', 'PAYMENTS', False),
    (62, 'top_up_reverted', 'PAYMENTS', False),
    (63, 'topping_up_by_card', 'PAYMENTS', False),
    (64, 'transaction_charged_twice', 'PAYMENTS', True),
    (65, 'transfer_fee_charged', 'TRANSFERS', False),
    (66, 'transfer_into_account', 'TRANSFERS', False),
    (67, 'transfer_not_received_by_recipient', 'TRANSFERS', True),
    (68, 'transfer_timing', 'TRANSFERS', False),
    (69, 'unable_to_verify_identity', 'ACCOUNT', False),
    (70, 'verify_my_identity', 'ACCOUNT', True),
    (71, 'verify_source_of_funds', 'ACCOUNT', False),
    (72, 'verify_top_up', 'PAYMENTS', False),
    (73, 'virtual_card_not_working', 'CARDS', False),
    (74, 'visa_or_mastercard', 'CARDS', False),
    (75, 'why_verify_identity', 'ACCOUNT', False),
    (76, 'wrong_amount_of_cash_received', 'CASH', True),
    (77, 'wrong_exchange_rate_for_cash_withdrawal', 'CASH', False),
]

AUTHORIZED_ACTIVE_CHUNKS = """
CREATE VIEW authorized_active_chunks AS
SELECT c.id, c.article_id, c.article_version, c.chunk_no, c.text, c.embedding, c.embedding_model,
       a.article_key, a.title, a.visibility, a.restricted_queue_id, a.intent_id
FROM article_chunks c
JOIN knowledge_articles a ON a.id = c.article_id AND c.article_version = a.indexed_version
WHERE a.status = 'PUBLISHED'
"""


def upgrade() -> None:
    bind = op.get_bind()
    queue_id = {code: qid for qid, code, *_ in QUEUES}
    role_id = {name: rid for rid, name, _ in ROLES}
    for rid, name, desc in ROLES:
        bind.execute(sa.text("INSERT INTO roles (id, name, description) VALUES (:i, :n, :d)"), {"i": rid, "n": name, "d": desc})
    for pid, (code, roles) in enumerate(PERMISSIONS.items(), 1):
        bind.execute(sa.text("INSERT INTO permissions (id, code, description) VALUES (:i, :c, '')"), {"i": pid, "c": code})
        for r in roles:
            bind.execute(sa.text("INSERT INTO role_permissions (role_id, permission_id) VALUES (:r, :p)"), {"r": role_id[r], "p": pid})
    for qid, code, name, frm, rh, selectable in QUEUES:
        bind.execute(
            sa.text("INSERT INTO queues (id, code, name, first_response_minutes, resolution_hours, customer_selectable, active) "
                    "VALUES (:i, :c, :n, :f, :r, :s, true)"),
            {"i": qid, "c": code, "n": name, "f": frm, "r": rh, "s": selectable},
        )
    for iid, name, queue, covered in INTENTS:
        bind.execute(sa.text("INSERT INTO intents (id, name, queue_id, has_articles) VALUES (:i, :n, :q, :h)"),
                     {"i": iid, "n": name, "q": queue_id[queue], "h": covered})
    op.execute(AUTHORIZED_ACTIVE_CHUNKS)
    op.execute("""
        CREATE FUNCTION audit_logs_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'audit_logs is append-only';
        END $$;
    """)
    op.execute("""
        CREATE TRIGGER audit_logs_no_update_delete BEFORE UPDATE OR DELETE ON audit_logs
        FOR EACH ROW EXECUTE FUNCTION audit_logs_append_only();
    """)


def downgrade() -> None:
    # Reference rows are referenced by application data; refuse rather than cascade-delete tickets or users.
    in_use = op.get_bind().execute(sa.text("SELECT EXISTS (SELECT 1 FROM users) OR EXISTS (SELECT 1 FROM tickets)")).scalar()
    if in_use:
        raise RuntimeError("Downgrading 0002 would orphan application data; empty the database first (scripts/seed_demo.py --reset is for demos)")
    op.execute("DROP TRIGGER IF EXISTS audit_logs_no_update_delete ON audit_logs")
    op.execute("DROP FUNCTION IF EXISTS audit_logs_append_only()")
    op.execute("DROP VIEW IF EXISTS authorized_active_chunks")
    for table in ("role_permissions", "user_roles", "permissions", "roles", "intents", "queues"):
        op.execute(f"DELETE FROM {table}")
