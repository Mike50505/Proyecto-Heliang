import pytest
from django.urls import reverse

from operations.models import Client, ModuleAccess, Part, ProductionOrder
from operations.order_catalog import snapshot_for_order


@pytest.mark.django_db
def test_capacity_preserves_order_catalog_after_part_changes(client, django_user_model):
    user = django_user_model.objects.create_user("historical-planner")
    ModuleAccess.objects.update_or_create(user=user, defaults={"line_dashboard": True})
    client.force_login(user)
    original = Client.objects.create(code="HIST", name="Historical client")
    current = Client.objects.create(code="LIVE", name="Current client")
    part = Part.objects.create(number="ORIGINAL", diameter="1/2", client=original)
    ProductionOrder.objects.create(
        folio="CAP-HISTORY", program="Historical batch", part=part,
        quantity=100, remaining_quantity=100,
        catalog_snapshot=snapshot_for_order(part),
    )
    part.number = "CHANGED"
    part.diameter = "3/4"
    part.client = current
    part.save()

    response = client.get(reverse("capacity-dashboard"), {
        "week": "program:Historical batch", "client": original.pk,
    })

    assert response.status_code == 200
    assert response.context["client"] == str(original.pk)
    assert response.context["total"].planned == 100
    assert response.context["available_orders"] == [
        ("CAP-HISTORY", "ORIGINAL", "Historical client", 100),
    ]
    rows = {row["name"]: row for row in response.context["capacities"]}
    assert rows["1/2"]["planned"] == 100
    assert rows["3/4"]["planned"] == 0
