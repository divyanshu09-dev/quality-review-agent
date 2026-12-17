from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("QualityReviewAgent", "0001_initial")]

    operations = [
        migrations.AlterField(
            model_name="reviewjob",
            name="prompt_version",
            field=models.CharField(default="ai-primary-v2", max_length=50),
        ),
    ]