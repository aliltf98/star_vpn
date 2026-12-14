# account/models.py
from django.contrib.auth.models import User
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


class UserProfile(models.Model):
    class UserType(models.TextChoices):
        ADMIN = 'admin', _('Admin User')
        SELLER = 'seller', _('Seller User')
        REGULAR = 'regular', _('Regular User')

    profile = models.OneToOneField(User, on_delete=models.CASCADE, related_name='profile')
    phone_number = models.CharField(max_length=15, unique=True, null=True, blank=True, verbose_name=_('Phone Number'))
    type = models.CharField(
        choices=UserType.choices,
        default=UserType.REGULAR,
        max_length=10,
        verbose_name=_('User Type')
    )

    # Direct link to MarketerProfile (Referral / Promo Code system)
    referred_by = models.ForeignKey(
        'market.MarketerProfile',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='referred_users',
        verbose_name=_('Referring Marketer')
    )

    class Meta:
        verbose_name = _('User Profile')
        verbose_name_plural = _('User Profiles')

    def __str__(self):
        return str(self.phone_number or self.profile.username)


class BlockedClient(models.Model):
    ip_address = models.GenericIPAddressField(
        null=True,
        blank=True,
        db_index=True,
        verbose_name=_('IP Address')
    )
    device_id = models.CharField(
        max_length=255,
        null=True,
        blank=True,
        db_index=True,
        verbose_name=_('Device / System ID')
    )
    failed_attempts = models.PositiveIntegerField(
        default=0,
        verbose_name=_('Failed Attempts')
    )
    is_blocked = models.BooleanField(
        default=False,
        verbose_name=_('Is Blocked')
    )
    blocked_until = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_('Blocked Until')
    )
    last_attempt = models.DateTimeField(
        auto_now=True,
        verbose_name=_('Last Attempt')
    )
    reason = models.CharField(
        max_length=255,
        default='Multiple failed login attempts',
        verbose_name=_('Block Reason')
    )

    class Meta:
        verbose_name = _('Blocked Client')
        verbose_name_plural = _('Blocked Clients')

    def __str__(self):
        return f"IP: {self.ip_address} | Device: {self.device_id} | Blocked: {self.is_blocked}"

    def check_is_currently_blocked(self):
        """Check if the client is currently blocked or if a temporary block has expired."""
        if not self.is_blocked:
            return False

        # Permanent block (blocked_until is None) or active temporary block
        if self.blocked_until is None or timezone.now() < self.blocked_until:
            return True

        # Automatically unblock once the temporary duration has passed
        self.is_blocked = False
        self.failed_attempts = 0
        self.blocked_until = None
        self.save()
        return False