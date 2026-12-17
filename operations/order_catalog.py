"""Catalog metadata belongs to an order's creation context, not today's sync."""
from decimal import Decimal
from types import SimpleNamespace

from django.conf import settings
from django.utils import timezone


def central_weight_in_kg(payload):
    raw = payload.get('weight')
    if raw is None:
        return None
    # New Universo Ramos records declare their own units. An empty unit is
    # intentionally unknown; the environment setting is only for older APIs
    # that omitted this property altogether.
    unit = payload.get('weight_unit') if 'weight_unit' in payload else settings.UR_WEIGHT_UNIT
    if unit not in ('kg', 'g'):
        return None
    value = Decimal(str(raw))
    if unit == 'g':
        return (value / Decimal('1000')).quantize(Decimal('0.000001'))
    return value


def snapshot_for_order(part, *, is_sample=False, preserve_display=False):
    client = part.client
    number = part.number
    display = number
    if is_sample and not preserve_display and '(MUESTRAS)' not in number.upper():
        display += ' (MUESTRAS)'
    snapshot = {
        'number': number, 'display_number': display, 'diameter': part.diameter,
        'unit_weight_kg': str(part.unit_weight_kg) if part.unit_weight_kg is not None else None,
        'client': ({'id': client.pk, 'name': client.name, 'code': client.code,
                    'external_id': client.external_id} if client is not None else None),
        'central_id': str(part.central_id) if getattr(part, 'central_id', None) else None,
        'captured_at': timezone.now().isoformat(),
    }
    if snapshot['central_id'] and not preserve_display:
        central_weight = central_weight_in_kg(part.central_payload)
        snapshot.update(catalog_policy='central_only',
                        unit_weight_kg=str(central_weight) if central_weight is not None else None,
                        central_weight_raw=part.central_payload.get('weight'),
                        central_weight_unit=(part.central_payload.get('weight_unit')
                            if 'weight_unit' in part.central_payload else settings.UR_WEIGHT_UNIT or None))
    return snapshot


def part_from_snapshot(data):
    from .models import Client
    client = Client(**data['client']) if data.get('client') else None
    weight = data.get('unit_weight_kg')
    return SimpleNamespace(number=data['number'], diameter=data.get('diameter', ''),
                           client=client, client_id=client.pk if client else None,
                           unit_weight_kg=Decimal(weight) if weight is not None else None)
