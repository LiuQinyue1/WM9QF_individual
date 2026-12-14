"""Give existing V2 databases a unique analysis revision without rewriting basket data."""

import uuid

from django.db import migrations, models


def initialise_revision(apps, schema_editor):
    revision = apps.get_model("database", "DatasetRevision")
    revision.objects.using(schema_editor.connection.alias).create(pk=1)


class Migration(migrations.Migration):
    dependencies = [("database", "0002_importoperation")]

    operations = [
        migrations.CreateModel(
            name="DatasetRevision",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("token", models.UUIDField(default=uuid.uuid4, editable=False)),
            ],
            options={
                "db_table": "dataset_revision",
                "constraints": [
                    models.CheckConstraint(condition=models.Q(id=1), name="one_dataset_revision")
                ],
            },
        ),
        migrations.RunPython(initialise_revision, migrations.RunPython.noop),
    ]
