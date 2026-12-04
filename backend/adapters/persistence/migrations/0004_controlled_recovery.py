import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("persistence", "0003_worker_provider_configuration")]

    operations = [
        migrations.CreateModel(
            name="ControlledRecovery",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("effect_id", models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                ("plan_revision", models.PositiveIntegerField()),
                ("plan_digest", models.CharField(max_length=64)),
                ("details", models.JSONField(default=dict)),
                ("next_poll_at", models.DateTimeField(db_index=True, null=True)),
                ("lease_token", models.UUIDField(null=True)),
                ("lease_until", models.DateTimeField(null=True)),
                ("incident", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE,
                                                   related_name="controlled_recovery", to="persistence.handoffincident")),
            ],
        ),
    ]
