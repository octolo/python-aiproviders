from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("django_aiproviders", "0004_conversation_profile_digest_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="handle",
            name="request_fingerprint",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
    ]
