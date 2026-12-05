from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("persistence", "0005_automation_control")]
    operations = [
        migrations.AddField("handoffincident", "autonomy_level",
                            models.CharField(blank=True, max_length=2, null=True)),
        migrations.AddField("handoffincident", "autonomy_version", models.PositiveIntegerField(default=0)),
        migrations.CreateModel(
            name="GuardedAction",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("effect_key", models.CharField(max_length=64, unique=True)),
                ("action", models.CharField(max_length=64)),
                ("target", models.CharField(max_length=300)),
                ("arguments", models.JSONField(default=dict)),
                ("status", models.CharField(max_length=16)),
                ("requested_by", models.CharField(max_length=200)),
                ("requested_role", models.CharField(max_length=16)),
                ("requested_at", models.DateTimeField()),
                ("acknowledged", models.JSONField(default=list)),
                ("approved_by", models.CharField(blank=True, max_length=200)),
                ("approved_role", models.CharField(blank=True, max_length=16)),
                ("details", models.JSONField(default=dict)),
                ("incident", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE,
                                               related_name="guarded_actions", to="persistence.handoffincident")),
            ],
        ),
        migrations.CreateModel(
            name="SimulatedRoute",
            fields=[
                ("target", models.CharField(max_length=300, primary_key=True, serialize=False)),
                ("state", models.JSONField(default=dict)),
                ("applied", models.JSONField(default=dict)),
            ],
        ),
    ]
