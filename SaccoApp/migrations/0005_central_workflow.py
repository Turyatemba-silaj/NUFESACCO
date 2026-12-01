from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('SaccoApp', '0004_proposal_alignment'),
    ]

    operations = [
        migrations.AddField(
            model_name='approvalrequest',
            name='purpose',
            field=models.TextField(blank=True, default=''),
        ),
    ]
