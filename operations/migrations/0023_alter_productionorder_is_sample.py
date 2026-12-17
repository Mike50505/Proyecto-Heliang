from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('operations', '0022_recover_audited_samples'),
    ]

    operations = [
        migrations.AlterField(
            model_name='productionorder',
            name='is_sample',
            field=models.BooleanField(
                default=False,
                help_text='Clasifica la orden como muestra sin cambiar su cantidad.',
                verbose_name='Muestra',
            ),
        ),
    ]
