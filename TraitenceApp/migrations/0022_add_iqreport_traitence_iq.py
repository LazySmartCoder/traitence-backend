from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('TraitenceApp', '0021_add_upvotes_to_reports'),
    ]

    operations = [
        migrations.AddField(
            model_name='iqreport',
            name='traitence_iq',
            field=models.FloatField(blank=True, null=True),
        ),
    ]
