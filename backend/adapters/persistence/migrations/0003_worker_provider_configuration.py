from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("persistence", "0002_incident_handoff")]
    operations = [
        migrations.AddField(
            model_name="workerheartbeat",
            name="openai_configured",
            field=models.BooleanField(null=True),
        ),
    ]
