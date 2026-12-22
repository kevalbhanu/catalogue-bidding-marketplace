"""auction engine: auctions, bids, INR currency

Revision ID: 0003
Revises: 0002
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | Sequence[str] | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Prices were always single-currency; the column makes the currency explicit.
    op.add_column(
        "products",
        sa.Column(
            "currency", sa.String(length=3), server_default="INR", nullable=False
        ),
    )
    op.create_check_constraint(
        op.f("ck_products_currency_inr"), "products", "currency = 'INR'"
    )
    op.create_table(
        "auctions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "SCHEDULED",
                "LIVE",
                "ENDED",
                "SETTLED",
                name="status",
                native_enum=False,
                length=20,
                create_constraint=True,
            ),
            server_default="SCHEDULED",
            nullable=False,
        ),
        sa.Column("current_price", sa.Numeric(12, 2), nullable=False),
        sa.Column("bid_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("winner_user_id", sa.Uuid(), nullable=True),
        sa.Column("winning_bid_amount", sa.Numeric(12, 2), nullable=True),
        sa.Column("settled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "bid_count >= 0", name=op.f("ck_auctions_bid_count_non_negative")
        ),
        sa.CheckConstraint(
            "current_price >= 0", name=op.f("ck_auctions_current_price_non_negative")
        ),
        sa.CheckConstraint(
            "(winner_user_id IS NULL) = (winning_bid_amount IS NULL)",
            name=op.f("ck_auctions_winner_and_amount_together"),
        ),
        sa.CheckConstraint(
            "status <> 'SETTLED' OR settled_at IS NOT NULL",
            name=op.f("ck_auctions_settled_requires_timestamp"),
        ),
        sa.CheckConstraint(
            "status = 'SETTLED' OR (settled_at IS NULL AND winner_user_id IS NULL)",
            name=op.f("ck_auctions_result_only_when_settled"),
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f("fk_auctions_product_id_products"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["winner_user_id"],
            ["users.id"],
            name=op.f("fk_auctions_winner_user_id_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_auctions")),
        sa.UniqueConstraint("product_id", name=op.f("uq_auctions_product_id")),
    )
    op.create_index(op.f("ix_auctions_status"), "auctions", ["status"], unique=False)
    op.create_table(
        "bids",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("auction_id", sa.Uuid(), nullable=False),
        sa.Column("bidder_id", sa.Uuid(), nullable=False),
        sa.Column("amount", sa.Numeric(12, 2), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("amount > 0", name=op.f("ck_bids_amount_positive")),
        sa.ForeignKeyConstraint(
            ["auction_id"],
            ["auctions.id"],
            name=op.f("fk_bids_auction_id_auctions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["bidder_id"],
            ["users.id"],
            name=op.f("fk_bids_bidder_id_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bids")),
    )
    op.create_index(
        "ix_bids_auction_id_created_at",
        "bids",
        ["auction_id", sa.text("created_at DESC")],
        unique=False,
    )
    op.create_index(
        "ix_bids_bidder_id_created_at",
        "bids",
        ["bidder_id", sa.text("created_at DESC")],
        unique=False,
    )
    # Accepted bids are immutable: no UPDATE, and no direct DELETE. A DELETE is only
    # allowed while its auction row is already gone, i.e. during ON DELETE CASCADE
    # (the cascade runs after the parent row is deleted, so the parent is invisible).
    op.execute(
        """
        CREATE FUNCTION bids_reject_update() RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'bids are immutable';
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        "CREATE TRIGGER bids_immutable BEFORE UPDATE ON bids "
        "FOR EACH ROW EXECUTE FUNCTION bids_reject_update()"
    )
    op.execute(
        """
        CREATE FUNCTION bids_reject_delete() RETURNS trigger AS $$
        BEGIN
            IF EXISTS (SELECT 1 FROM auctions WHERE id = OLD.auction_id) THEN
                RAISE EXCEPTION 'bids are immutable';
            END IF;
            RETURN OLD;
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        "CREATE TRIGGER bids_no_delete BEFORE DELETE ON bids "
        "FOR EACH ROW EXECUTE FUNCTION bids_reject_delete()"
    )
    # Backfill: one auction per existing auction product. Historical auctions are
    # left ENDED (not SETTLED); the settlement service processes them safely.
    op.execute(
        """
        INSERT INTO auctions (id, product_id, status, current_price, bid_count)
        SELECT gen_random_uuid(), id,
               CASE WHEN now() < auction_start_at THEN 'SCHEDULED'
                    WHEN now() < auction_end_at THEN 'LIVE'
                    ELSE 'ENDED' END,
               starting_price, 0
        FROM products WHERE listing_type = 'AUCTION'
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS bids_no_delete ON bids")
    op.execute("DROP FUNCTION IF EXISTS bids_reject_delete()")
    op.execute("DROP TRIGGER IF EXISTS bids_immutable ON bids")
    op.execute("DROP FUNCTION IF EXISTS bids_reject_update()")
    op.drop_index("ix_bids_bidder_id_created_at", table_name="bids")
    op.drop_index("ix_bids_auction_id_created_at", table_name="bids")
    op.drop_table("bids")
    op.drop_index(op.f("ix_auctions_status"), table_name="auctions")
    op.drop_table("auctions")
    op.drop_constraint(op.f("ck_products_currency_inr"), "products", type_="check")
    op.drop_column("products", "currency")
