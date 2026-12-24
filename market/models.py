# market/models.py
import uuid
from django.db import models
from django.contrib.auth.models import User
from django.utils.translation import gettext_lazy as _
from main.models import MainPlansLayout


class PlanTier(models.Model):
    name = models.CharField(max_length=50, unique=True, verbose_name=_('Tier Name'))  # e.g. Basic, Pro, Enterprise
    slug = models.SlugField(max_length=50, unique=True, verbose_name=_('Slug'))
    description = models.TextField(blank=True, verbose_name=_('Features Description'))

    is_active = models.BooleanField(default=True, verbose_name=_('Is Active'))
    is_popular = models.BooleanField(default=False, verbose_name=_('Is Popular'))
    sort_order = models.PositiveIntegerField(default=0, verbose_name=_('Sort Order'))

    # Base & unit pricing per tier
    base_price = models.DecimalField(max_digits=12, decimal_places=0, default=0, verbose_name=_('Base Price'))
    price_per_gb = models.DecimalField(max_digits=12, decimal_places=0, default=1500, verbose_name=_('Price per GB'))
    price_per_day = models.DecimalField(max_digits=12, decimal_places=0, default=2000, verbose_name=_('Price per Day'))
    price_per_extra_device = models.DecimalField(
        max_digits=12, decimal_places=0, default=30000, verbose_name=_('Price per Extra Device')
    )

    # Unlimited volume settings
    allow_unlimited_volume = models.BooleanField(default=True, verbose_name=_('Allow Unlimited Volume'))
    unlimited_volume_price = models.DecimalField(
        max_digits=12, decimal_places=0, default=350000, verbose_name=_('Unlimited Volume Price')
    )
    unlimited_volume_max_days = models.PositiveIntegerField(
        default=30, verbose_name=_('Max Days for Unlimited Volume')
    )

    # Unlimited duration settings
    allow_unlimited_duration = models.BooleanField(default=True, verbose_name=_('Allow Unlimited Duration'))
    unlimited_duration_price = models.DecimalField(
        max_digits=12, decimal_places=0, default=150000, verbose_name=_('Unlimited Duration Price')
    )

    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_('Created At'))
    updated_at = models.DateTimeField(auto_now=True, verbose_name=_('Updated At'))

    class Meta:
        verbose_name = _('Plan Tier')
        verbose_name_plural = _('Plan Tiers')
        ordering = ['sort_order', 'id']

    def __str__(self):
        status_str = "Active" if self.is_active else "Inactive"
        return f"{self.name} ({status_str})"


class PlanBuilderSettings(models.Model):
    min_volume_gb = models.PositiveIntegerField(default=10, verbose_name=_('Min Volume (GB)'))
    max_volume_gb = models.PositiveIntegerField(default=200, verbose_name=_('Max Volume (GB)'))
    volume_step_gb = models.PositiveIntegerField(default=10, verbose_name=_('Volume Step (GB)'))

    min_duration_days = models.PositiveIntegerField(default=7, verbose_name=_('Min Duration (Days)'))
    max_duration_days = models.PositiveIntegerField(default=120, verbose_name=_('Max Duration (Days)'))

    min_devices = models.PositiveIntegerField(default=1, verbose_name=_('Min Devices'))
    max_devices = models.PositiveIntegerField(default=10, verbose_name=_('Max Devices'))

    updated_at = models.DateTimeField(auto_now=True, verbose_name=_('Updated At'))

    class Meta:
        verbose_name = _('Plan Builder Settings')
        verbose_name_plural = _('Plan Builder Settings')

    def __str__(self):
        return f"Builder Limits ({self.min_volume_gb}-{self.max_volume_gb} GB | {self.min_duration_days}-{self.max_duration_days} Days)"

    @classmethod
    def get_solo(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class MarketerProfile(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='marketer_profile', verbose_name=_('User'))
    code = models.CharField(max_length=50, unique=True, verbose_name=_('Referral / Promo Code'))

    # Seller financial and banking information
    card_number = models.CharField(max_length=16, blank=True, null=True, verbose_name=_('Card Number (16 digits)'))
    shaba_number = models.CharField(max_length=30, blank=True, null=True, verbose_name=_('SHEBA Number'))
    bank_name = models.CharField(max_length=50, blank=True, null=True, verbose_name=_('Bank Name'))

    first_order_commission_rate = models.DecimalField(
        max_digits=5, decimal_places=2, default=30.00, verbose_name=_('First Order Commission Rate (%)')
    )
    renewal_commission_rate = models.DecimalField(
        max_digits=5, decimal_places=2, default=10.00, verbose_name=_('Renewal Commission Rate (%)')
    )
    discount_rate = models.DecimalField(
        max_digits=5, decimal_places=2, default=10.00, verbose_name=_('Customer Discount Rate (%)')
    )

    wallet_balance = models.DecimalField(max_digits=12, decimal_places=0, default=0, verbose_name=_('Wallet Balance'))
    is_active = models.BooleanField(default=True, verbose_name=_('Is Active'))
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_('Created At'))

    class Meta:
        verbose_name = _('Marketer Profile')
        verbose_name_plural = _('Marketer Profiles')

    def __str__(self):
        return f"{self.user.username} ({self.code})"


class Order(models.Model):
    class StatusChoices(models.TextChoices):
        PENDING = 'pending', _('Pending Payment')
        PENDING_APPROVAL = 'pending_approval', _('Pending Admin Approval')
        COMPLETED = 'completed', _('Completed')
        FAILED = 'failed', _('Failed')
        CANCELED = 'canceled', _('Canceled')

    class GatewayChoices(models.TextChoices):
        ZARINPAL = 'zarinpal', _('Zarinpal')
        OXAPAY = 'oxapay', _('Oxapay')
        MARKET = 'market', _('Market')

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='orders', verbose_name=_('User'))

    # Legacy fixed plan (kept nullable for backward compatibility)
    plan = models.ForeignKey(
        MainPlansLayout, on_delete=models.SET_NULL, null=True, blank=True, verbose_name=_('Legacy Plan')
    )

    # Custom Plan Builder fields
    tier = models.ForeignKey(
        PlanTier, on_delete=models.SET_NULL, null=True, blank=True, verbose_name=_('Plan Tier')
    )
    volume_gb = models.PositiveIntegerField(default=0, verbose_name=_('Volume (GB, 0 = Unlimited)'))
    duration_days = models.PositiveIntegerField(default=30, verbose_name=_('Duration (Days, 0 = Unlimited)'))
    max_devices = models.PositiveIntegerField(default=1, verbose_name=_('Max Devices'))
    plan_summary = models.CharField(max_length=255, blank=True, null=True, verbose_name=_('Plan Summary'))

    plan_price = models.DecimalField(max_digits=12, decimal_places=0, verbose_name=_('Plan Price'))
    discount_amount = models.DecimalField(max_digits=12, decimal_places=0, default=0, verbose_name=_('Discount Amount'))
    final_amount = models.DecimalField(max_digits=12, decimal_places=0, verbose_name=_('Final Amount'))

    is_first_order = models.BooleanField(default=False, verbose_name=_('Is First Order'))
    status = models.CharField(
        max_length=20, choices=StatusChoices.choices, default=StatusChoices.PENDING, verbose_name=_('Status')
    )

    authority = models.CharField(max_length=255, blank=True, null=True, verbose_name=_('Authority / Ref'))
    ref_id = models.CharField(max_length=100, blank=True, null=True, verbose_name=_('Reference ID / TXID'))
    gateway_name = models.CharField(
        max_length=50, choices=GatewayChoices.choices, default=GatewayChoices.ZARINPAL, verbose_name=_('Gateway Name')
    )

    # Manual payment fields
    receipt_image = models.ImageField(upload_to='receipts/', blank=True, null=True, verbose_name=_('Receipt Image'))
    admin_note = models.TextField(blank=True, null=True, verbose_name=_('Admin Note'))

    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_('Created At'))
    updated_at = models.DateTimeField(auto_now=True, verbose_name=_('Updated At'))

    class Meta:
        verbose_name = _('Order')
        verbose_name_plural = _('Orders')

    def __str__(self):
        return f"Order {self.id} - {self.user.username} ({self.get_status_display()})"


class Commission(models.Model):
    class CommissionTypes(models.TextChoices):
        FIRST_ORDER = 'first_order', _('First Order')
        RENEWAL = 'renewal', _('Renewal')

    class StatusChoices(models.TextChoices):
        PENDING = 'pending', _('Pending')
        APPROVED = 'approved', _('Approved')
        REJECTED = 'rejected', _('Rejected')

    marketer = models.ForeignKey(
        MarketerProfile, on_delete=models.CASCADE, related_name='commissions', verbose_name=_('Marketer')
    )
    order = models.OneToOneField(Order, on_delete=models.CASCADE, related_name='commission', verbose_name=_('Order'))
    commission_type = models.CharField(
        max_length=20, choices=CommissionTypes.choices, verbose_name=_('Commission Type')
    )

    order_amount = models.DecimalField(max_digits=12, decimal_places=0, verbose_name=_('Order Amount'))
    commission_amount = models.DecimalField(max_digits=12, decimal_places=0, verbose_name=_('Commission Amount'))
    applied_rate = models.DecimalField(max_digits=5, decimal_places=2, verbose_name=_('Applied Rate (%)'))

    status = models.CharField(
        max_length=10, choices=StatusChoices.choices, default=StatusChoices.APPROVED, verbose_name=_('Status')
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_('Created At'))

    class Meta:
        verbose_name = _('Commission')
        verbose_name_plural = _('Commissions')

    def __str__(self):
        return f"{self.marketer.code} - Commission: {self.commission_amount}"


class PayoutRequest(models.Model):
    class StatusChoices(models.TextChoices):
        PENDING = 'pending', _('Pending')
        PAID = 'paid', _('Paid')
        REJECTED = 'rejected', _('Rejected')

    marketer = models.ForeignKey(
        MarketerProfile, on_delete=models.CASCADE, related_name='payouts', verbose_name=_('Marketer')
    )
    amount = models.DecimalField(max_digits=12, decimal_places=0, verbose_name=_('Amount'))
    shaba_number = models.CharField(max_length=30, verbose_name=_('SHEBA Number'))
    status = models.CharField(
        max_length=10, choices=StatusChoices.choices, default=StatusChoices.PENDING, verbose_name=_('Status')
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_('Created At'))

    class Meta:
        verbose_name = _('Payout Request')
        verbose_name_plural = _('Payout Requests')

    def __str__(self):
        return f"Payout {self.amount} - {self.marketer.user.username}"


class UserSubscription(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='subscriptions', verbose_name=_('User'))
    plan = models.ForeignKey(
        MainPlansLayout, on_delete=models.SET_NULL, null=True, blank=True, verbose_name=_('Legacy Plan')
    )
    tier = models.ForeignKey(
        PlanTier, on_delete=models.SET_NULL, null=True, blank=True, verbose_name=_('Plan Tier')
    )
    order = models.OneToOneField(
        Order, on_delete=models.SET_NULL, null=True, blank=True, related_name='subscription', verbose_name=_('Order')
    )

    start_date = models.DateTimeField(auto_now_add=True, verbose_name=_('Start Date'))
    expire_date = models.DateTimeField(null=True, blank=True, verbose_name=_('Expire Date'))
    is_active = models.BooleanField(default=True, verbose_name=_('Is Active'))

    total_volume_gb = models.PositiveIntegerField(default=0, verbose_name=_('Total Volume (GB, 0 = Unlimited)'))
    used_volume_bytes = models.BigIntegerField(default=0, verbose_name=_('Used Volume (Bytes)'))
    max_devices = models.PositiveIntegerField(default=1, verbose_name=_('Max Devices'))
    subscription_url = models.URLField(max_length=500, blank=True, null=True, verbose_name=_('Subscription URL'))

    class Meta:
        verbose_name = _('User Subscription')
        verbose_name_plural = _('User Subscriptions')

    def __str__(self):
        tier_name = self.tier.name if self.tier else (self.plan.title if self.plan else "Custom")
        return f"{self.user.username} - {tier_name}"