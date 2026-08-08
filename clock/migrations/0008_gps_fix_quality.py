import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("clock", "0007_backfill_punch_worker_snapshot")]
    operations = [
        migrations.AddField(
            model_name="sitesettings", name="gps_max_accuracy_m",
            field=models.PositiveIntegerField(
                default=150,
                validators=[django.core.validators.MaxValueValidator(2000)],
                help_text="Refuse a punch when the phone says its own reading could be out by "
                          "more than this many metres. Normal indoor drift is 20-70 m, so 150 "
                          "only stops readings too vague to place anyone. 0 = accept any."),
        ),
        migrations.AddField(
            model_name="punch", name="accuracy_m",
            field=models.FloatField(
                null=True, blank=True, verbose_name="GPS accuracy (m)",
                help_text="What the phone said its margin of error was for this fix, in metres. "
                          "Blank on punches head office entered by hand."),
        ),
    ]
