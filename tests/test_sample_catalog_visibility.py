import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from operations.catalog_visibility import hidden_sample_numbers, visible_catalog_parts
from operations.models import (AuditEvent, Client, Inventory, InventoryBucket, Machine,
                               Movement, Part, ProductionClose, ProductionOrder, WorkInProcess)


class SampleCatalogVisibilityTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_superuser('visibility-reviewer', password='test-only-password')
        self.client.force_login(user)
        customer = Client.objects.create(code='VISIBLE', name='Original historical client')
        self.normal = Part.objects.create(number='VISIBLE-001', client=customer, in_universe_ramos=True)
        self.sample = Part.objects.create(number='VISIBLE-001 (MUESTRAS)', client=customer)
        self.unknown = Part.objects.create(number='NO-CENTRAL-MATCH (MUESTRAS)', client=customer)
        self.total = Part.objects.create(number='TOTALES')
        self.inventory = Inventory.objects.create(part=self.sample, real=7, surplus=3)
        InventoryBucket.objects.create(inventory=self.inventory, kind='PROGRAM', name='KEEP', quantity=2)
        self.order = ProductionOrder.objects.create(folio='VIS-ORDER', program='KEEP', part=self.sample,
            quantity=10, remaining_quantity=5)
        machine = Machine.objects.create(code='VIS-MACHINE')
        self.work = WorkInProcess.objects.create(folio='VIS-WORK', order=self.order, machine=machine,
            initial_quantity=5, remaining_quantity=0, status='CLOSED', started_at=timezone.now())
        self.close = ProductionClose.objects.create(folio='VIS-CLOSE', work_item=self.work,
            quantity=5, weight_kg=1, closed_at=timezone.now())
        Movement.objects.create(folio='VIS-MOVE', part=self.sample, movement_type='PROGRAM',
            quantity=10, occurred_at=timezone.now())

    def catalog(self, **params):
        with patch('operations.catalog_visibility.hidden_sample_numbers', return_value=(self.sample.number,)):
            return self.client.get(reverse('universe'), params)

    def test_all_catalog_and_search_exclude_only_reviewed_samples(self):
        response = self.catalog(catalog='all')
        self.assertEqual({p.pk for p in response.context['parts']}, {self.normal.pk,self.unknown.pk,self.total.pk})
        self.assertEqual(response.context['catalog_total'], 3)
        self.assertEqual(response.context['universe_total'], 3)
        self.assertNotContains(response, self.sample.number)
        self.assertContains(response, self.unknown.number)
        self.assertContains(response, 'TOTALES')
        self.assertEqual(len(self.catalog(catalog='all',q=self.sample.number).context['parts']),0)

    def test_ramos_catalog_and_counts_keep_the_normal_part(self):
        response = self.catalog()
        self.assertEqual([p.pk for p in response.context['parts']], [self.normal.pk])
        self.assertEqual(response.context['ramos_total'],1)
        self.assertContains(response,'Ver todos los números (3)')

    def test_hiding_does_not_modify_any_history_or_inventory(self):
        models = (Part,Inventory,InventoryBucket,ProductionOrder,WorkInProcess,ProductionClose,Movement,AuditEvent)
        before = {m:list(m.objects.order_by('pk').values()) for m in models}
        self.assertEqual(self.catalog(catalog='all').status_code,200)
        for model in models:
            self.assertEqual(list(model.objects.order_by('pk').values()),before[model])
        self.assertEqual(ProductionClose.objects.get(pk=self.close.pk).work_item.order.part_id,self.sample.pk)
        self.assertContains(self.client.get(reverse('report')),self.close.folio)
        self.assertContains(self.client.get(reverse('inventory-list')),self.sample.number)

    def test_configuration_accepts_a_stored_diameter_without_renaming(self):
        Part.objects.create(number='82-EXAMPLE', in_universe_ramos=True)
        with TemporaryDirectory() as folder:
            path=Path(folder)/'visibility.json'
            data={'parts':[{'number':'82-EXAMPLE (MUESTRAS) 3/8','base_number':'82-EXAMPLE'}]}
            path.write_text(json.dumps(data),encoding='utf-8')
            self.assertEqual(hidden_sample_numbers(path),('82-EXAMPLE (MUESTRAS) 3/8',))

    def test_sample_without_a_local_universe_counterpart_remains_visible(self):
        with TemporaryDirectory() as folder:
            path=Path(folder)/'visibility.json'
            data={'parts':[{'number':'82-102088-19 (MUESTRAS) 3/8','base_number':'82-102088-19'}]}
            path.write_text(json.dumps(data),encoding='utf-8')
            self.assertEqual(hidden_sample_numbers(path),())
            # A normal record outside Heiliang's Universo is not a counterpart.
            normal=Part.objects.create(number='82-102088-19',in_universe_ramos=False)
            self.assertEqual(hidden_sample_numbers(path),())
            normal.in_universe_ramos=True
            normal.save(update_fields=['in_universe_ramos'])
            self.assertEqual(hidden_sample_numbers(path),('82-102088-19 (MUESTRAS) 3/8',))

    def test_sample_reappears_if_its_local_counterpart_leaves_the_universe(self):
        with TemporaryDirectory() as folder:
            path=Path(folder)/'visibility.json'
            data={'parts':[{'number':self.sample.number,'base_number':self.normal.number}]}
            path.write_text(json.dumps(data),encoding='utf-8')
            self.assertEqual(hidden_sample_numbers(path),(self.sample.number,))
            self.normal.in_universe_ramos=False
            self.normal.save(update_fields=['in_universe_ramos'])
            self.assertEqual(hidden_sample_numbers(path),())

    def test_configuration_cannot_hide_normal_numbers_or_totals(self):
        with TemporaryDirectory() as folder:
            path=Path(folder)/'visibility.json'
            for number,base in [('TOTALES','TOTALES'),('VISIBLE-001','VISIBLE-001'),('TOTALES (MUESTRAS)','TOTALES'),('VISIBLE-001 (MUESTRAS)','OTHER')]:
                path.write_text(json.dumps({'parts':[{'number':number,'base_number':base}]}),encoding='utf-8')
                with self.assertRaises(ImproperlyConfigured):
                    hidden_sample_numbers(path)

    def duplicate_config(self):
        return {'parts': [], 'approved_same_client_duplicates': [{
            'number': self.sample.number, 'base_number': self.normal.number,
            'client_code': self.normal.client.code,
        }]}

    def test_explicit_duplicate_approval_does_not_require_local_universe_membership(self):
        self.normal.in_universe_ramos = False
        self.normal.save(update_fields=['in_universe_ramos'])
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'visibility.json'
            path.write_text(json.dumps(self.duplicate_config()), encoding='utf-8')
            self.assertEqual(hidden_sample_numbers(path), (self.sample.number,))
            other = Part.objects.create(number='UNREVIEWED', client=self.normal.client)
            other_sample = Part.objects.create(number='UNREVIEWED (MUESTRAS)', client=other.client)
            self.assertNotIn(other_sample.number, hidden_sample_numbers(path))

    def test_approved_duplicate_reappears_when_client_no_longer_matches(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'visibility.json'
            path.write_text(json.dumps(self.duplicate_config()), encoding='utf-8')
            other_client = Client.objects.create(code='OTHER', name='Other')
            self.sample.client = other_client
            self.sample.save(update_fields=['client'])
            self.assertEqual(hidden_sample_numbers(path), ())
            self.normal.client = other_client
            self.normal.save(update_fields=['client'])
            self.assertEqual(hidden_sample_numbers(path), ())  # Both changed, but approval did not.

    def test_approved_duplicate_requires_both_real_records(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'visibility.json'
            data = self.duplicate_config()
            data['approved_same_client_duplicates'][0].update(
                number='MISSING (MUESTRAS)', base_number='MISSING')
            path.write_text(json.dumps(data), encoding='utf-8')
            self.assertEqual(hidden_sample_numbers(path), ())
            Part.objects.create(number='MISSING (MUESTRAS)', client=self.normal.client)
            self.assertEqual(hidden_sample_numbers(path), ())

    def test_duplicate_approval_cannot_hide_normal_numbers_or_totals(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'visibility.json'
            for number, base in [('TOTALES', 'TOTALES'), ('TOTALES (MUESTRAS)', 'TOTALES'),
                                 (self.normal.number, self.normal.number), (self.sample.number, 'OTHER')]:
                data = self.duplicate_config()
                data['approved_same_client_duplicates'][0].update(number=number, base_number=base)
                path.write_text(json.dumps(data), encoding='utf-8')
                with self.assertRaises(ImproperlyConfigured):
                    hidden_sample_numbers(path)
            data = self.duplicate_config()
            del data['approved_same_client_duplicates'][0]['client_code']
            path.write_text(json.dumps(data), encoding='utf-8')
            with self.assertRaises(ImproperlyConfigured):
                hidden_sample_numbers(path)

    def test_approved_duplicate_preserves_history_and_visible_normal_counterpart(self):
        self.normal.in_universe_ramos = False
        self.normal.save(update_fields=['in_universe_ramos'])
        models = (Part, Inventory, InventoryBucket, ProductionOrder, WorkInProcess, ProductionClose, Movement, AuditEvent)
        before = {m: list(m.objects.order_by('pk').values()) for m in models}
        with TemporaryDirectory() as folder, override_settings(BASE_DIR=Path(folder)):
            config = Path(folder) / 'config'
            config.mkdir()
            (config / 'sample_catalog_visibility.json').write_text(json.dumps(self.duplicate_config()), encoding='utf-8')
            response = self.client.get(reverse('universe'), {'catalog': 'all'})
            self.assertEqual(response.status_code, 200)
            self.assertNotContains(response, self.sample.number)
            self.assertContains(response, self.normal.number)
            self.assertContains(response, 'TOTALES')
            self.assertNotIn(self.sample.pk, visible_catalog_parts().values_list('pk', flat=True))
            self.assertEqual(self.client.get(reverse('universe'), {'catalog': 'all', 'q': self.sample.number}).context['parts'].count(), 0)
            self.assertContains(self.client.get(reverse('report')), self.close.folio)
            self.assertContains(self.client.get(reverse('inventory-list')), self.sample.number)
        for model in models:
            self.assertEqual(list(model.objects.order_by('pk').values()), before[model])
