from django.db import migrations


def recover_provenance(apps, schema_editor):
    Part = apps.get_model('operations', 'Part')
    Order = apps.get_model('operations', 'ProductionOrder')
    Audit = apps.get_model('operations', 'AuditEvent')
    alias = schema_editor.connection.alias
    for event in Audit.objects.using(alias).filter(action='NORMALIZE_SAMPLE_PART', entity='Part').iterator():
        data = event.data
        old_number = data.get('before', {}).get('number', '')
        new_number = data.get('after', {}).get('number', '')
        if not data.get('was_sample') or '(MUESTRAS)' not in old_number.upper():
            continue
        part = Part.objects.using(alias).filter(pk=event.entity_id, number=new_number).first()
        if not part:
            continue
        if not part.legacy_number:
            Part.objects.using(alias).filter(pk=part.pk).update(legacy_number=old_number)
        # Only the orders explicitly recorded when these samples were renamed.
        # Later normal orders on the same part must not be reclassified.
        Order.objects.using(alias).filter(part_id=part.pk,
            pk__in=data.get('preserved_order_ids', [])).update(is_sample=True)


class Migration(migrations.Migration):
    dependencies = [('operations', '0021_universe_ramos_connection')]
    operations = [migrations.RunPython(recover_provenance, migrations.RunPython.noop)]
