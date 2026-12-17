from decimal import Decimal
from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower, Cast
from django.db.models.fields.json import KeyTextTransform
from django.utils.functional import cached_property


class TimeStamped(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    class Meta:
        abstract = True


class Client(TimeStamped):
    code = models.CharField(max_length=30, unique=True)
    name = models.CharField(max_length=150)
    external_id = models.CharField("ID cliente", max_length=30, blank=True, db_index=True)
    def __str__(self): return self.name


class Part(TimeStamped):
    number = models.CharField("número de parte", max_length=120, unique=True)
    legacy_number = models.CharField(max_length=80, blank=True, default='', editable=False, db_index=True)
    # Historical aliases (including corrected numbers) retain their production FKs.
    # An alias alone does not classify an order as a sample.
    sample_base = models.ForeignKey('self', null=True, blank=True, on_delete=models.PROTECT,
                                    related_name='legacy_sample_parts', editable=False)
    central_id = models.UUIDField(null=True, blank=True, unique=True, editable=False)
    central_payload = models.JSONField(default=dict, blank=True, editable=False)
    local_catalog_snapshot = models.JSONField(default=dict, blank=True, editable=False)
    catalog_available = models.BooleanField(default=True, db_index=True, editable=False)
    in_universe_ramos = models.BooleanField(default=False, db_index=True)
    universe_added_at = models.DateTimeField(null=True, blank=True, db_index=True)
    client = models.ForeignKey(Client, null=True, blank=True, on_delete=models.SET_NULL)
    diameter = models.CharField(max_length=120, blank=True)
    unit_weight_kg = models.DecimalField(max_digits=14, decimal_places=6, null=True, blank=True,
        validators=[MinValueValidator(Decimal("0"))])
    class Meta:
        constraints = [
            models.UniqueConstraint(
                Lower("number"), condition=Q(in_universe_ramos=True),
                name="uq_universe_part_number_ci",
            ),
        ]

    def __str__(self): return self.number


class UniverseSyncState(models.Model):
    """Singleton: enabled only after the first complete, atomic API import."""
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    enabled = models.BooleanField(default=False)
    source_url = models.URLField(blank=True)
    credential_fingerprint = models.CharField(max_length=64, blank=True)
    cursor = models.TextField(blank=True)
    policy_version = models.PositiveIntegerField(default=1)
    include_samples = models.BooleanField(default=True)
    last_success_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=240, blank=True)
    part_count = models.PositiveIntegerField(default=0)


class Process(models.Model):
    code = models.SlugField(max_length=50, unique=True)
    name = models.CharField(max_length=100, unique=True)
    position = models.PositiveSmallIntegerField(default=0)
    active = models.BooleanField(default=True)
    class Meta: ordering = ["position", "name"]
    def __str__(self): return self.name


class Machine(models.Model):
    code = models.CharField(max_length=80, unique=True)
    process = models.ForeignKey(Process, null=True, blank=True, on_delete=models.SET_NULL)
    active = models.BooleanField(default=True)
    def __str__(self): return self.code


class Inventory(TimeStamped):
    part = models.OneToOneField(Part, on_delete=models.CASCADE, related_name="inventory")
    surplus = models.DecimalField(max_digits=14, decimal_places=3, default=0)
    real = models.DecimalField(max_digits=14, decimal_places=3, default=0)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(surplus__gte=0), name="inventory_surplus_nonnegative"),
            models.CheckConstraint(condition=Q(real__gte=0), name="inventory_real_nonnegative"),
        ]


class InventoryBucket(TimeStamped):
    inventory = models.ForeignKey(Inventory, on_delete=models.CASCADE, related_name="buckets")
    kind = models.CharField(max_length=10, choices=[("PROGRAM", "Programa"), ("PROCESS", "Proceso")])
    name = models.CharField(max_length=100)
    quantity = models.DecimalField(max_digits=14, decimal_places=3, default=0)
    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["inventory", "kind", "name"], name="uq_inventory_bucket"),
            models.CheckConstraint(condition=Q(quantity__gte=0), name="bucket_quantity_nonnegative"),
        ]


class ProductionOrderQuerySet(models.QuerySet):
    @staticmethod
    def catalog_metadata_expressions(prefix=""):
        def historical(key, fallback, output):
            value = models.F(prefix + 'catalog_snapshot')
            for segment in key.split('__'):
                value = KeyTextTransform(segment, value)
            if isinstance(output, models.IntegerField):
                value = Cast(value, output)
            return models.Case(models.When(**{prefix + "catalog_snapshot": {}}, then=models.F(prefix + fallback)),
                               default=value, output_field=output)
        return dict(
            catalog_number=historical('number', 'part__number', models.CharField()),
            catalog_client_id=historical('client__id', 'part__client_id', models.IntegerField()),
            catalog_client_name=historical('client__name', 'part__client__name', models.CharField()),
            catalog_diameter=historical('diameter', 'part__diameter', models.CharField()),
        )

    def with_catalog_metadata(self):
        return self.annotate(**self.catalog_metadata_expressions())


class ProductionOrder(TimeStamped):
    objects = ProductionOrderQuerySet.as_manager()
    class Status(models.TextChoices):
        OPEN = "OPEN", "Abierta"
        ALLOCATED = "ALLOCATED", "Asignada"
        COMPLETE = "COMPLETE", "Completada"
        CANCELLED = "CANCELLED", "Cancelada"
    folio = models.CharField(max_length=40, unique=True)
    program = models.CharField(max_length=80, db_index=True)
    part = models.ForeignKey(Part, on_delete=models.PROTECT)
    quantity = models.DecimalField(max_digits=14, decimal_places=3, validators=[MinValueValidator(Decimal("0.001"))])
    remaining_quantity = models.DecimalField(max_digits=14, decimal_places=3, validators=[MinValueValidator(Decimal("0"))])
    required_date = models.DateField(null=True, blank=True)
    line = models.CharField(max_length=80, blank=True)
    priority = models.PositiveIntegerField(null=True, blank=True, db_index=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.OPEN)
    loaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    legacy_id = models.CharField(max_length=80, blank=True, db_index=True)
    is_sample = models.BooleanField("Muestra", default=False,
        help_text="Clasifica la orden como muestra sin cambiar su cantidad.")
    catalog_snapshot = models.JSONField(default=dict, blank=True, editable=False)

    @cached_property
    def catalog_part(self):
        if self.catalog_snapshot:
            from .order_catalog import part_from_snapshot
            return part_from_snapshot(self.catalog_snapshot)
        return self.part

    def save(self, *args, **kwargs):
        if self._state.adding and not self.catalog_snapshot and UniverseSyncState.objects.filter(pk=1, enabled=True).exists():
            from .order_catalog import snapshot_for_order
            self.catalog_snapshot = snapshot_for_order(self.part, is_sample=self.is_sample)
        super().save(*args, **kwargs)

    @property
    def part_display(self):
        if self.catalog_snapshot:
            return self.catalog_snapshot.get('display_number', self.catalog_snapshot['number'])
        number = self.part.sample_base.number if self.part.sample_base_id else self.part.number
        if self.is_sample and '(MUESTRAS)' not in number.upper():
            return f'{number} (MUESTRAS)'
        return number
    def __str__(self): return self.folio

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(quantity__gt=0), name="order_quantity_positive"),
            models.CheckConstraint(condition=Q(remaining_quantity__gte=0), name="order_remaining_nonnegative"),
            models.CheckConstraint(condition=Q(remaining_quantity__lte=models.F("quantity")), name="order_remaining_lte_quantity"),
        ]


class WorkInProcess(TimeStamped):
    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "Procesando"
        CLOSED = "CLOSED", "Cerrada"
    folio = models.CharField(max_length=40, unique=True)
    order = models.ForeignKey(ProductionOrder, on_delete=models.PROTECT, related_name="work_items")
    machine = models.ForeignKey(Machine, on_delete=models.PROTECT, related_name="work_items")
    initial_quantity = models.DecimalField(max_digits=14, decimal_places=3)
    remaining_quantity = models.DecimalField(max_digits=14, decimal_places=3)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.ACTIVE)
    started_at = models.DateTimeField()
    started_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="started_work")
    legacy_id = models.CharField(max_length=80, blank=True, db_index=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["machine"],
                condition=Q(status="ACTIVE"),
                name="uq_active_work_per_machine",
            ),
            models.CheckConstraint(condition=Q(initial_quantity__gt=0), name="work_initial_positive"),
            models.CheckConstraint(condition=Q(remaining_quantity__gte=0), name="work_remaining_nonnegative"),
            models.CheckConstraint(condition=Q(remaining_quantity__lte=models.F("initial_quantity")), name="work_remaining_lte_initial"),
        ]


class ProductionClose(TimeStamped):
    folio = models.CharField(max_length=40, unique=True)
    work_item = models.ForeignKey(WorkInProcess, on_delete=models.PROTECT, related_name="closes")
    quantity = models.DecimalField(max_digits=14, decimal_places=3)
    weight_kg = models.DecimalField(max_digits=16, decimal_places=4, default=0)
    closed_at = models.DateTimeField()
    shift = models.CharField(max_length=30, blank=True)
    comment = models.TextField(blank=True)
    closed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="production_closes")
    legacy_id = models.CharField(max_length=80, blank=True, db_index=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(quantity__gt=0), name="close_quantity_positive"),
            models.CheckConstraint(condition=Q(weight_kg__gte=0), name="close_weight_nonnegative"),
        ]


class Movement(TimeStamped):
    class Type(models.TextChoices):
        INVENTORY = "INVENTORY", "Inventario"
        PROGRAM = "PROGRAM", "Programa"
        SURPLUS = "SURPLUS", "Sobrante"
        ORDER = "ORDER", "Orden"
    folio = models.CharField(max_length=50, blank=True, db_index=True)
    movement_type = models.CharField(max_length=12, choices=Type.choices)
    part = models.ForeignKey(Part, null=True, blank=True, on_delete=models.PROTECT)
    source = models.CharField(max_length=100, blank=True)
    destination = models.CharField(max_length=100, blank=True)
    program = models.CharField(max_length=100, blank=True)
    quantity = models.DecimalField(max_digits=14, decimal_places=3)
    occurred_at = models.DateTimeField()
    employee = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    comment = models.TextField(blank=True)
    legacy_source = models.CharField(max_length=80, blank=True)


class ProgramImportReceipt(models.Model):
    # Independent of the order so deletion cannot make an imported row new again.
    fingerprint = models.CharField(max_length=64, unique=True)


class FolioCounter(models.Model):
    """Serializes folio allocation independently from business rows."""
    key = models.CharField(max_length=100, unique=True)
    next_value = models.PositiveBigIntegerField(default=1)


class ProgramImportPreview(models.Model):
    token = models.UUIDField(unique=True, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    payload = models.JSONField()
    expires_at = models.DateTimeField(db_index=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)


class LoginThrottle(models.Model):
    key = models.CharField(max_length=64, unique=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    window_started_at = models.DateTimeField()
    blocked_until = models.DateTimeField(null=True, blank=True)


class AuditEvent(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    action = models.CharField(max_length=80)
    entity = models.CharField(max_length=80)
    entity_id = models.CharField(max_length=80, blank=True)
    data = models.JSONField(default=dict, blank=True)
    class Meta: ordering = ["-created_at"]


class ModuleAccess(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                                related_name="module_access", verbose_name="usuario")
    payroll_number = models.CharField("número de nómina", max_length=30, unique=True,
                                      null=True, blank=True)
    program_loading = models.BooleanField("cargar programas", default=False)
    heliang = models.BooleanField("Heliang · máquinas automáticas", default=False)
    inventory = models.BooleanField("consultar inventario", default=False)
    surplus = models.BooleanField("material sobrante", default=False)
    process_material = models.BooleanField("material en proceso", default=False)
    reports = models.BooleanField("reportes", default=False)
    reports_delete_closes = models.BooleanField("eliminar cierres desde reportes", default=False)
    universe = models.BooleanField("consultar Universo Ramos Arizpe", default=False)
    universe_edit = models.BooleanField("editar Universo Ramos Arizpe", default=False)
    universe_import = models.BooleanField("importar Universo Ramos Arizpe", default=False)
    line_dashboard = models.BooleanField("tablero visual de línea", default=False)

    class Meta:
        verbose_name = "acceso a módulos"
        verbose_name_plural = "accesos a módulos"

    def __str__(self):
        return f"Accesos de {self.user.username}"


class CapacitySettings(models.Model):
    """Plant-wide planning assumptions, saved together as one revision."""
    days = models.PositiveSmallIntegerField(default=5)
    shifts = models.PositiveSmallIntegerField(default=2)
    hours = models.PositiveSmallIntegerField(default=8)
    shared_limit = models.PositiveIntegerField(default=25600)
    plant_ceiling = models.PositiveIntegerField(null=True, blank=True)
    diameters = models.JSONField(default=dict)
    machines = models.JSONField(default=dict)
    revision = models.PositiveIntegerField(default=1)

    class Meta:
        verbose_name = "configuración de capacidad"
