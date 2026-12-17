"""Reversible exclusions backed by local counterparts and reviewed duplicates.

This module only filters catalog listings. It must never change the default
Part manager: production history continues to resolve every original Part ID.
"""
import json
from pathlib import Path
import re
import unicodedata

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

from django.db.models import Q
from .models import Part, UniverseSyncState


def normalized_number(value):
    return unicodedata.normalize('NFKC', value).strip().upper()


def _checked_base_number(item):
    match = re.fullmatch(r'(.+?)\s*\(MUESTRAS\)(?:\s+(?:\d+\s+)?\d+/\d+|\s+\d+(?:\.\d+)?)?', normalized_number(item['number']))
    if not match or match.group(1).strip() == 'TOTALES' or match.group(1).strip() != normalized_number(item['base_number']):
        raise ImproperlyConfigured('La lista de visibilidad solo admite muestras con un código base comprobado.')
    return match.group(1).strip()


def hidden_sample_numbers(path=None):
    path = Path(path) if path is not None else settings.BASE_DIR / 'config' / 'sample_catalog_visibility.json'
    if not path.exists():
        return ()
    data = json.loads(path.read_text(encoding='utf-8'))
    local_numbers = {
        normalized_number(number)
        for number in Part.objects.filter(in_universe_ramos=True)
        .exclude(number__icontains='(MUESTRAS)').values_list('number', flat=True)
    }
    numbers = []
    for item in data['parts']:
        if _checked_base_number(item) in local_numbers:
            numbers.append(item['number'])

    # Explicit user approvals do not expand the local-Universe rule. Both
    # records must still exist and belong to the reviewed, identical client.
    approved = data.get('approved_same_client_duplicates', [])
    reviewed_numbers = {item[key] for item in approved for key in ('number', 'base_number')}
    reviewed_parts = {
        row['number']: row
        for row in Part.objects.filter(number__in=reviewed_numbers)
        .values('number', 'client_id', 'client__code')
    }
    for item in approved:
        _checked_base_number(item)
        if not item.get('client_code'):
            raise ImproperlyConfigured('Los duplicados aprobados requieren un cliente explícito.')
        sample = reviewed_parts.get(item['number'])
        normal = reviewed_parts.get(item['base_number'])
        if (sample and normal and sample['client_id'] is not None
                and sample['client_id'] == normal['client_id']
                and sample['client__code'] == item['client_code']):
            numbers.append(item['number'])
    return tuple(numbers)


def visible_catalog_parts():
    if UniverseSyncState.objects.filter(pk=1, enabled=True).exists():
        return Part.objects.filter(Q(sample_base__isnull=True, central_id__isnull=False,
                                     catalog_available=True) | Q(number='TOTALES'))
    return Part.objects.exclude(number__in=hidden_sample_numbers()).filter(sample_base__isnull=True)
