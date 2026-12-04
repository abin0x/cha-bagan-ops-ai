from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("persistence", "0004_controlled_recovery")]
    operations = [
        migrations.CreateModel(
            name="AutomationControl",
            fields=[
                ("name", models.CharField(max_length=24, primary_key=True, serialize=False)),
                ("active", models.BooleanField(default=False)),
                ("version", models.PositiveIntegerField(default=0)),
            ],
        ),
        migrations.AddField("handoffincident", "automation_paused", models.BooleanField(default=False)),
        migrations.AddField("handoffincident", "control_version", models.PositiveIntegerField(default=0)),
    ]
