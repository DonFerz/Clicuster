"""MVP: рабочий график мастера, отзыв токенов и напоминания

Revision ID: b7e4c9a1f2d3
Revises: 9f1c2a7b4d10
Create Date: 2026-11-26 17:00:00

ДОБАВЛЕНО 26.11.2026 (доведение до MVP):
  • salons.timezone — рабочий график задаётся в часовом поясе салона;
  • users.token_version — отзыв JWT при смене пароля/выходе/блокировке;
  • users.telegram_chat_id — напоминания в Telegram;
  • appointments.reminder_sent_at — отметка «напоминание отправлено»;
  • таблицы master_working_hours, master_breaks, master_time_off;
  • стартовый график 10:00–20:00 (пн–вс) для уже существующих мастеров,
    иначе после включения проверки расписания они не смогли бы принимать
    записи ни в какое время.
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b7e4c9a1f2d3"
down_revision: Union[str, Sequence[str], None] = "9f1c2a7b4d10"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ── Часовой пояс салона ──
    op.add_column(
        "salons",
        sa.Column(
            "timezone",
            sa.String(length=64),
            nullable=False,
            server_default="Europe/Moscow",
        ),
    )

    # ── Отзыв токенов и Telegram ──
    op.add_column(
        "users",
        sa.Column(
            "token_version",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )
    op.add_column(
        "users",
        sa.Column("telegram_chat_id", sa.String(length=64), nullable=True),
    )

    # ── Отметка об отправленном напоминании ──
    op.add_column(
        "appointments",
        sa.Column(
            "reminder_sent_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_appointments_reminder_due",
        "appointments",
        ["reminder_sent_at", "start_time"],
    )

    # ── Рабочие часы ──
    op.create_table(
        "master_working_hours",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("master_id", sa.Integer(), nullable=False),
        sa.Column("weekday", sa.SmallInteger(), nullable=False),
        sa.Column("start_time", sa.Time(), nullable=False),
        sa.Column("end_time", sa.Time(), nullable=False),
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
            "weekday >= 0 AND weekday <= 6",
            name="ck_master_working_hours_weekday",
        ),
        sa.CheckConstraint(
            "start_time < end_time",
            name="ck_master_working_hours_order",
        ),
        sa.ForeignKeyConstraint(["master_id"], ["masters.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "master_id",
            "weekday",
            name="uq_master_working_hours_master_weekday",
        ),
    )
    op.create_index(
        "ix_master_working_hours_master_id",
        "master_working_hours",
        ["master_id"],
    )

    # ── Перерывы ──
    op.create_table(
        "master_breaks",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("master_id", sa.Integer(), nullable=False),
        sa.Column("weekday", sa.SmallInteger(), nullable=False),
        sa.Column("start_time", sa.Time(), nullable=False),
        sa.Column("end_time", sa.Time(), nullable=False),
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
            "weekday >= 0 AND weekday <= 6",
            name="ck_master_breaks_weekday",
        ),
        sa.CheckConstraint(
            "start_time < end_time",
            name="ck_master_breaks_order",
        ),
        sa.ForeignKeyConstraint(["master_id"], ["masters.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_master_breaks_master_weekday",
        "master_breaks",
        ["master_id", "weekday"],
    )

    # ── Отпуска / разовые отсутствия ──
    op.create_table(
        "master_time_off",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("master_id", sa.Integer(), nullable=False),
        sa.Column("date_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("date_to", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reason", sa.String(length=255), nullable=True),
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
            "date_from < date_to",
            name="ck_master_time_off_order",
        ),
        sa.ForeignKeyConstraint(["master_id"], ["masters.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_master_time_off_master_from",
        "master_time_off",
        ["master_id", "date_from"],
    )

    # ── Стартовый график для уже существующих мастеров ──
    # 10:00–20:00 все дни недели; владелец поправит под себя через
    # PUT /masters/{id}/schedule.
    op.execute(
        """
        INSERT INTO master_working_hours
            (master_id, weekday, start_time, end_time, created_at, updated_at)
        SELECT m.id, d.weekday, TIME '10:00', TIME '20:00', now(), now()
        FROM masters AS m
        CROSS JOIN generate_series(0, 6) AS d(weekday)
        ON CONFLICT (master_id, weekday) DO NOTHING
        """
    )


def downgrade() -> None:
    op.drop_index("ix_master_time_off_master_from", table_name="master_time_off")
    op.drop_table("master_time_off")
    op.drop_index("ix_master_breaks_master_weekday", table_name="master_breaks")
    op.drop_table("master_breaks")
    op.drop_index(
        "ix_master_working_hours_master_id",
        table_name="master_working_hours",
    )
    op.drop_table("master_working_hours")

    op.drop_index(
        "ix_appointments_reminder_due",
        table_name="appointments",
    )
    op.drop_column("appointments", "reminder_sent_at")
    op.drop_column("users", "telegram_chat_id")
    op.drop_column("users", "token_version")
    op.drop_column("salons", "timezone")
