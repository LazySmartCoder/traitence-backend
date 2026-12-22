from django.db import migrations, models

from TraitenceApp.models import new_report_uid

REPORT_MODELS = (
    "amreport",
    "bareport",
    "careport",
    "cloreport",
    "cqreport",
    "csereport",
    "dmareport",
    "dptreport",
    "dscreport",
    "emreport",
    "eqreport",
    "fareport",
    "iqreport",
    "lpreport",
    "mrreport",
    "pareport",
    "psyreport",
    "rireport",
    "smreport",
    "sqreport",
)


def assign_unique_uids(apps, schema_editor):
    for model_name in REPORT_MODELS:
        model = apps.get_model("TraitenceApp", model_name)
        for record in model.objects.all().iterator():
            record.report_uid = new_report_uid()
            record.save(update_fields=["report_uid"])


class Migration(migrations.Migration):
    dependencies = [
        ("TraitenceApp", "0022_add_iqreport_traitence_iq"),
    ]

    operations = [
        migrations.AddField(
            model_name="amreport",
            name="report_uid",
            field=models.CharField(default=new_report_uid, editable=False, max_length=20),
        ),
        migrations.AddField(
            model_name="bareport",
            name="report_uid",
            field=models.CharField(default=new_report_uid, editable=False, max_length=20),
        ),
        migrations.AddField(
            model_name="careport",
            name="report_uid",
            field=models.CharField(default=new_report_uid, editable=False, max_length=20),
        ),
        migrations.AddField(
            model_name="cloreport",
            name="report_uid",
            field=models.CharField(default=new_report_uid, editable=False, max_length=20),
        ),
        migrations.AddField(
            model_name="cqreport",
            name="report_uid",
            field=models.CharField(default=new_report_uid, editable=False, max_length=20),
        ),
        migrations.AddField(
            model_name="csereport",
            name="report_uid",
            field=models.CharField(default=new_report_uid, editable=False, max_length=20),
        ),
        migrations.AddField(
            model_name="dmareport",
            name="report_uid",
            field=models.CharField(default=new_report_uid, editable=False, max_length=20),
        ),
        migrations.AddField(
            model_name="dptreport",
            name="report_uid",
            field=models.CharField(default=new_report_uid, editable=False, max_length=20),
        ),
        migrations.AddField(
            model_name="dscreport",
            name="report_uid",
            field=models.CharField(default=new_report_uid, editable=False, max_length=20),
        ),
        migrations.AddField(
            model_name="emreport",
            name="report_uid",
            field=models.CharField(default=new_report_uid, editable=False, max_length=20),
        ),
        migrations.AddField(
            model_name="eqreport",
            name="report_uid",
            field=models.CharField(default=new_report_uid, editable=False, max_length=20),
        ),
        migrations.AddField(
            model_name="fareport",
            name="report_uid",
            field=models.CharField(default=new_report_uid, editable=False, max_length=20),
        ),
        migrations.AddField(
            model_name="iqreport",
            name="report_uid",
            field=models.CharField(default=new_report_uid, editable=False, max_length=20),
        ),
        migrations.AddField(
            model_name="lpreport",
            name="report_uid",
            field=models.CharField(default=new_report_uid, editable=False, max_length=20),
        ),
        migrations.AddField(
            model_name="mrreport",
            name="report_uid",
            field=models.CharField(default=new_report_uid, editable=False, max_length=20),
        ),
        migrations.AddField(
            model_name="pareport",
            name="report_uid",
            field=models.CharField(default=new_report_uid, editable=False, max_length=20),
        ),
        migrations.AddField(
            model_name="psyreport",
            name="report_uid",
            field=models.CharField(default=new_report_uid, editable=False, max_length=20),
        ),
        migrations.AddField(
            model_name="rireport",
            name="report_uid",
            field=models.CharField(default=new_report_uid, editable=False, max_length=20),
        ),
        migrations.AddField(
            model_name="smreport",
            name="report_uid",
            field=models.CharField(default=new_report_uid, editable=False, max_length=20),
        ),
        migrations.AddField(
            model_name="sqreport",
            name="report_uid",
            field=models.CharField(default=new_report_uid, editable=False, max_length=20),
        ),
        migrations.RunPython(assign_unique_uids, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="amreport",
            name="report_uid",
            field=models.CharField(default=new_report_uid, editable=False, max_length=20, unique=True),
        ),
        migrations.AlterField(
            model_name="bareport",
            name="report_uid",
            field=models.CharField(default=new_report_uid, editable=False, max_length=20, unique=True),
        ),
        migrations.AlterField(
            model_name="careport",
            name="report_uid",
            field=models.CharField(default=new_report_uid, editable=False, max_length=20, unique=True),
        ),
        migrations.AlterField(
            model_name="cloreport",
            name="report_uid",
            field=models.CharField(default=new_report_uid, editable=False, max_length=20, unique=True),
        ),
        migrations.AlterField(
            model_name="cqreport",
            name="report_uid",
            field=models.CharField(default=new_report_uid, editable=False, max_length=20, unique=True),
        ),
        migrations.AlterField(
            model_name="csereport",
            name="report_uid",
            field=models.CharField(default=new_report_uid, editable=False, max_length=20, unique=True),
        ),
        migrations.AlterField(
            model_name="dmareport",
            name="report_uid",
            field=models.CharField(default=new_report_uid, editable=False, max_length=20, unique=True),
        ),
        migrations.AlterField(
            model_name="dptreport",
            name="report_uid",
            field=models.CharField(default=new_report_uid, editable=False, max_length=20, unique=True),
        ),
        migrations.AlterField(
            model_name="dscreport",
            name="report_uid",
            field=models.CharField(default=new_report_uid, editable=False, max_length=20, unique=True),
        ),
        migrations.AlterField(
            model_name="emreport",
            name="report_uid",
            field=models.CharField(default=new_report_uid, editable=False, max_length=20, unique=True),
        ),
        migrations.AlterField(
            model_name="eqreport",
            name="report_uid",
            field=models.CharField(default=new_report_uid, editable=False, max_length=20, unique=True),
        ),
        migrations.AlterField(
            model_name="fareport",
            name="report_uid",
            field=models.CharField(default=new_report_uid, editable=False, max_length=20, unique=True),
        ),
        migrations.AlterField(
            model_name="iqreport",
            name="report_uid",
            field=models.CharField(default=new_report_uid, editable=False, max_length=20, unique=True),
        ),
        migrations.AlterField(
            model_name="lpreport",
            name="report_uid",
            field=models.CharField(default=new_report_uid, editable=False, max_length=20, unique=True),
        ),
        migrations.AlterField(
            model_name="mrreport",
            name="report_uid",
            field=models.CharField(default=new_report_uid, editable=False, max_length=20, unique=True),
        ),
        migrations.AlterField(
            model_name="pareport",
            name="report_uid",
            field=models.CharField(default=new_report_uid, editable=False, max_length=20, unique=True),
        ),
        migrations.AlterField(
            model_name="psyreport",
            name="report_uid",
            field=models.CharField(default=new_report_uid, editable=False, max_length=20, unique=True),
        ),
        migrations.AlterField(
            model_name="rireport",
            name="report_uid",
            field=models.CharField(default=new_report_uid, editable=False, max_length=20, unique=True),
        ),
        migrations.AlterField(
            model_name="smreport",
            name="report_uid",
            field=models.CharField(default=new_report_uid, editable=False, max_length=20, unique=True),
        ),
        migrations.AlterField(
            model_name="sqreport",
            name="report_uid",
            field=models.CharField(default=new_report_uid, editable=False, max_length=20, unique=True),
        ),
    ]
