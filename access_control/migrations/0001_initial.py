"""
Register the permission-carrier model for abilities with no model of their own.

`AccessControl` is unmanaged, so this creates no table - it only puts the
model in the migration state, which is what gets its content type and
permissions created on migrate.
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = []

    operations = [
        migrations.CreateModel(
            name="AccessControl",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
            ],
            options={
                "verbose_name": "access control",
                "verbose_name_plural": "access control",
                "permissions": [("arrange_homepage", "Can arrange the homepage")],
                "managed": False,
                "default_permissions": (),
            },
        ),
    ]
