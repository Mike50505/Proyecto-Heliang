from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from operations.models import Client, Machine, Part, ProductionOrder, WorkInProcess
from operations.order_catalog import snapshot_for_order


class HeliangDiameterFilterTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser('diameter-filter-review', password=None)
        self.client.force_login(self.user)
        self.first_client = Client.objects.create(code='DIAM-FIRST', name='First historical client')
        self.second_client = Client.objects.create(code='DIAM-SECOND', name='Second client')
        self.orders = []
        for index, (customer, diameter) in enumerate(((self.first_client, '0.5'), (self.first_client, '3/8'), (self.second_client, 'C - 1/2')), 1):
            part = Part.objects.create(number=f'DIAM-FILTER-{index}', client=customer, diameter=diameter)
            self.orders.append(ProductionOrder.objects.create(folio=f'DIAM-ORDER-{index}', program='DIAMETERS', part=part, quantity=20, remaining_quantity=10))
        self.work = WorkInProcess.objects.create(folio='DIAM-WORK', order=self.orders[2], machine=Machine.objects.create(code='DIAM-MACHINE'), initial_quantity=10, remaining_quantity=10, started_at=timezone.now())

    def test_normalized_diameters_filter_orders_before_display_limit(self):
        part = Part.objects.create(number='DIAM-LATE-PART', client=self.first_client, diameter='7/8')
        ProductionOrder.objects.bulk_create([ProductionOrder(folio=f'DIAM-BULK-{i}', program='BULK', part=self.orders[0].part, quantity=20, remaining_quantity=20) for i in range(101)])
        last = ProductionOrder.objects.create(folio='DIAM-LATE', program='LATE', part=part, quantity=20, remaining_quantity=20)
        response = self.client.get(reverse('heliang'), {'order_diameter': '7/8'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual([order.pk for order in response.context['open_orders']], [last.pk])
        self.assertEqual(response.context['order_diameter_filter'], '7/8')

    def test_client_and_diameter_filters_keep_active_work_independent(self):
        response = self.client.get(reverse('heliang'), {'order_client': self.first_client.pk, 'order_diameter': '1/2', 'work_client': self.second_client.pk})
        self.assertEqual([order.pk for order in response.context['open_orders']], [self.orders[0].pk])
        self.assertEqual([work.pk for work in response.context['active_items']], [self.work.pk])
        self.assertContains(response, 'name="order_diameter" value="1/2"')
        self.assertEqual({item['value'] for item in response.context['available_order_diameters']}, {'1/2', '3/8'})

    def test_catalog_changes_preserve_historical_diameter_filter_and_values(self):
        order = self.orders[0]
        order.catalog_snapshot = snapshot_for_order(order.part)
        original = order.catalog_snapshot.copy()
        order.save(update_fields=['catalog_snapshot'])
        Part.objects.filter(pk=order.part_id).update(diameter='0.875')
        response = self.client.get(reverse('heliang'), {'order_client': self.first_client.pk, 'order_diameter': '1/2'})
        self.assertEqual([item.pk for item in response.context['open_orders']], [order.pk])
        self.assertEqual(response.context['open_orders'][0].catalog_part.diameter, '1/2')
        order.refresh_from_db()
        self.assertEqual(order.catalog_snapshot, original)
        self.assertEqual(order.quantity, 20)
        self.assertEqual(order.remaining_quantity, 10)
        self.assertEqual(Part.objects.get(pk=order.part_id).diameter, '0.875')

    def test_category_counts_and_invalid_selection(self):
        response = self.client.get(reverse('heliang'), {'order_diameter': '1/2'})
        self.assertEqual({order.pk for order in response.context['open_orders']}, {self.orders[0].pk, self.orders[2].pk})
        self.assertIn({'value': '1/2', 'label': '1/2 · 2 órdenes'}, response.context['available_order_diameters'])
        invalid = self.client.get(reverse('heliang'), {'order_diameter': 'unknown'})
        self.assertEqual(invalid.context['order_diameter_filter'], '')
        self.assertEqual(len(invalid.context['open_orders']), 3)
