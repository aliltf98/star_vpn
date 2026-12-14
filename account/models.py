# account/models.py
from django.contrib.auth.models import User
from django.db import models
from django.utils import timezone
from datetime import timedelta
from django.utils.translation import gettext_lazy as _


class UserProfile(models.Model):
    class UserType(models.TextChoices):
        ADMIN = 'admin', _('admin user')
        SELLER = 'seller', _('seller user')
        REGULAR = 'regular', _('regular user')

    profile = models.OneToOneField(User, on_delete=models.CASCADE, related_name='profile')
    phone_number = models.CharField(max_length=15, unique=True, null=True, blank=True)
    type = models.CharField(choices=UserType.choices, default=UserType.REGULAR, max_length=10, verbose_name="user type")

    # ارتباط مستقیم با پروفایل مارکتر (که همان سیستم معرفی/Promo Code است)
    referred_by = models.ForeignKey(
        'market.MarketerProfile',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='referred_users',
        verbose_name="مارکتر معرفی‌کننده"
    )

    def __str__(self):
        return str(self.phone_number or self.profile.username)


class BlockedClient(models.Model):
    ip_address = models.GenericIPAddressField(null=True, blank=True, db_index=True, verbose_name="آدرس IP")
    device_id = models.CharField(max_length=255, null=True, blank=True, db_index=True, verbose_name="شناسه دستگاه / سیستم")
    failed_attempts = models.PositiveIntegerField(default=0, verbose_name="تعداد تلاش ناموفق")
    is_blocked = models.BooleanField(default=False, verbose_name="وضعیت مسدودی")
    blocked_until = models.DateTimeField(null=True, blank=True, verbose_name="مسدود تا زمان")
    last_attempt = models.DateTimeField(auto_now=True, verbose_name="آخرین تلاش")
    reason = models.CharField(max_length=255, default="تلاش مکرر برای ورود با رمز اشتباه", verbose_name="دلیل مسدودی")

    class Meta:
        verbose_name = "کلاینت مسدودشده"
        verbose_name_plural = "کلاینت‌های مسدودشده"

    def __str__(self):
        return f"IP: {self.ip_address} | Device: {self.device_id} | Blocked: {self.is_blocked}"

    def check_is_currently_blocked(self):
        """بررسی اینکه آیا هم‌اکنون مسدود است یا زمان مسدودی موقت به پایان رسیده"""
        if not self.is_blocked:
            return False
        # اگر مسدودی دائمی باشد (blocked_until خالی باشد) یا هنوز زمانش نگذشته باشد
        if self.blocked_until is None or timezone.now() < self.blocked_until:
            return True
        # در صورت اتمام زمان مسدودی موقت، آزادسازی خودکار
        self.is_blocked = False
        self.failed_attempts = 0
        self.blocked_until = None
        self.save()
        return False