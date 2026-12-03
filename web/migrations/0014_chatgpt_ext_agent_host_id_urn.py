from django.db import migrations, models

import web.models


def add_host_id_urn_prefix(apps, schema_editor):
    SiteSettings = apps.get_model("web", "SiteSettings")
    alias = schema_editor.connection.alias
    rows = SiteSettings.objects.using(alias).exclude(chatgpt_ext_agent_host_id__startswith="urn:uuid:")
    for row in rows.iterator():
        value = row.chatgpt_ext_agent_host_id
        row.chatgpt_ext_agent_host_id = f"urn:uuid:{value}"
        row.save(update_fields=["chatgpt_ext_agent_host_id"], using=alias)


def remove_host_id_urn_prefix(apps, schema_editor):
    SiteSettings = apps.get_model("web", "SiteSettings")
    alias = schema_editor.connection.alias
    rows = SiteSettings.objects.using(alias).filter(chatgpt_ext_agent_host_id__startswith="urn:uuid:")
    for row in rows.iterator():
        row.chatgpt_ext_agent_host_id = row.chatgpt_ext_agent_host_id.removeprefix("urn:uuid:")
        row.save(update_fields=["chatgpt_ext_agent_host_id"], using=alias)


class Migration(migrations.Migration):

    dependencies = [
        ("web", "0013_ai_profiles_chatgpt"),
    ]

    operations = [
        migrations.AlterField(
            model_name="sitesettings",
            name="chatgpt_ext_agent_host_id",
            field=models.CharField(default=web.models.new_chatgpt_ext_agent_host_id, editable=False, max_length=45),
        ),
        migrations.RunPython(add_host_id_urn_prefix, remove_host_id_urn_prefix),
    ]
