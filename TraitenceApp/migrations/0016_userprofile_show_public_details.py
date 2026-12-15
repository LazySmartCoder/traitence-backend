from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('TraitenceApp', '0015_chatsession_module_code'),
    ]

    operations = [
        migrations.AddField(
            model_name='userprofile',
            name='show_public_details',
            field=models.BooleanField(default=False),
        ),
    ]
