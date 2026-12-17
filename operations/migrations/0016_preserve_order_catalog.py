from django.db import migrations, models
from django.utils import timezone


def freeze_existing_orders(apps, schema_editor):
    Order = apps.get_model('operations', 'ProductionOrder')
    alias = schema_editor.connection.alias
    captured_at = timezone.now().isoformat()
    for order in Order.objects.using(alias).select_related('part__client').iterator():
        part = order.part
        client = part.client
        snapshot = {
            'number': part.number, 'display_number': part.number, 'diameter': part.diameter,
            'unit_weight_kg': str(part.unit_weight_kg) if part.unit_weight_kg is not None else None,
            'client': ({'id': client.pk, 'name': client.name, 'code': client.code,
                        'external_id': client.external_id} if client is not None else None),
            'central_id': None, 'captured_at': captured_at,
        }
        Order.objects.using(alias).filter(pk=order.pk).update(catalog_snapshot=snapshot)


class Migration(migrations.Migration):
    dependencies = [('operations', '0016_moduleaccess_reports_delete_closes')]
    operations = [
        migrations.AddField(model_name='productionorder', name='catalog_snapshot',
                            field=models.JSONField(default=dict, blank=True, editable=False)),
        migrations.RunPython(freeze_existing_orders, migrations.RunPython.noop),
    ]
