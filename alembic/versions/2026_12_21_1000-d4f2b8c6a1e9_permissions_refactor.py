"""Рефакторинг: один аккаунт + права, слияние masters в salon_staff

Revision ID: d4f2b8c6a1e9
Revises: c3a91d5e7f20
Create Date: 2026-12-21 10:00:00

ДОБАВЛЕНО 21.12.2026 (рефакторинг концепции):
  • ``salon_staff.permissions`` (JSON-массив) заменяет enum ``position``:
    владелец выдаёт и забирает функции индивидуально;
  • ``salon_staff.description`` — перенесено из ``masters``;
  • таблица ``masters`` удалена: исполнитель — сотрудник с услугами и
    графиком. ``appointments.master_id`` → ``staff_id``;
  • ``master_services`` → ``staff_services``;
  • ``master_working_hours`` / ``master_breaks`` / ``master_time_off`` →
    ``staff_*`` с FK на ``salon_staff``;
  • ``users.role``: значение ``master`` переведено в ``staff``.

Перенос данных:
  * права из ``position``: owner → все, admin → все кроме staff.manage /
    analytics.view / salon.delete, master → только schedule.own;
  * услуги, график и записи перевешиваются с ``masters.id`` на
    ``salon_staff.id`` по паре (user_id, salon_id) — эта пара уникальна
    в обеих таблицах.

Откат восстанавливает прежнюю структуру. На непустой БД он best-effort:
записи сотрудников без профиля мастера при откате удаляются (для пустой БД —
обычный сценарий CI — откат точен).
"""

import json
from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op
from app.models.enums import PERMISSION_TEMPLATES

# revision identifiers, used by Alembic.
revision: str = "d4f2b8c6a1e9"
down_revision: Union[str, Sequence[str], None] = "c3a91d5e7f20"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _json(values: frozenset[str]) -> str:
    """JSON-литерал набора прав для SQL."""
    return json.dumps(sorted(values), ensure_ascii=False)


_OWNER_JSON = _json(PERMISSION_TEMPLATES["owner"])
_ADMIN_JSON = _json(PERMISSION_TEMPLATES["admin"])
_MASTER_JSON = _json(PERMISSION_TEMPLATES["master"])


def upgrade() -> None:
    # ─────────── 1. salon_staff: права вместо position ───────────
    op.add_column(
        "salon_staff", sa.Column("permissions", sa.JSON(), nullable=True)
    )
    op.add_column(
        "salon_staff",
        sa.Column("description", sa.String(length=500), nullable=True),
    )

    op.execute(
        f"""
        UPDATE salon_staff
        SET permissions = CASE position::text
            WHEN 'owner' THEN '{_OWNER_JSON}'::json
            WHEN 'admin' THEN '{_ADMIN_JSON}'::json
            ELSE '{_MASTER_JSON}'::json
        END
        WHERE permissions IS NULL
        """
    )

    op.alter_column(
        "salon_staff",
        "permissions",
        nullable=False,
        server_default=sa.text("'[]'::json"),
    )
    op.drop_column("salon_staff", "position")

    # ─────────── 2. Каждый мастер обязан иметь членство ───────────
    # В норме оно уже создано (миграцией c3a91d5e7f20 и create_master),
    # но подстрахуемся, иначе map ниже потеряет записи.
    op.execute(
        f"""
        INSERT INTO salon_staff
            (user_id, salon_id, permissions, is_active, created_at, updated_at)
        SELECT m.user_id, m.salon_id, '{_MASTER_JSON}'::json, true, now(), now()
        FROM masters AS m
        WHERE NOT EXISTS (
            SELECT 1 FROM salon_staff s
            WHERE s.user_id = m.user_id AND s.salon_id = m.salon_id
        )
        """
    )

    # ─────────── 3. master_services → staff_services ───────────
    op.rename_table("master_services", "staff_services")
    op.alter_column(
        "staff_services", "master_id", new_column_name="staff_id"
    )
    # Значения пока ссылаются на masters — снимаем старые FK до UPDATE.
    op.drop_constraint(
        "master_services_master_id_fkey", "staff_services", type_="foreignkey"
    )
    op.drop_constraint(
        "master_services_service_id_fkey", "staff_services", type_="foreignkey"
    )
    op.execute(
        """
        UPDATE staff_services AS ss
        SET staff_id = s.id
        FROM masters AS m
        JOIN salon_staff AS s
          ON s.user_id = m.user_id AND s.salon_id = m.salon_id
        WHERE ss.staff_id = m.id
        """
    )
    op.execute(
        "ALTER TABLE staff_services "
        "RENAME CONSTRAINT master_services_pkey TO staff_services_pkey"
    )
    op.create_foreign_key(
        "staff_services_staff_id_fkey",
        "staff_services",
        "salon_staff",
        ["staff_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "staff_services_service_id_fkey",
        "staff_services",
        "services",
        ["service_id"],
        ["id"],
        ondelete="CASCADE",
    )

    # ─────────── 4. График: master_* → staff_* ───────────
    _rename_schedule_table(
        old="master_working_hours",
        new="staff_working_hours",
        old_fk="master_working_hours_master_id_fkey",
        old_pk="master_working_hours_pkey",
        new_pk="staff_working_hours_pkey",
        rename_constraints=[
            (
                "uq_master_working_hours_master_weekday",
                "uq_staff_working_hours_staff_weekday",
            ),
            ("ck_master_working_hours_weekday", "ck_staff_working_hours_weekday"),
            ("ck_master_working_hours_order", "ck_staff_working_hours_order"),
        ],
        old_index="ix_master_working_hours_master_id",
        new_index="ix_staff_working_hours_staff_id",
    )
    _rename_schedule_table(
        old="master_breaks",
        new="staff_breaks",
        old_fk="master_breaks_master_id_fkey",
        old_pk="master_breaks_pkey",
        new_pk="staff_breaks_pkey",
        rename_constraints=[
            ("ck_master_breaks_weekday", "ck_staff_breaks_weekday"),
            ("ck_master_breaks_order", "ck_staff_breaks_order"),
        ],
        old_index="ix_master_breaks_master_weekday",
        new_index="ix_staff_breaks_staff_weekday",
    )
    _rename_schedule_table(
        old="master_time_off",
        new="staff_time_off",
        old_fk="master_time_off_master_id_fkey",
        old_pk="master_time_off_pkey",
        new_pk="staff_time_off_pkey",
        rename_constraints=[
            ("ck_master_time_off_order", "ck_staff_time_off_order"),
        ],
        old_index="ix_master_time_off_master_from",
        new_index="ix_staff_time_off_staff_from",
    )

    # ─────────── 5. Записи: master_id → staff_id ───────────
    op.execute(
        "ALTER TABLE appointments "
        "DROP CONSTRAINT IF EXISTS ex_appointments_master_no_overlap"
    )
    op.drop_index("ix_appointments_master_start", table_name="appointments")
    op.add_column(
        "appointments", sa.Column("staff_id", sa.Integer(), nullable=True)
    )
    op.execute(
        """
        UPDATE appointments AS a
        SET staff_id = s.id
        FROM masters AS m
        JOIN salon_staff AS s
          ON s.user_id = m.user_id AND s.salon_id = m.salon_id
        WHERE a.master_id = m.id
        """
    )
    op.alter_column("appointments", "staff_id", nullable=False)
    op.drop_constraint(
        "appointments_master_id_fkey", "appointments", type_="foreignkey"
    )
    op.drop_column("appointments", "master_id")
    op.create_foreign_key(
        "appointments_staff_id_fkey",
        "appointments",
        "salon_staff",
        ["staff_id"],
        ["id"],
    )
    op.create_index(
        "ix_appointments_staff_start",
        "appointments",
        ["staff_id", "start_time"],
    )
    op.execute(
        """
        ALTER TABLE appointments
        ADD CONSTRAINT ex_appointments_staff_no_overlap
        EXCLUDE USING gist (
            staff_id WITH =,
            tstzrange(start_time, end_time, '[)') WITH &&
        )
        WHERE (status <> 'cancelled'::recordstatus)
        """
    )

    # ─────────── 6. Роль аккаунта: master → staff ───────────
    op.execute(
        "UPDATE users SET role = 'staff' WHERE role::text = 'master'"
    )

    # ─────────── 7. Удаляем таблицу masters и типы ───────────
    op.drop_table("masters")
    op.execute("DROP TYPE IF EXISTS masterposition")
    op.execute("DROP TYPE IF EXISTS staffposition")


def _rename_schedule_table(
    *,
    old: str,
    new: str,
    old_fk: str,
    old_pk: str,
    new_pk: str,
    rename_constraints: list[tuple[str, str]],
    old_index: str,
    new_index: str,
) -> None:
    """Переименовывает таблицу графика и перевешивает FK на salon_staff."""
    op.rename_table(old, new)
    op.drop_constraint(old_fk, new, type_="foreignkey")
    op.alter_column(new, "master_id", new_column_name="staff_id")
    op.execute(
        f"""
        UPDATE {new} AS t
        SET staff_id = s.id
        FROM masters AS m
        JOIN salon_staff AS s
          ON s.user_id = m.user_id AND s.salon_id = m.salon_id
        WHERE t.staff_id = m.id
        """
    )
    op.execute(f"ALTER TABLE {new} RENAME CONSTRAINT {old_pk} TO {new_pk}")
    for old_name, new_name in rename_constraints:
        op.execute(
            f"ALTER TABLE {new} RENAME CONSTRAINT {old_name} TO {new_name}"
        )
    op.execute(f"ALTER INDEX {old_index} RENAME TO {new_index}")
    op.create_foreign_key(
        f"{new}_staff_id_fkey",
        new,
        "salon_staff",
        ["staff_id"],
        ["id"],
        ondelete="CASCADE",
    )


def downgrade() -> None:
    # ─────────── 1. Типы enum ───────────
    # upgrade их удалил. Alembic не создаёт тип автоматически для
    # add_column, поэтому создаём явно и передаём create_type=False.
    op.execute("DROP TYPE IF EXISTS staffposition")
    op.execute("DROP TYPE IF EXISTS masterposition")
    op.execute(
        "CREATE TYPE staffposition AS ENUM ('owner', 'admin', 'master')"
    )
    op.execute(
        "CREATE TYPE masterposition AS ENUM ('master', 'top_master')"
    )

    # ─────────── 2. Восстанавливаем masters ───────────
    op.create_table(
        "masters",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("salon_id", sa.Integer(), nullable=False),
        sa.Column(
            "position",
            postgresql.ENUM(
                "master", "top_master",
                name="masterposition",
                create_type=False,
            ),
            nullable=False,
        ),
        sa.Column("description", sa.String(length=500), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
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
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["salon_id"], ["salons.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id"),
    )
    op.create_index("ix_masters_id", "masters", ["id"])
    op.create_index("ix_masters_salon_id", "masters", ["salon_id"])

    # Один мастер на пользователя (в старой схеме был unique(user_id)):
    # берём первое членство.
    op.execute(
        """
        INSERT INTO masters
            (user_id, salon_id, position, description, is_active,
             created_at, updated_at)
        SELECT DISTINCT ON (s.user_id)
            s.user_id, s.salon_id, 'master', s.description, s.is_active,
            s.created_at, s.updated_at
        FROM salon_staff AS s
        WHERE s.is_active = true
        ORDER BY s.user_id, s.id
        """
    )

    # ─────────── 3. staff_services → master_services ───────────
    op.drop_constraint(
        "staff_services_staff_id_fkey", "staff_services", type_="foreignkey"
    )
    op.drop_constraint(
        "staff_services_service_id_fkey", "staff_services", type_="foreignkey"
    )
    op.alter_column(
        "staff_services", "staff_id", new_column_name="master_id"
    )
    op.execute(
        """
        UPDATE staff_services AS ss
        SET master_id = m.id
        FROM salon_staff AS s
        JOIN masters AS m ON m.user_id = s.user_id
        WHERE ss.master_id = s.id
        """
    )
    # Строки, которые не удалось сопоставить, в старой схеме невалидны.
    op.execute(
        "DELETE FROM staff_services "
        "WHERE master_id NOT IN (SELECT id FROM masters)"
    )
    op.execute(
        "ALTER TABLE staff_services "
        "RENAME CONSTRAINT staff_services_pkey TO master_services_pkey"
    )
    op.create_foreign_key(
        "master_services_master_id_fkey",
        "staff_services",
        "masters",
        ["master_id"],
        ["id"],
    )
    op.create_foreign_key(
        "master_services_service_id_fkey",
        "staff_services",
        "services",
        ["service_id"],
        ["id"],
    )
    op.rename_table("staff_services", "master_services")

    # ─────────── 4. График: staff_* → master_* ───────────
    _restore_schedule_table(
        old="staff_working_hours",
        new="master_working_hours",
        new_fk="master_working_hours_master_id_fkey",
        old_pk="staff_working_hours_pkey",
        new_pk="master_working_hours_pkey",
        rename_constraints=[
            (
                "uq_staff_working_hours_staff_weekday",
                "uq_master_working_hours_master_weekday",
            ),
            ("ck_staff_working_hours_weekday", "ck_master_working_hours_weekday"),
            ("ck_staff_working_hours_order", "ck_master_working_hours_order"),
        ],
        old_index="ix_staff_working_hours_staff_id",
        new_index="ix_master_working_hours_master_id",
    )
    _restore_schedule_table(
        old="staff_breaks",
        new="master_breaks",
        new_fk="master_breaks_master_id_fkey",
        old_pk="staff_breaks_pkey",
        new_pk="master_breaks_pkey",
        rename_constraints=[
            ("ck_staff_breaks_weekday", "ck_master_breaks_weekday"),
            ("ck_staff_breaks_order", "ck_master_breaks_order"),
        ],
        old_index="ix_staff_breaks_staff_weekday",
        new_index="ix_master_breaks_master_weekday",
    )
    _restore_schedule_table(
        old="staff_time_off",
        new="master_time_off",
        new_fk="master_time_off_master_id_fkey",
        old_pk="staff_time_off_pkey",
        new_pk="master_time_off_pkey",
        rename_constraints=[
            ("ck_staff_time_off_order", "ck_master_time_off_order"),
        ],
        old_index="ix_staff_time_off_staff_from",
        new_index="ix_master_time_off_master_from",
    )

    # ─────────── 5. Записи: staff_id → master_id ───────────
    op.execute(
        "ALTER TABLE appointments "
        "DROP CONSTRAINT IF EXISTS ex_appointments_staff_no_overlap"
    )
    op.drop_index("ix_appointments_staff_start", table_name="appointments")
    op.add_column(
        "appointments", sa.Column("master_id", sa.Integer(), nullable=True)
    )
    op.execute(
        """
        UPDATE appointments AS a
        SET master_id = m.id
        FROM salon_staff AS s
        JOIN masters AS m ON m.user_id = s.user_id
        WHERE a.staff_id = s.id
        """
    )
    # Записи сотрудников без профиля мастера в старой схеме невозможны.
    op.execute("DELETE FROM appointments WHERE master_id IS NULL")
    op.alter_column("appointments", "master_id", nullable=False)
    op.drop_constraint(
        "appointments_staff_id_fkey", "appointments", type_="foreignkey"
    )
    op.drop_column("appointments", "staff_id")
    op.create_foreign_key(
        "appointments_master_id_fkey",
        "appointments",
        "masters",
        ["master_id"],
        ["id"],
    )
    op.create_index(
        "ix_appointments_master_start",
        "appointments",
        ["master_id", "start_time"],
    )
    op.execute(
        """
        ALTER TABLE appointments
        ADD CONSTRAINT ex_appointments_master_no_overlap
        EXCLUDE USING gist (
            master_id WITH =,
            tstzrange(start_time, end_time, '[)') WITH &&
        )
        WHERE (status <> 'cancelled'::recordstatus)
        """
    )

    # ─────────── 6. salon_staff: position вместо permissions ───────────
    op.add_column(
        "salon_staff",
        sa.Column(
            "position",
            postgresql.ENUM(
                "owner", "admin", "master",
                name="staffposition",
                create_type=False,
            ),
            nullable=True,
        ),
    )
    op.execute(
        """
        UPDATE salon_staff AS s
        SET position = CASE
            WHEN s.salon_id IN (
                SELECT id FROM salons WHERE owner_id = s.user_id
            ) THEN 'owner'::staffposition
            WHEN s.permissions::text LIKE '%schedule.all%'
                THEN 'admin'::staffposition
            ELSE 'master'::staffposition
        END
        """
    )
    op.alter_column(
        "salon_staff",
        "position",
        nullable=False,
        server_default="master",
    )
    op.drop_column("salon_staff", "permissions")
    op.drop_column("salon_staff", "description")

    # ─────────── 7. Роль аккаунта: staff → master ───────────
    op.execute(
        "UPDATE users SET role = 'master' "
        "WHERE role::text = 'staff' "
        "AND id IN (SELECT user_id FROM masters)"
    )


def _restore_schedule_table(
    *,
    old: str,
    new: str,
    new_fk: str,
    old_pk: str,
    new_pk: str,
    rename_constraints: list[tuple[str, str]],
    old_index: str,
    new_index: str,
) -> None:
    """Обратное переименование таблицы графика (staff_* → master_*)."""
    op.rename_table(old, new)
    op.drop_constraint(f"{old}_staff_id_fkey", new, type_="foreignkey")
    op.alter_column(new, "staff_id", new_column_name="master_id")
    op.execute(
        f"""
        UPDATE {new} AS t
        SET master_id = m.id
        FROM salon_staff AS s
        JOIN masters AS m ON m.user_id = s.user_id
        WHERE t.master_id = s.id
        """
    )
    op.execute(
        f"DELETE FROM {new} "
        f"WHERE master_id NOT IN (SELECT id FROM masters)"
    )
    op.execute(f"ALTER TABLE {new} RENAME CONSTRAINT {old_pk} TO {new_pk}")
    for old_name, new_name_ in rename_constraints:
        op.execute(
            f"ALTER TABLE {new} RENAME CONSTRAINT {old_name} TO {new_name_}"
        )
    op.execute(f"ALTER INDEX {old_index} RENAME TO {new_index}")
    op.create_foreign_key(
        new_fk,
        new,
        "masters",
        ["master_id"],
        ["id"],
        ondelete="CASCADE",
    )
