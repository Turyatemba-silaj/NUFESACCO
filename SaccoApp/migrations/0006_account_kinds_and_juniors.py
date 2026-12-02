from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('SaccoApp', '0005_central_workflow'),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name='depositproduct',
            name='sacco_depositproduct_check',
        ),
        migrations.AddConstraint(
            model_name='depositproduct',
            constraint=models.CheckConstraint(
                condition=models.Q(kind__in=['savings', 'shares', 'juniors']),
                name='sacco_depositproduct_check',
            ),
        ),
    ]
