"""Фаза 1 MVP: города, сотрудники салона, no_show, is_paid

Revision ID: c3a91d5e7f20
Revises: b7e4c9a1f2d3
Create Date: 2026-12-20 12:00:00

ДОБАВЛЕНО 20.12.2026 (Фаза 1 MVP веб-приложения):
  • ``cities`` — справочник городов (первый шаг каталога у клиента),
    сид: Москва, Санкт-Петербург, Екатеринбург, Новосибирск, Казань,
    Волгоград, Волжский;
  • ``salons.city_id`` — привязка заведения к городу (nullable, чтобы
    миграция не ломала существующие записи; backfill — Москва);
  • ``salon_staff`` — членство пользователя в салоне с ролью
    owner/admin/master (многие-ко-многим: человек может работать в
    нескольких точках);
  • ``users.role`` получает значение ``staff`` (сотрудник без профиля
    мастера);
  • ``appointments.status`` получает значение ``no_show`` (неявка);
  • ``appointments.is_paid`` — признак оплаты для подсветки в сетке.

Backfill:
  • владелец каждого салона становится сотрудником с ролью ``owner``;
  • каждый мастер становится сотрудником с ролью ``master``.
Так интерфейс сотрудника сразу показывает существующие заведения.
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c3a91d5e7f20"
down_revision: Union[str, Sequence[str], None] = "b7e4c9a1f2d3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_CITIES = (
    "Москва",
    "Санкт-Петербург",
    "Екатеринбург",
    "Новосибирск",
    "Казань",
    "Волгоград",
    "Волжский",
)


def upgrade() -> None:
    # ── 1. Новые значения enum ──
    # ALTER TYPE ... ADD VALUE нельзя выполнять в транзакции вместе с
    # использованием значения, поэтому — отдельный autocommit-блок.
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE userrole ADD VALUE IF NOT EXISTS 'staff'")
        op.execute("ALTER TYPE recordstatus ADD VALUE IF NOT EXISTS 'no_show'")

    # ── 2. Города ──
    op.create_table(
        "cities",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column(
            "is_active",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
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
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_cities_id", "cities", ["id"])
    op.create_index("ix_cities_name", "cities", ["name"], unique=True)

    cities_table = sa.table(
        "cities",
        sa.column("name", sa.String),
    )
    op.bulk_insert(
        cities_table,
        [{"name": name} for name in _CITIES],
    )

    # ── 3. Салон → город ──
    op.add_column("salons", sa.Column("city_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        "fk_salons_city_id",
        "salons",
        "cities",
        ["city_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_salons_city_id", "salons", ["city_id"])

    # Существующие салоны без города относим к Москве, чтобы они не
    # выпадали из каталога с фильтром по городу.
    op.execute(
        """
        UPDATE salons
        SET city_id = (SELECT id FROM cities WHERE name = 'Москва')
        WHERE city_id IS NULL
        """
    )

    # ── 4. Признак оплаты ──
    op.add_column(
        "appointments",
        sa.Column(
            "is_paid",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )

    # ── 5. Сотрудники салона ──
    op.create_table(
        "salon_staff",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("salon_id", sa.Integer(), nullable=False),
        sa.Column(
            "position",
            sa.Enum(
                "owner",
                "admin",
                "master",
                name="staffposition",
            ),
            nullable=False,
        ),
        sa.Column(
            "is_active",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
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
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["salon_id"], ["salons.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "user_id", "salon_id", name="uq_salon_staff_user_salon"
        ),
    )
    op.create_index("ix_salon_staff_id", "salon_staff", ["id"])
    op.create_index("ix_salon_staff_user_id", "salon_staff", ["user_id"])
    op.create_index("ix_salon_staff_salon_id", "salon_staff", ["salon_id"])

    # ── 6. Backfill: владельцы и мастера становятся сотрудниками ──
    op.execute(
        """
        INSERT INTO salon_staff
            (user_id, salon_id, position, is_active, created_at, updated_at)
        SELECT owner_id, id, 'owner', true, now(), now()
        FROM salons
        ON CONFLICT (user_id, salon_id) DO NOTHING
        """
    )
    op.execute(
        """
        INSERT INTO salon_staff
            (user_id, salon_id, position, is_active, created_at, updated_at)
        SELECT user_id, salon_id, 'master', true, now(), now()
        FROM masters
        ON CONFLICT (user_id, salon_id) DO NOTHING
        """
    )


def downgrade() -> None:
    op.drop_index("ix_salon_staff_salon_id", table_name="salon_staff")
    op.drop_index("ix_salon_staff_user_id", table_name="salon_staff")
    op.drop_index("ix_salon_staff_id", table_name="salon_staff")
    op.drop_table("salon_staff")
    op.execute("DROP TYPE IF EXISTS staffposition")

    op.drop_column("appointments", "is_paid")

    op.drop_index("ix_salons_city_id", table_name="salons")
    op.drop_constraint("fk_salons_city_id", "salons", type_="foreignkey")
    op.drop_column("salons", "city_id")

    op.drop_index("ix_cities_name", table_name="cities")
    op.drop_index("ix_cities_id", table_name="cities")
    op.drop_table("cities")
    # Значения enum (userrole.staff, recordstatus.no_show) не удаляем:
    # PostgreSQL не поддерживает удаление значения из enum без пересоздания
    # типа, а данные с этими значениями могут уже существовать.
